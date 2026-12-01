"""Windows system metrics and routing of GPUs to the firmware's v1 PC slots."""

import ctypes as ct
from ctypes import wintypes as wt
import json
from pathlib import Path
import platform
import re
import socket
import subprocess
import sys
import threading
import time
import unicodedata
import winreg

import psutil

from windows_gpu import GpuCounters, VENDORS, adapters, nvidia_samples, nvidia_tool, sensor_value


GIB = 1024**3
MISSING_STORAGE = {'used': None, 'total': None}
PC_IDS = {str(i) for i in range(16)}
PCI_ID = re.compile(r'VEN_([0-9a-f]{4})&DEV_([0-9a-f]{4})(?:&SUBSYS_([0-9a-f]{8}))?', re.I)


def add_arguments(parser):
    parser.add_argument('--list-gpus', action='store_true', help='List available GPUs and exit')
    parser.add_argument('--gpu', metavar='GPU', help='Primary GPU name or index from --list-gpus')
    parser.add_argument('--gpu-slot', metavar='ID=GPU', action='append', default=[],
                        help='Publish another GPU under a separate display PC ID (repeatable)')
    parser.add_argument('--sensors', action='store_true', help='Read vendor sensors with the bundled PMN-Sensors helper')


def read_cpu_name():
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'HARDWARE\DESCRIPTION\System\CentralProcessor\0') as key:
            return winreg.QueryValueEx(key, 'ProcessorNameString')[0].strip()
    except OSError:
        return platform.processor() or platform.machine()


def default_interface(display, port):
    # UDP connect chooses a local route without transmitting a datagram.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
            route.connect((display or '192.0.2.1', port))
            address = route.getsockname()[0]
    except OSError:
        return None
    for name, addresses in psutil.net_if_addrs().items():
        if any(item.family == socket.AF_INET and item.address == address for item in addresses):
            return name
    return None


class Storage:
    def __init__(self, target):
        self.target = target
        self.volume_name = ct.WinDLL('kernel32.dll', winmode=0x800).GetVolumeNameForVolumeMountPointW
        self.volume_name.argtypes = [wt.LPCWSTR, wt.LPWSTR, wt.DWORD]
        self.volume_name.restype = wt.BOOL
        if target != 'all':
            psutil.disk_usage(target)

    def sample(self):
        if self.target != 'all':
            try:
                usage = psutil.disk_usage(self.target)
            except OSError:
                return MISSING_STORAGE
            return {'used': round(usage.used / GIB, 2), 'total': round(usage.total / GIB, 2)}

        used = total = 0
        counted = set()
        for mount in psutil.disk_partitions():
            if 'fixed' not in mount.opts.split(','):
                continue
            buffer = ct.create_unicode_buffer(50)
            identity = (buffer.value if self.volume_name(mount.mountpoint, buffer, len(buffer))
                        else mount.device).casefold()
            if identity in counted:
                continue
            try:
                usage = psutil.disk_usage(mount.mountpoint)
            except OSError:
                continue
            counted.add(identity)
            used += usage.used
            total += usage.total
        return {'used': round(used / GIB, 2), 'total': round(total / GIB, 2)} if total else MISSING_STORAGE


def normalized(name):
    name = re.sub(r'\((?:R|TM)\)|[®™]', '', name, flags=re.I)
    return re.sub(r'[^a-z0-9]', '', name.casefold())


def firmware_text(value, limit=48):
    letters = (char for char in unicodedata.normalize('NFKD', value) if not unicodedata.combining(char))
    return ''.join(char if ' ' <= char <= '~' else '?' for char in letters)[:limit]


def select_gpu(inventory, selector):
    if selector.isascii() and selector.isdecimal() and len(selector) <= 6:
        index = int(selector)
        if index < len(inventory):
            return inventory[index]
    else:
        needle = normalized(selector)
        if needle:
            matches = [adapter for adapter in inventory if needle in normalized(adapter.name)]
            if len(matches) == 1:
                return matches[0]
            if matches:
                raise ValueError(f'GPU "{selector}" is ambiguous. Use an index from --list-gpus.')
    raise ValueError(f'GPU "{selector}" was not found. Use --list-gpus.')


def gpu_slots(args, inventory):
    primary = (select_gpu(inventory, args.gpu) if args.gpu is not None
               else max(inventory, key=lambda a: a.dedicated_bytes, default=None))
    slots, ids, used = [(args.id, args.name, primary)], {args.id}, {primary}
    for spec in args.gpu_slot:
        index, separator, selector = spec.partition('=')
        if not separator or index not in PC_IDS or not selector:
            raise ValueError('--gpu-slot requires ID=GPU with an ID from 0 to 15.')
        ident = int(index)
        if ident in ids:
            raise ValueError(f'PC ID {ident} is already assigned.')
        adapter = select_gpu(inventory, selector)
        if adapter in used:
            raise ValueError(f'GPU "{selector}" is already assigned.')
        ids.add(ident)
        used.add(adapter)
        suffix = ' / ' + adapter.name[:32]
        slots.append((ident, args.name[:48 - len(suffix)] + suffix, adapter))
    return slots


def driver_sensor_name(name):
    name = normalized(name)
    return re.sub(r'^(nvidia|amd|intel|ati)|graphics$', '', name)


def readings_by_adapter(inventory, rows):
    readings = {}
    for row in rows:
        candidates = [adapter for adapter in inventory if VENDORS.get(adapter.vendor) == row.get('Kind')]
        pci = PCI_ID.search(row.get('Device') or '')
        if pci:
            vendor, device, subsystem = (int(value, 16) if value else None for value in pci.groups())
            candidates = [adapter for adapter in candidates
                          if (adapter.vendor, adapter.device) == (vendor, device)
                          and (subsystem is None or subsystem == adapter.subsystem)]
        if not pci or len(candidates) > 1:
            name = driver_sensor_name(row.get('Name') or '')
            candidates = [adapter for adapter in candidates if driver_sensor_name(adapter.name) == name]
        if len(candidates) == 1:
            readings.setdefault(candidates[0].luid, []).append(row)
    return {luid: matched[0] for luid, matched in readings.items() if len(matched) == 1}


class HardwareSensors:
    def __init__(self, enabled):
        self.process = None
        self.reader = None
        self.latest = (0, [])
        self.ready = threading.Event()
        self.stopping = False
        if not enabled:
            return
        launcher = sys.executable if getattr(sys, 'frozen', False) else __file__
        helper = Path(launcher).resolve().parent / 'sensors' / 'PMN-Sensors.exe'
        try:
            self.process = subprocess.Popen(
                [str(helper)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding='utf-8', errors='replace', creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except OSError as error:
            print(f'Optional hardware sensors unavailable: {error}', file=sys.stderr)
            return
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()

    def read(self):
        for line in self.process.stdout:
            try:
                rows = json.loads(line)
            except ValueError:
                continue
            if isinstance(rows, list) and all(isinstance(row, dict) for row in rows):
                self.latest = (time.monotonic(), rows)
                self.ready.set()
        status = self.process.wait()
        if not self.stopping:
            print(f'Optional hardware sensors stopped (exit code {status}).', file=sys.stderr)
        self.ready.set()

    def wait_for_sample(self):
        if self.process is not None and not self.ready.wait(timeout=4):
            print('Optional hardware sensors did not respond within 4 seconds.', file=sys.stderr)

    def sample(self):
        timestamp, rows = self.latest
        return rows if time.monotonic() - timestamp <= 5 else []

    def close(self):
        if self.process is None:
            return
        self.stopping = True
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        self.reader.join(timeout=1)
        self.process.stdout.close()


def inventory_or_empty(include_location=False):
    try:
        return adapters(include_location)
    except OSError as error:
        print(f'GPU inventory unavailable: {error}', file=sys.stderr)
        return []


class WindowsCollector:
    @staticmethod
    def print_gpus():
        print(json.dumps([
            {'index': i, 'name': adapter.name, 'vendor': VENDORS.get(adapter.vendor, f'{adapter.vendor:04X}'),
             'dedicated_gib': round(adapter.dedicated_bytes / GIB, 2), 'hardware_key': adapter.hardware_key}
            for i, adapter in enumerate(inventory_or_empty(include_location=True))
        ], ensure_ascii=True, indent=2))

    def __init__(self, args, parser=None, *, inventory=None, slots=None):
        self.args = args
        self.inventory = inventory if inventory is not None else inventory_or_empty()
        try:
            self.slots = slots if slots is not None else gpu_slots(args, self.inventory)
            self.storage = Storage(args.storage)
        except (ValueError, OSError) as error:
            if parser:
                parser.error(str(error))
            raise
        if args.interface and args.interface not in psutil.net_io_counters(pernic=True):
            error = f'Network interface "{args.interface}" was not found.'
            if parser:
                parser.error(error)
            raise ValueError(error)
        self.cpu_name = firmware_text(read_cpu_name())
        version = sys.getwindowsversion()
        client = '11' if version.build >= 22000 else '10'
        edition = client if version.product_type == 1 else 'Server'
        self.system = f'Windows {edition} ({version.build})'
        self.previous_network = None
        self.counters = None
        if self.inventory:
            try:
                self.counters = GpuCounters()
            except OSError as error:
                print(f'GPU engine counters unavailable: {error}', file=sys.stderr)
        self.nvidia = nvidia_tool() if any(adapter and adapter.vendor == 0x10DE
                                           for _, _, adapter in self.slots) else None
        self.sensors = HardwareSensors(args.sensors)
        psutil.cpu_percent()
        self.network()
        if args.sample:
            self.sensors.wait_for_sample()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        try:
            self.sensors.close()
        finally:
            if self.counters:
                self.counters.close()

    def network(self):
        interface = self.args.interface or default_interface(self.args.display, self.args.port)
        counters = psutil.net_io_counters(pernic=True).get(interface)
        previous = self.previous_network
        self.previous_network = (interface, time.monotonic(), counters) if counters else None
        if counters and previous and previous[0] == interface:
            elapsed = (self.previous_network[1] - previous[1]) * 1_000_000
            if elapsed > 0:
                return {'rx': round(max(0, counters.bytes_recv - previous[2].bytes_recv) / elapsed, 2),
                        'tx': round(max(0, counters.bytes_sent - previous[2].bytes_sent) / elapsed, 2)}
        return {'rx': None, 'tx': None}

    def sample(self):
        rows = self.sensors.sample()
        cpu_rows = [row for row in rows if row.get('Kind') == 'cpu']
        cpu = cpu_rows[0] if len(cpu_rows) == 1 else {}
        gpu_readings = readings_by_adapter(self.inventory, rows)
        loads = self.counters.sample() if self.counters else {}
        nv = nvidia_samples(self.nvidia, self.inventory)
        ram = psutil.virtual_memory()
        clock = psutil.cpu_freq()
        battery = psutil.sensors_battery()
        base = {
            'v': 1, 'system': self.system, 'clock': time.strftime('%H:%M:%S'),
            'uptime': max(0, int(time.time() - psutil.boot_time())),
            'cpu': {'name': self.cpu_name, 'load': psutil.cpu_percent(),
                    'mhz': sensor_value(clock.current, 0, 20000) if clock else None,
                    'temp': sensor_value(cpu.get('Temp'), -99, 150),
                    'watts': sensor_value(cpu.get('Watts'), 0, 10000)},
            'ram': {'used': round((ram.total - ram.available) / GIB, 2), 'total': round(ram.total / GIB, 2)},
            'disk': self.storage.sample(), 'net': self.network(), 'fan': None,
            'battery': {'pct': sensor_value(battery.percent, 0, 100), 'ac': battery.power_plugged} if battery else None,
        }
        for ident, name, adapter in self.slots:
            luid = adapter.luid if adapter else None
            supplemental = gpu_readings.get(luid, {})
            nvidia = nv.get(luid, {})
            gpu = {'name': firmware_text(adapter.name) if adapter else None}
            values = (
                ('load', loads.get(luid), sensor_value(supplemental.get('Load'), 0, 100)),
                ('temp', sensor_value(supplemental.get('Temp'), -99, 150), None),
                ('mhz', sensor_value(supplemental.get('Mhz'), 0, 20000), None),
                ('watts', sensor_value(supplemental.get('Watts'), 0, 10000), None),
            )
            for field, measured, fallback in values:
                readings = (nvidia.get(field), measured, fallback)
                gpu[field] = next((value for value in readings if value is not None), None)
            yield dict(base, id=ident, name=firmware_text(name) or '?', gpu=gpu)
