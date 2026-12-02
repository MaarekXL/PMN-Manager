#!/usr/bin/env python3
"""Send PC metrics to PMN-Manager over the local network."""

import argparse
from contextlib import ExitStack
import csv
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import unicodedata

import psutil

from pmn_lease import AUTO_ID, AUTOMATIC_SLOTS, client_id, read_key, send_managed

GIB = 1024**3
MIB = 1024**2


def read_file(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def number(value):
    try:
        result = float(value)
        return round(result, 2) if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def ascii_label(value):
    normalized = unicodedata.normalize('NFKD', value)
    return ''.join(char if ' ' <= char <= '~' else '?' for char in normalized if not unicodedata.combining(char))[:48]


def storage_usage(target):
    if target != 'all':
        usage = psutil.disk_usage(target)
        return {'used': number(usage.used / GIB), 'total': number(usage.total / GIB)}

    used = total = 0
    counted = set()
    for mount in psutil.disk_partitions():
        if not mount.device.startswith('/dev/'):
            continue
        try:
            device = Path(mount.device).resolve(strict=True)
            device_stat = device.stat()
            if not stat.S_ISBLK(device_stat.st_mode) or device.name.startswith(('loop', 'zram', 'ram')):
                continue
            filesystem = os.statvfs(mount.mountpoint)
            if mount.fstype == 'btrfs':
                # Subvolumes share storage, even if a different device from the same pool is named.
                identity = ('btrfs', filesystem.f_fsid or device_stat.st_rdev)
            else:
                # A disappearing mount can expose its parent filesystem during sampling.
                if os.stat(mount.mountpoint).st_dev != device_stat.st_rdev:
                    continue
                identity = ('block', device_stat.st_rdev)
        except OSError:
            continue
        if identity in counted or not filesystem.f_blocks:
            continue
        counted.add(identity)
        total += filesystem.f_blocks * filesystem.f_frsize
        used += (filesystem.f_blocks - filesystem.f_bfree) * filesystem.f_frsize

    return {'used': number(used / GIB) if total else None, 'total': number(total / GIB) if total else None}


def first_metric(sensors, *preferred_labels):
    for label in preferred_labels:
        for entry in sensors:
            if entry.label.startswith(label):
                return number(entry.current)
    return number(sensors[0].current) if sensors else None


def default_interface():
    routes = []
    for line in read_file(Path('/proc/net/route')).splitlines()[1:]:
        interface, destination, _, flags, _, _, metric, *_ = line.split()
        if destination == '00000000' and int(flags, 16) & 1:
            routes.append((int(metric), interface))
    return min(routes)[1] if routes else None


def cpu_name():
    for line in read_file(Path('/proc/cpuinfo')).splitlines():
        if line.startswith('model name'):
            return re.sub(r'^\d+(?:st|nd|rd|th) Gen ', '', line.split(':', 1)[1].strip())
    return platform.machine()


def cpu_temperature_sensor():
    for chip in sorted(Path('/sys/class/hwmon').glob('hwmon*')):
        if read_file(chip / 'name') not in ('coretemp', 'k10temp', 'zenpower', 'cpu_thermal'):
            continue
        sensors = sorted(chip.glob('temp[0-9]*_input'))
        if not sensors:
            continue
        labels = {path: read_file(path.with_name(path.name.replace('_input', '_label'))) for path in sensors}
        for preferred in ('Package', 'Tdie', 'Tctl'):
            for path, label in labels.items():
                if label.startswith(preferred):
                    return path
        return sensors[0]
    return None


PCI_ADDRESS = re.compile(r'[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]')
GPU_VENDORS = {'0x8086': 'Intel', '0x1002': 'AMD', '0x10de': 'NVIDIA'}


@dataclass(frozen=True)
class LinuxGpu:
    device: Path
    card: Path | None
    vendor: str
    driver: str
    name: str


def command_output(command, timeout):
    try:
        result = subprocess.run(command, capture_output=True, text=True, errors='replace', timeout=timeout, check=False)
        return result.stdout if result.returncode == 0 else ''
    except (OSError, subprocess.TimeoutExpired):
        return ''


def discover_gpus(root=Path('/sys/bus/pci/devices')):
    devices = [path for path in sorted(root.iterdir())
               if PCI_ADDRESS.fullmatch(path.name) and read_file(path / 'class').startswith('0x03')] if root.is_dir() else []
    labels = {}
    if devices and shutil.which('lspci'):
        for line in command_output(['lspci', '-Dnn'], 1.5).splitlines():
            match = re.match(r'^([0-9a-f:.]+) .*?\[03[0-9a-f]{2}\]: (.*) \[[0-9a-f]{4}:[0-9a-f]{4}\]', line)
            if match:
                labels[match[1]] = match[2]
    gpus = {}
    for path in devices:
        card = next((entry for entry in sorted((path / 'drm').glob('card[0-9]*')) if entry.name[4:].isdigit()), None)
        vendor = read_file(path / 'vendor')
        driver = (path / 'driver').resolve().name if (path / 'driver').is_symlink() else ''
        label = labels.get(path.name, GPU_VENDORS.get(vendor, 'PCI') + ' Graphics ' + path.name)
        match = re.search(r'\[([^]]+ Graphics[^]]*)\]', label) if vendor == '0x8086' else None
        gpus[path.name] = LinuxGpu(path, card, vendor, driver, f'Intel {match[1]}' if match else label)
    return gpus


def linux_pc_id(value):
    if value == 'auto':
        return AUTO_ID
    if value not in {str(id) for id in range(16)}:
        raise ValueError('PC IDs must be between 0 and 15 or auto.')
    return int(value)


def gpu_plan(value):
    slots, reserved = {}, set()
    if not value.strip():
        return slots
    for assignment in value.split(','):
        address, separator, requested = assignment.strip().lower().partition('=')
        if not separator or (address != 'system' and not PCI_ADDRESS.fullmatch(address)):
            raise ValueError('Use PCI-address=ID or system=ID in the GPU map.')
        if address in slots:
            raise ValueError(f'Adapter {address} appears twice in the GPU map.')
        id = None if requested == 'off' else linux_pc_id(requested)
        if id is not None and id != AUTO_ID:
            if id in reserved:
                raise ValueError(f'PC ID {id} appears twice in the GPU map.')
            reserved.add(id)
        slots[address] = id
        if sum(id is not None for id in slots.values()) > 16:
            raise ValueError('Only 16 telemetry slots can be enabled.')
    automatic = sum(id == AUTO_ID for id in slots.values())
    fixed_in_pool = len(reserved.intersection(AUTOMATIC_SLOTS))
    if automatic + fixed_in_pool > len(AUTOMATIC_SLOTS):
        raise ValueError('PC1 to PC7 have room for seven assignments, including fixed IDs in this range.')
    return slots


class IntelActivity:
    def __init__(self, tool, card, sample_interval):
        self.tool = tool
        self.card = card
        self.interval = sample_interval
        self.process = None
        self.reader = None
        self.latest = (0, {})

    def __enter__(self):
        if self.tool and self.card:
            device = f'sys:{(self.card / "device").resolve()}'
            command = [self.tool, '-d', device, '-c', '-s', '500', '-o', '-']
            try:
                self.process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                                text=True, encoding='ascii', errors='replace')
            except OSError as error:
                print(f'Intel GPU counters unavailable: {error}', file=sys.stderr)
                return self
            self.reader = threading.Thread(target=self.read_samples, daemon=True)
            self.reader.start()
        return self

    def read_samples(self):
        for row in csv.DictReader(self.process.stdout):
            self.latest = (time.monotonic(), row)
        if self.process.wait() != 0:
            print('Intel GPU activity counters unavailable. Using readable kernel sensors.', file=sys.stderr)

    def __exit__(self, *_):
        if self.process:
            if self.process.poll() is None:
                self.process.send_signal(signal.SIGINT)
                try:
                    self.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
            self.reader.join(timeout=2)
            self.process.stdout.close()

    def snapshot(self):
        timestamp, row = self.latest
        return row if time.monotonic() - timestamp <= max(2, 2 * self.interval) else {}


class Collector:
    def __init__(self, args):
        self.args = args
        self.cpu_name = cpu_name()
        self.cpu_sensor = cpu_temperature_sensor()
        release = platform.freedesktop_os_release()
        self.system = ' '.join((release.get('NAME', 'Linux').removesuffix(' GNU/Linux'),
                                release.get('VERSION_ID', ''))).strip()
        self.package_energy = next((path for path in Path('/sys/class/powercap').glob('intel-rapl:*/energy_uj')
                                    if read_file(path.with_name('name')) == 'package-0'), None)
        self.previous_energy = None
        self.previous_network = None
        self.previous_time = time.monotonic()
        psutil.cpu_percent()
        self.sample()

    def network(self, now):
        interface = self.args.interface or default_interface()
        counters = psutil.net_io_counters(pernic=True)
        selected = counters.get(interface)
        if selected is None:
            self.previous_network = None
            return {'rx': None, 'tx': None}
        current = (interface, selected.bytes_recv, selected.bytes_sent)
        previous, self.previous_network = self.previous_network, current
        elapsed = (now - self.previous_time) * 1_000_000
        if previous is None or previous[0] != interface or elapsed <= 0:
            return {'rx': None, 'tx': None}
        return {'rx': number(max(0, current[1] - previous[1]) / elapsed),
                'tx': number(max(0, current[2] - previous[2]) / elapsed)}

    def package_watts(self, now):
        if not self.package_energy:
            return None
        value = read_file(self.package_energy)
        if not value.isdigit():
            return None
        current = int(value)
        previous, self.previous_energy = self.previous_energy, current
        if previous is None or now <= self.previous_time:
            return None
        delta = current - previous
        if delta < 0:
            maximum = read_file(self.package_energy.with_name('max_energy_range_uj'))
            if not maximum.isdigit() or int(maximum) + delta < 0:
                return None
            delta += int(maximum)
        return number(delta / (1_000_000 * (now - self.previous_time)))

    def sample(self):
        now = time.monotonic()
        net = self.network(now)
        package = self.package_watts(now)
        self.previous_time = now
        millidegrees = number(read_file(self.cpu_sensor)) if self.cpu_sensor else None
        cpu_temp = number(millidegrees / 1000) if millidegrees is not None else None
        rpm = [sensor for family in psutil.sensors_fans().values() for sensor in family]
        ram = psutil.virtual_memory()
        clock = psutil.cpu_freq()
        battery = psutil.sensors_battery()
        return {
            'v': 1, 'system': self.system,
            'clock': time.strftime('%H:%M:%S'), 'uptime': max(0, int(time.time() - psutil.boot_time())),
            'cpu': {'name': self.cpu_name, 'load': psutil.cpu_percent(),
                    'mhz': number(clock.current) if clock else None,
                    'temp': cpu_temp,
                    'watts': package},
            'ram': {'used': number((ram.total - ram.available) / GIB), 'total': number(ram.total / GIB)},
            'disk': storage_usage(self.args.storage),
            'net': net, 'fan': first_metric(rpm, 'cpu_fan', 'CPU'),
            'battery': {'pct': number(battery.percent), 'ac': battery.power_plugged} if battery else None,
        }


def vram_usage(used, total, units_per_gib):
    used, total = number(used), number(total)
    if used is None or total is None or not 0 <= used <= total or total <= 0:
        return None
    total_gib = number(total / units_per_gib)
    return {'used': number(used / units_per_gib), 'total': total_gib} if total_gib else None


def intel_reclaimable_mib(gpu, service_counters=Path('/run/pmn-i915'), debugfs=Path('/sys/kernel/debug/dri')):
    if gpu.vendor != '0x8086' or gpu.driver != 'i915' or gpu.card is None:
        return None
    for path in (service_counters / gpu.card.name, debugfs / gpu.device.name / 'i915_gem_objects'):
        lines = read_file(path).splitlines()
        if not lines or not any(line.startswith('stolen-system:') for line in lines[1:]):
            continue
        match = re.fullmatch(r'\d+ shrinkable \[\d+ free\] objects, (\d+) bytes', lines[0])
        if match:
            return number(int(match[1]) / MIB)
    return None


def gpu_nvidia_metrics(tool):
    query = 'pci.bus_id,name,utilization.gpu,temperature.gpu,clocks.current.graphics,power.draw,memory.used,memory.total'
    rows = csv.reader(command_output([tool, f'--query-gpu={query}', '--format=csv,noheader,nounits'], 1.5).splitlines())
    metrics = {}
    for row in rows:
        if len(row) != 8:
            continue
        address, label, load, temp, mhz, watts, used, total = (field.strip() for field in row)
        address = address.lower()[-12:]
        if PCI_ADDRESS.fullmatch(address):
            metrics[address] = {'name': label, 'load': number(load), 'temp': number(temp),
                                'mhz': number(mhz), 'watts': number(watts),
                                'vram': vram_usage(used, total, 1024)}
    return metrics


def gpu_metrics(gpu, activity):
    if not gpu:
        return {'name': None, 'load': None, 'temp': None, 'mhz': None, 'watts': None, 'vram': None}
    device = gpu.device
    hwmon = sorted((device / 'hwmon').glob('hwmon*'))

    def metric(paths, divisor=1):
        for path in paths:
            if (value := number(read_file(path))) is not None:
                return number(value / divisor)
        return None

    mhz = number(activity.get('Freq MHz act'))
    if mhz is None and gpu.card:
        mhz = metric([gpu.card / 'gt_act_freq_mhz', *sorted(gpu.card.glob('gt/gt*/rps_act_freq_mhz'))])
    if mhz is None:
        mhz = metric(sorted(device.glob('tile*/gt*/freq0/act_freq')))
    if mhz is None:
        mhz = metric((chip / 'freq1_input' for chip in hwmon), 1_000_000)
    load = number(activity.get('RCS %'))
    if load is None:
        load = metric([device / 'gpu_busy_percent'])
    watts = number(activity.get('Power W gpu'))
    if watts is None:
        watts = metric((chip / key for chip in hwmon for key in ('power1_average', 'power1_input')), 1_000_000)
    vram = None
    if gpu.driver == 'amdgpu':
        vram = vram_usage(read_file(device / 'mem_info_vram_used'), read_file(device / 'mem_info_vram_total'), GIB)
    metrics = {'name': gpu.name, 'load': load, 'temp': metric((chip / 'temp1_input' for chip in hwmon), 1000),
               'mhz': mhz, 'watts': watts, 'vram': vram}
    reclaimable = intel_reclaimable_mib(gpu)
    if reclaimable is not None:
        metrics['reclaimable_mib'] = reclaimable
    return metrics


class LinuxTelemetry:
    def __init__(self, args, inventory, assignments, key):
        self.args = args
        self.collector = Collector(args)
        self.assignments = dict(sorted(assignments.items(), key=lambda entry: entry[1] == AUTO_ID))
        self.inventory = inventory
        self.next_scan = time.monotonic() + 15
        self.nvidia = shutil.which('nvidia-smi')
        self.activities = {}
        self.missing = set()
        machine = read_file(Path('/etc/machine-id')) or socket.gethostname()
        self.identities = {address: client_id(machine, address) for address in assignments} if key else {}
        self.primary = next(iter(assignments)) if args.single_gpu else None

    def close(self):
        for _, activity in self.activities.values():
            activity.__exit__(None, None, None)

    def watch(self):
        missing = {address for address, id in self.assignments.items()
                   if id is not None and address != 'system' and address not in self.inventory}
        for address in sorted(missing - self.missing):
            print(f'Configured GPU {address} unavailable; keeping its assignment.', file=sys.stderr)
        self.missing = missing
        for address, (gpu, activity) in list(self.activities.items()):
            if self.inventory.get(address) != gpu:
                activity.__exit__(None, None, None)
                del self.activities[address]
        for address, requested in self.assignments.items():
            gpu = self.inventory.get(address)
            if requested is None or address in self.activities or not gpu or not gpu.card or gpu.driver != 'i915':
                continue
            if self.args.intel_gpu_top:
                activity = IntelActivity(self.args.intel_gpu_top, gpu.card, self.args.interval)
                self.activities[address] = (gpu, activity.__enter__())

    def samples(self):
        now = time.monotonic()
        if now >= self.next_scan:
            self.inventory = discover_gpus()
            self.next_scan = now + 15
            self.watch()
        base = self.collector.sample()
        nvidia = {}
        if self.nvidia and any(self.inventory[address].vendor == '0x10de' for address, id in self.assignments.items()
                               if id is not None and address in self.inventory):
            nvidia = gpu_nvidia_metrics(self.nvidia)
        for address, id in self.assignments.items():
            gpu = self.inventory.get(address)
            if id is None or (not gpu and address not in ('system', self.primary)):
                continue
            activity = self.activities[address][1].snapshot() if address in self.activities else {}
            metrics = gpu_metrics(gpu, activity)
            if address in nvidia:
                metrics.update((field, value) for field, value in nvidia[address].items() if value is not None)
            vram = metrics.pop('vram')
            cpu = base['cpu'].copy()
            cpu['name'] = ascii_label(cpu['name'])
            if cpu['watts'] is None:
                cpu['watts'] = number(activity.get('Power W pkg'))
            name = self.args.name
            if not self.args.single_gpu and gpu:
                label = ' / ' + (metrics['name'] or address)[:32]
                name = name[:48 - len(label)] + label
            metrics['name'] = ascii_label(metrics['name']) if metrics['name'] else None
            yield self.identities.get(address), dict(base, id=id, name=ascii_label(name) or '?', cpu=cpu, gpu=metrics, vram=vram)


def send_samples(args, collect, stop_requested=None, report=None):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        next_error_log = 0
        next_sample = time.monotonic() + args.interval
        while True:
            delay = max(0, next_sample - time.monotonic())
            if stop_requested:
                if stop_requested(delay):
                    return
            else:
                time.sleep(delay)
            send_error = None
            for sample in collect():
                payload = json.dumps(sample, ensure_ascii=True, separators=(',', ':'), allow_nan=False)
                if args.sample:
                    print(payload)
                    continue
                try:
                    sender.sendto(payload.encode('ascii'), (args.display, args.port))
                except OSError as error:
                    send_error = error
            if args.sample:
                return
            if report:
                report(send_error)
            now = time.monotonic()
            if send_error is None:
                next_error_log = 0
            elif now >= next_error_log:
                print(f'Could not send telemetry to {args.display}: {send_error}', file=sys.stderr)
                next_error_log = now + 60
            next_sample += args.interval
            if next_sample <= now:
                next_sample = now + args.interval


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('display', nargs='?', help='Display IP address or .local hostname')
    parser.add_argument('--port', type=int, default=42100)
    if sys.platform == 'win32':
        parser.add_argument('--id', type=int, default=0, choices=range(16), help='Unique PC ID')
    else:
        parser.add_argument('--id', type=linux_pc_id, default=0, help='PC ID from 0 to 15, or auto')
    parser.add_argument('--name', default=socket.gethostname())
    parser.add_argument('--storage', default='all', help='Mounted storage to report: all local disk filesystems, or one mount point')
    parser.add_argument('--interface', help='Network interface, defaults to the main IPv4 route')
    parser.add_argument('--interval', type=float, default=1.0, help='Seconds between updates')
    parser.add_argument('--sample', action='store_true', help='Print one update locally')
    if sys.platform == 'win32':
        from windows_install import install_dir, launch_administrator, stop_installed
        from windows_stats import WindowsCollector, add_arguments, hardware_check, inventory_or_empty
        add_arguments(parser)
        parser.add_argument('--installed', action='store_true', help='Use the installed application settings')
        parser.add_argument('--stop-installed', action='store_true', help='Stop the installed background agent')
        parser.add_argument('--tray', action='store_true', help='Start the Windows desktop agent in the notification area')
        parser.add_argument('--settings', action='store_true', help='Open PMN Agent settings')
        parser.add_argument('--elevation-owner', help=argparse.SUPPRESS)
    else:
        parser.add_argument('--intel-gpu-top', default=shutil.which('intel_gpu_top'), help='Optional path to intel_gpu_top')
        parser.add_argument('--list-gpus', action='store_true', help='List Linux GPUs by PCI address and exit')
        parser.add_argument('--gpu-map', default=os.getenv('PC_STATS_GPU_SLOTS', ''),
                            help='Comma-separated PCI-address=ID mappings, including auto, off or system=ID')
        parser.add_argument('--key-file', default=os.getenv('PC_STATS_KEY_FILE'), help='File containing the display telemetry key')
        parser.add_argument('--check', action='store_true', help='Validate configuration and print the local plan without sending')
    args = parser.parse_args()
    if getattr(args, 'hardware_check', False):
        try:
            hardware_check(install_dir())
        except ValueError as error:
            parser.error(str(error))
        return
    if getattr(args, 'list_gpus', False):
        if sys.platform == 'win32':
            WindowsCollector.print_gpus()
        else:
            print(json.dumps({address: {'name': gpu.name, 'driver': gpu.driver}
                              for address, gpu in discover_gpus().items()}, indent=2))
        return
    if getattr(args, 'stop_installed', False):
        if not stop_installed():
            parser.exit(1, 'The installed PMN agent did not stop in time.\n')
        return
    if sys.platform == 'win32' and (args.tray or args.settings or (args.installed and not args.sample)):
        handled, notice = launch_administrator(args.settings, args.elevation_owner)
        if handled:
            return
        from windows_desktop import run_desktop
        run_desktop(args.settings, send_samples, notice)
        return
    if getattr(args, 'installed', False):
        from windows_profile import collector_plan, read_profile
        inventory = inventory_or_empty()
        try:
            profile, _ = read_profile(install_dir(), inventory)
        except ValueError as error:
            parser.error(str(error))
        settings, slots = collector_plan(profile, inventory, sample=True)
        if not slots:
            parser.error('No enabled GPU or system telemetry slot is available.')
        with WindowsCollector(settings, parser, inventory=inventory, slots=slots) as collector:
            send_samples(settings, collector.sample)
        return
    if (not args.display and not args.sample and not getattr(args, 'check', False)) or not 1 <= args.port <= 65535:
        parser.error('A display address and a valid port are required in streaming mode.')
    if not math.isfinite(args.interval) or not 0.25 <= args.interval <= 5:
        parser.error('The sample interval must be between 0.25 and 5 seconds.')
    args.name = args.name.strip()[:48]
    if not args.name:
        parser.error('A PC name is required.')

    if sys.platform == 'win32':
        with WindowsCollector(args, parser) as collector:
            send_samples(args, collector.sample)
        return

    inventory = discover_gpus()
    try:
        assignments = gpu_plan(args.gpu_map)
        args.single_gpu = not assignments
        if args.single_gpu:
            primary = next((address for address, gpu in inventory.items() if gpu.vendor == '0x8086'), None)
            assignments = {primary or next(iter(inventory), 'system'): args.id}
        credentials = os.getenv('CREDENTIALS_DIRECTORY')
        credential_file = Path(credentials) / 'pmn-telemetry.key' if credentials else None
        key_path = args.key_file or (credential_file if credential_file and credential_file.is_file() else None)
        key = read_key(key_path) if key_path else None
        if AUTO_ID in assignments.values() and key is None:
            raise ValueError('Automatic PC IDs require a telemetry key file.')
        if args.storage != 'all':
            psutil.disk_usage(args.storage)
        if args.interface and args.interface not in psutil.net_io_counters(pernic=True):
            raise ValueError(f'Network interface {args.interface!r} was not found.')
    except (OSError, ValueError) as error:
        parser.error(str(error))

    if args.check:
        print(json.dumps([{'adapter': address, 'id': 'auto' if id == AUTO_ID else id, 'enabled': id is not None,
                           'present': address == 'system' or address in inventory} for address, id in assignments.items()]))
        return
    with ExitStack() as stack:
        telemetry = LinuxTelemetry(args, inventory, assignments, key)
        stack.callback(telemetry.close)
        telemetry.watch()
        if key and not args.sample:
            send_managed(args, telemetry.samples, key)
        else:
            send_samples(args, lambda: (sample for _, sample in telemetry.samples()))


def stop(*_):
    raise KeyboardInterrupt


if __name__ == '__main__':
    background_logger = None
    if sys.platform == 'win32' and sys.stderr is None:
        from windows_install import background_log
        background_logger, sys.stderr = background_log()
        sys.stdout = sys.stderr
    signal.signal(signal.SIGTERM, stop)
    if sys.platform == 'win32':
        signal.signal(signal.SIGBREAK, stop)
    try:
        if background_logger is not None and len(sys.argv) == 1:
            sys.argv.append('--settings')
        main()
    except KeyboardInterrupt:
        pass
    except Exception:
        if background_logger is None:
            raise
        background_logger.exception('PMN Agent failed')
        sys.exit(1)
