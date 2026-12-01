#!/usr/bin/env python3
"""Send PC metrics to PMN-Manager over the local network."""

import argparse
import csv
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

import psutil


GIB = 1024**3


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


def intel_gpu():
    for card in sorted(Path('/sys/class/drm').glob('card[0-9]*')):
        if not card.name[4:].isdigit() or read_file(card / 'device/vendor') != '0x8086':
            continue
        driver = (card / 'device/driver').resolve().name
        name = 'Intel Graphics'
        if shutil.which('lspci'):
            result = subprocess.run(['lspci', '-s', (card / 'device').resolve().name],
                                    capture_output=True, text=True, timeout=2, check=False)
            if result.stdout:
                match = re.search(r'\[([^]]+ Graphics[^]]*)\]', result.stdout)
                if match:
                    name = f'Intel {match.group(1)}'
        return card, driver, name
    return None, '', None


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
    def __init__(self, args, card, gpu_name, activity):
        self.args = args
        self.card = card
        self.gpu_name = gpu_name
        self.activity = activity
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
        gpu = self.activity.snapshot()
        gpu_clock = number(gpu.get('Freq MHz act'))
        if gpu_clock is None and self.card:
            gpu_clock = number(read_file(self.card / 'gt_act_freq_mhz'))
        gpu_temp = None
        if self.card:
            sensor = next(iter((self.card / 'device/hwmon').glob('*/temp1_input')), None)
            if sensor and (reading := number(read_file(sensor))) is not None:
                gpu_temp = number(reading / 1000)

        return {
            'v': 1, 'id': self.args.id, 'name': self.args.name, 'system': self.system,
            'clock': time.strftime('%H:%M:%S'), 'uptime': max(0, int(time.time() - psutil.boot_time())),
            'cpu': {'name': self.cpu_name, 'load': psutil.cpu_percent(),
                    'mhz': number(clock.current) if clock else None,
                    'temp': cpu_temp,
                    'watts': package if package is not None else number(gpu.get('Power W pkg'))},
            'gpu': {'name': self.gpu_name, 'load': number(gpu.get('RCS %')), 'temp': gpu_temp,
                    'mhz': gpu_clock, 'watts': number(gpu.get('Power W gpu'))},
            'ram': {'used': number((ram.total - ram.available) / GIB), 'total': number(ram.total / GIB)},
            'disk': storage_usage(self.args.storage),
            'net': net, 'fan': first_metric(rpm, 'cpu_fan', 'CPU'),
            'battery': {'pct': number(battery.percent), 'ac': battery.power_plugged} if battery else None,
        }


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
    parser.add_argument('--id', type=int, default=0, choices=range(16), help='Unique PC ID')
    parser.add_argument('--name', default=socket.gethostname())
    parser.add_argument('--storage', default='all', help='Mounted storage to report: all local disk filesystems, or one mount point')
    parser.add_argument('--interface', help='Network interface, defaults to the main IPv4 route')
    parser.add_argument('--interval', type=float, default=1.0, help='Seconds between updates')
    parser.add_argument('--sample', action='store_true', help='Print one update locally')
    if sys.platform == 'win32':
        from windows_install import install_dir, stop_installed
        from windows_stats import WindowsCollector, add_arguments, inventory_or_empty
        add_arguments(parser)
        parser.add_argument('--installed', action='store_true', help='Use the installed application settings')
        parser.add_argument('--stop-installed', action='store_true', help='Stop the installed background agent')
        parser.add_argument('--tray', action='store_true', help='Start the Windows desktop agent in the notification area')
        parser.add_argument('--settings', action='store_true', help='Open PMN Agent settings')
    else:
        parser.add_argument('--intel-gpu-top', default=shutil.which('intel_gpu_top'), help='Optional path to intel_gpu_top')
    args = parser.parse_args()
    if getattr(args, 'list_gpus', False):
        WindowsCollector.print_gpus()
        return
    if getattr(args, 'stop_installed', False):
        if not stop_installed():
            parser.exit(1, 'The installed PMN agent did not stop in time.\n')
        return
    if sys.platform == 'win32' and (args.tray or args.settings or (args.installed and not args.sample)):
        from windows_desktop import run_desktop
        run_desktop(args.settings, send_samples)
        return
    if getattr(args, 'installed', False):
        from windows_profile import collector_plan, read_profile
        inventory = inventory_or_empty(include_location=True)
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
    if (not args.display and not args.sample) or not 1 <= args.port <= 65535:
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

    card, driver, gpu_name = intel_gpu()
    tool = args.intel_gpu_top if driver == 'i915' else None
    with IntelActivity(tool, card, args.interval) as activity:
        collector = Collector(args, card, gpu_name, activity)
        send_samples(args, lambda: (collector.sample(),))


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
