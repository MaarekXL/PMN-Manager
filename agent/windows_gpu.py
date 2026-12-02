"""Windows GPU inventory (DXGI) and activity (WDDM performance counters)."""

from collections import defaultdict
import csv
import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import dataclass, replace
from pathlib import Path
import os
import re
import subprocess
import uuid


VENDORS = {0x10DE: 'NVIDIA', 0x8086: 'Intel', 0x1002: 'AMD'}
ENGINE = re.compile(r'^pid_\d+_luid_0x([0-9a-f]+)_0x([0-9a-f]+)_phys_(\d+)_eng_(\d+)_', re.I)
ADAPTER_MEMORY = re.compile(r'luid_0x([0-9a-f]{1,8})_0x([0-9a-f]{1,8})_phys_\d+', re.I)
DXGI_ERROR_NOT_FOUND = 0x887A0002
DXGI_ADAPTER_FLAG_SOFTWARE = 2
PDH_MORE_DATA = 0x800007D2


@dataclass(frozen=True)
class Adapter:
    name: str
    vendor: int
    device: int
    subsystem: int
    dedicated_bytes: int
    luid: tuple[int, int]
    pci: tuple[int, int, int] | None = None

    @property
    def model_key(self):
        return f'{self.vendor:04x}:{self.device:04x}:{self.subsystem:08x}'

    @property
    def hardware_key(self):
        if self.pci is None:
            return self.model_key
        bus, device, function = self.pci
        return f'{self.model_key}@{bus:02x}:{device:02x}.{function}'


def resolve_adapters(reported, previous=()):
    """Keep one row per proven adapter and refuse uncertain duplicate identities."""
    previous_pci = {(a.luid, a.model_key): a.pci for a in previous if a.pci is not None}
    luids = defaultdict(list)
    for row in reported:
        if row.pci is None and (pci := previous_pci.get((row.luid, row.model_key))) is not None:
            row = replace(row, pci=pci)
        luids[row.luid].append(row)

    issues = []
    candidates = defaultdict(list)
    for rows in luids.values():
        locations = {row.pci for row in rows if row.pci is not None}
        if len({row.model_key for row in rows}) > 1 or len(locations) > 1:
            issues.append(f'Conflicting DXGI identities for {rows[0].name}. Telemetry blocked for these entries.')
            continue
        row = min(rows, key=lambda a: (a.pci is None, -a.dedicated_bytes, a.name))
        if len(rows) > 1:
            issues.append(f'Duplicate DXGI entries for {row.name} shared one adapter LUID.')
        candidates[row.hardware_key].append(row)

    models_with_location = {rows[0].model_key for rows in candidates.values() if rows[0].pci is not None}
    usable = []
    for rows in candidates.values():
        row = min(rows, key=lambda a: (-a.dedicated_bytes, a.luid, a.name))
        if row.pci is None and (len(rows) > 1 or row.model_key in models_with_location):
            issues.append(f'Unresolved PCI identity for {row.name}. Telemetry blocked for unlocated entries.')
            continue
        if len(rows) > 1:
            issues.append(f'Duplicate DXGI entries for {row.name} shared {row.hardware_key}.')
        usable.append(row)
    return usable, tuple(sorted(set(issues)))


class AdapterDescription(ct.Structure):
    _fields_ = [
        ('description', wt.WCHAR * 128), ('vendor', wt.UINT), ('device', wt.UINT),
        ('subsystem', wt.UINT), ('revision', wt.UINT), ('dedicated_video', ct.c_size_t),
        ('dedicated_system', ct.c_size_t), ('shared_system', ct.c_size_t),
        ('luid_low', wt.DWORD), ('luid_high', wt.LONG), ('flags', wt.UINT),
    ]


class OpenAdapter(ct.Structure):
    _fields_ = [('low', wt.DWORD), ('high', wt.DWORD), ('handle', wt.UINT)]


class AdapterQuery(ct.Structure):
    _fields_ = [('handle', wt.UINT), ('kind', wt.UINT), ('data', ct.c_void_p), ('size', wt.UINT)]


class PciAddressReader:
    def __init__(self):
        gdi = ct.WinDLL('gdi32.dll', winmode=0x800)
        self.open = gdi.D3DKMTOpenAdapterFromLuid
        self.open.argtypes = [ct.POINTER(OpenAdapter)]
        self.open.restype = wt.LONG
        self.query = gdi.D3DKMTQueryAdapterInfo
        self.query.argtypes = [ct.POINTER(AdapterQuery)]
        self.query.restype = wt.LONG
        self.close = gdi.D3DKMTCloseAdapter
        self.close.argtypes = [ct.POINTER(wt.UINT)]
        self.close.restype = wt.LONG

    def read(self, luid):
        high, low = luid
        adapter = OpenAdapter(low, high)
        if self.open(ct.byref(adapter)) != 0:
            return None
        try:
            values = (wt.UINT * 3)()
            query = AdapterQuery(adapter.handle, 6, ct.addressof(values), ct.sizeof(values))
            if self.query(ct.byref(query)) == 0:
                bus, device, function = values
                if bus <= 255 and device <= 31 and function <= 7:
                    return bus, device, function
            return None
        finally:
            self.close(ct.byref(wt.UINT(adapter.handle)))


def com_call(instance, slot, result, *parameters):
    table = ct.cast(instance, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
    return ct.WINFUNCTYPE(result, ct.c_void_p, *parameters)(table[slot])


def adapters(include_location=False):
    dxgi = ct.WinDLL('dxgi.dll', winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    create_factory = dxgi.CreateDXGIFactory1
    create_factory.argtypes = [ct.c_void_p, ct.POINTER(ct.c_void_p)]
    create_factory.restype = wt.LONG
    iid = ct.create_string_buffer(uuid.UUID('770aae78-f26f-4dba-a829-253c83d1b387').bytes_le)
    factory = ct.c_void_p()
    status = create_factory(iid, ct.byref(factory))
    if status < 0:
        raise OSError(f'CreateDXGIFactory1: 0x{status & 0xFFFFFFFF:08X}')

    result = []
    address_reader = None
    if include_location:
        try:
            address_reader = PciAddressReader()
        except (OSError, AttributeError):
            pass
    try:
        enum_adapters = com_call(factory, 12, wt.LONG, wt.UINT, ct.POINTER(ct.c_void_p))
        index = 0
        while True:
            adapter = ct.c_void_p()
            status = enum_adapters(factory, index, ct.byref(adapter))
            if status & 0xFFFFFFFF == DXGI_ERROR_NOT_FOUND:
                break
            if status < 0:
                raise OSError(f'EnumAdapters1: 0x{status & 0xFFFFFFFF:08X}')
            index += 1
            try:
                desc = AdapterDescription()
                get_desc = com_call(adapter, 10, wt.LONG, ct.POINTER(AdapterDescription))
                if get_desc(adapter, ct.byref(desc)) >= 0 and not desc.flags & DXGI_ADAPTER_FLAG_SOFTWARE:
                    luid = (desc.luid_high & 0xFFFFFFFF, desc.luid_low)
                    result.append(Adapter(
                        desc.description, desc.vendor, desc.device, desc.subsystem,
                        desc.dedicated_video, luid, address_reader.read(luid) if address_reader else None,
                    ))
            finally:
                com_call(adapter, 2, wt.ULONG)(adapter)
    finally:
        com_call(factory, 2, wt.ULONG)(factory)
    return result


class CounterValue(ct.Union):
    _fields_ = [('value', ct.c_double), ('alignment', ct.c_int64)]


class FormattedValue(ct.Structure):
    _fields_ = [('status', wt.DWORD), ('data', CounterValue)]


class FormattedItem(ct.Structure):
    _fields_ = [('name', wt.LPWSTR), ('reading', FormattedValue)]


def engine_load(rows):
    # Windows reports each process separately. Sum each physical engine across
    # processes, then use the busiest engine for the adapter's overall load.
    engines = defaultdict(float)
    for name, value in rows:
        match = ENGINE.match(name)
        if match and 0 <= value <= 100:
            high, low, physical, engine = match.groups()
            key = (int(high, 16), int(low, 16), int(physical), int(engine))
            engines[key] += value
    loads = {}
    for (high, low, _, _), value in engines.items():
        luid = (high, low)
        loads[luid] = max(loads.get(luid, 0), round(min(value, 100), 2))
    return loads


def dedicated_usage(rows):
    readings = defaultdict(list)
    for name, value in rows:
        match = ADAPTER_MEMORY.fullmatch(name)
        if match and 0 <= value < 2 ** 53 and int(value) == value:
            high, low = match.groups()
            readings[int(high, 16), int(low, 16)].append(int(value))
    # DXGI inventory does not map a linked adapter's physical nodes to PC IDs.
    return {luid: values[0] for luid, values in readings.items() if len(values) == 1}


class GpuCounters:
    def __init__(self):
        self.pdh = ct.WinDLL('pdh.dll', winmode=0x800)
        handle = ct.c_void_p
        ulong_ptr = ct.POINTER(wt.DWORD)
        functions = {
            'PdhOpenQueryW': [wt.LPCWSTR, ct.c_size_t, ct.POINTER(handle)],
            'PdhAddEnglishCounterW': [handle, wt.LPCWSTR, ct.c_size_t, ct.POINTER(handle)],
            'PdhCollectQueryData': [handle],
            'PdhGetFormattedCounterArrayW': [handle, wt.DWORD, ulong_ptr, ulong_ptr, ct.c_void_p],
            'PdhCloseQuery': [handle],
        }
        for name, signature in functions.items():
            function = getattr(self.pdh, name)
            function.argtypes = signature
            function.restype = wt.DWORD

        self.query, self.engine, self.dedicated = handle(), handle(), handle()
        if self.pdh.PdhOpenQueryW(None, 0, ct.byref(self.query)) != 0:
            return
        for path, target in ((r'\GPU Engine(*)\Utilization Percentage', self.engine),
                             (r'\GPU Adapter Memory(*)\Dedicated Usage', self.dedicated)):
            if self.pdh.PdhAddEnglishCounterW(self.query, path, 0, ct.byref(target)) != 0:
                target.value = None
        if not (self.engine or self.dedicated):
            self.close()
            return
        self.pdh.PdhCollectQueryData(self.query)

    def close(self):
        if self.query:
            self.pdh.PdhCloseQuery(self.query)
            self.query = ct.c_void_p()

    def sample(self):
        if not self.query or self.pdh.PdhCollectQueryData(self.query) != 0:
            return {}, {}
        return engine_load(self.rows(self.engine)), dedicated_usage(self.rows(self.dedicated))

    def rows(self, counter):
        if not counter:
            return ()
        get_array = self.pdh.PdhGetFormattedCounterArrayW
        size, count = wt.DWORD(), wt.DWORD()
        fmt = 0x00000200  # PDH_FMT_DOUBLE
        status = get_array(counter, fmt, ct.byref(size), ct.byref(count), None)
        # Counter instances can change between the size and data calls.
        for _ in range(3):
            if status != PDH_MORE_DATA or not size.value:
                return ()
            buffer = ct.create_string_buffer(size.value)
            status = get_array(counter, fmt, ct.byref(size), ct.byref(count), buffer)
            if status == 0:
                items = ct.cast(buffer, ct.POINTER(FormattedItem))
                return [(items[i].name, items[i].reading.data.value) for i in range(count.value)
                        if items[i].name and items[i].reading.status in (0, 1)]
        return ()


def sensor_value(value, minimum, maximum):
    try:
        value = float(value)
    except (ValueError, TypeError):
        return None
    return round(value, 2) if minimum <= value <= maximum else None


def nvidia_tool():
    windows = Path(os.environ.get('SystemRoot', r'C:\Windows'))
    program_files = Path(os.environ.get('ProgramW6432', os.environ.get('ProgramFiles', r'C:\Program Files')))
    return next((path for path in (
        windows / 'System32' / 'nvidia-smi.exe',
        program_files / 'NVIDIA Corporation' / 'NVSMI' / 'nvidia-smi.exe',
    ) if path.is_file()), None)


def nvidia_samples(tool, inventory):
    if not tool:
        return {}
    query = 'pci.device_id,pci.sub_device_id,utilization.gpu,temperature.gpu,clocks.current.graphics,power.draw'
    try:
        result = subprocess.run(
            [str(tool), f'--query-gpu={query}', '--format=csv,noheader,nounits'],
            capture_output=True, text=True, encoding='ascii', errors='replace', timeout=1.5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if result.returncode:
        return {}

    readings = defaultdict(list)
    for row in csv.reader(result.stdout.splitlines(), skipinitialspace=True):
        if len(row) != 6:
            continue
        try:
            device, subsystem = int(row[0], 16), int(row[1], 16)
        except ValueError:
            continue
        readings[device, subsystem].append({
            'load': sensor_value(row[2], 0, 100), 'temp': sensor_value(row[3], -99, 150),
            'mhz': sensor_value(row[4], 0, 20000), 'watts': sensor_value(row[5], 0, 10000),
        })

    # Leave ambiguous identical boards to their WDDM counters.
    matches = defaultdict(list)
    for adapter in inventory:
        if adapter.vendor == 0x10DE:
            matches[(adapter.device << 16) | adapter.vendor, adapter.subsystem].append(adapter.luid)
    return {luids[0]: readings[key][0] for key, luids in matches.items()
            if len(luids) == 1 and len(readings.get(key, ())) == 1}
