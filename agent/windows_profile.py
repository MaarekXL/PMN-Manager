"""Installed telemetry settings and stable GPU-to-PC-ID assignments."""

import configparser
from collections import Counter
from dataclasses import asdict, dataclass, replace
import ipaddress
import json
import os
import re
import socket
from types import SimpleNamespace
import uuid

from pmn_lease import AUTO_ID, HEX_KEY
from windows_stats import select_gpu


IDS = range(16)
HOST_LABEL = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', re.I)


@dataclass(frozen=True)
class GpuSlot:
    key: str
    name: str
    pc_id: int | None
    enabled: bool
    mode: str = 'fixed'


@dataclass(frozen=True)
class Profile:
    display: str = ''
    port: int = 42100
    name: str = ''
    interval: float = 1.0
    sensors: bool = True
    storage: str = 'all'
    interface: str = ''
    paused: bool = False
    slots: tuple[GpuSlot, ...] = ()
    installation_id: str = ''
    pairing_blob: str = ''

    @property
    def endpoint(self):
        return (self.display.rstrip('.').casefold(), self.port)

    def with_identity(self):
        if not self.installation_id and any(row.mode == 'automatic' for row in self.slots):
            return replace(self, installation_id=uuid.uuid4().hex)
        return self

    def validate(self):
        if self.display:
            host = self.display.removesuffix('.')
            try:
                ipaddress.IPv4Address(self.display)
            except ipaddress.AddressValueError:
                if (len(host) > 253 or not all(HOST_LABEL.fullmatch(label) for label in host.split('.'))
                        or all(char.isdigit() or char == '.' for char in host)):
                    raise ValueError('Enter an IPv4 address or host name without a URL or port.') from None
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError('UDP port must be between 1 and 65535.')
        if not 0.25 <= self.interval <= 5:
            raise ValueError('Update interval must be between 0.25 and 5 seconds.')
        if len(self.name) > 48:
            raise ValueError('PC name must be at most 48 characters.')
        if not self.storage:
            raise ValueError('Storage must be “all” or a drive path.')
        if not isinstance(self.installation_id, str) or (self.installation_id and not HEX_KEY.fullmatch(self.installation_id)):
            raise ValueError('Invalid Windows installation identity.')
        if not isinstance(self.pairing_blob, str) or len(self.pairing_blob) > 2048:
            raise ValueError('Invalid protected display pairing.')
        assigned = set()
        keys = set()
        for row in self.slots:
            if not row.key or row.key in keys or type(row.enabled) is not bool:
                raise ValueError('The GPU list contains a duplicate hardware entry.')
            keys.add(row.key)
            if row.mode not in ('fixed', 'automatic'):
                raise ValueError('Choose Fixed or Automatic for each GPU.')
            if row.mode == 'automatic':
                if row.pc_id is not None and (type(row.pc_id) is not int or row.pc_id not in IDS):
                    raise ValueError('A saved fixed PC ID must be between 0 and 15.')
                continue
            if row.pc_id is None and not row.enabled:
                continue
            if type(row.pc_id) is not int or row.pc_id not in IDS or row.pc_id in assigned:
                raise ValueError('Each enabled GPU needs a distinct PC ID from 0 to 15.')
            assigned.add(row.pc_id)


def adapter_map(inventory):
    counts = Counter(adapter.hardware_key for adapter in inventory)
    return {adapter.hardware_key: adapter for adapter in inventory if counts[adapter.hardware_key] == 1}


def location_aliases(inventory):
    addresses = {}
    for adapter in adapter_map(inventory).values():
        if adapter.pci is not None:
            addresses.setdefault(adapter.model_key, []).append(adapter.hardware_key)
    return addresses


def hidden_gpu_slot(key, inventory, addresses):
    return key not in inventory and '@' not in key and key in addresses


def gpu_profile_issues(profile, inventory):
    known = adapter_map(inventory)
    addresses = location_aliases(inventory)
    issues = []
    for row in profile.slots:
        if hidden_gpu_slot(row.key, known, addresses):
            matches = addresses[row.key]
            if len(matches) > 1:
                issues.append(f'{row.name} has an old setting without a PCI address. Select the intended card by address.')
        elif '@' in row.key and row.key not in known and row.key.split('@', 1)[0] in known:
            issues.append(f'{row.name} is reported without its saved PCI address. Telemetry for that assignment is suspended.')
    return issues


def gpu_migrations(previous, current):
    kept = {row.key: row for row in current.slots}
    messages = []
    for row in previous.slots:
        if row.key in kept:
            continue
        matches = [item for key, item in kept.items() if key.startswith(row.key + '@')]
        if len(matches) == 1:
            target = matches[0]
            if row.enabled and (row.mode, row.pc_id, row.enabled) != (target.mode, target.pc_id, target.enabled):
                messages.append(f'{row.name} had conflicting saved assignments. Kept the settings for {target.key}.')
            else:
                messages.append(f'Reconciled the old GPU assignment for {row.name} with {target.key}.')
    return messages


def reconcile(profile, inventory, *, enable_new=False):
    known = adapter_map(inventory)
    addresses = location_aliases(inventory)
    saved = {row.key: row for row in profile.slots}
    slots = []
    for row in profile.slots:
        key = row.key
        if key.startswith('legacy:'):
            try:
                candidate = select_gpu(tuple(known.values()), key.removeprefix('legacy:'))
            except ValueError:
                pass
            else:
                if not any(other.key == candidate.hardware_key for other in profile.slots + tuple(slots)):
                    key = candidate.hardware_key
        elif hidden_gpu_slot(key, known, addresses) and len(addresses[key]) == 1:
            target = addresses[key][0]
            if target not in saved:
                key = target
            else:
                continue
        slots.append(replace(row, key=key, name=known[key].name if key in known else row.name))

    used = {row.pc_id for row in slots if row.mode == 'fixed'}
    existing = {row.key for row in slots}
    previously_located = {key.split('@', 1)[0] for key in existing if '@' in key}
    for key, adapter in sorted(known.items(), key=lambda item: (-item[1].dedicated_bytes, item[0])):
        if key in existing or (adapter.pci is None and adapter.model_key in previously_located):
            continue
        slot = next((ident for ident in IDS if ident not in used), None)
        used.add(slot)
        slots.append(GpuSlot(key, adapter.name, slot, enable_new and slot is not None))
    return replace(profile, slots=tuple(slots))


def assign_id(profile, key, new_id):
    selected = next(row for row in profile.slots if row.key == key)
    if selected.mode != 'fixed':
        raise ValueError('Select Fixed mode before assigning a local PC ID.')
    if new_id is not None and new_id not in IDS:
        raise ValueError('PC ID must be between 0 and 15.')
    return replace(profile, slots=tuple(
        replace(row, pc_id=new_id, enabled=row.enabled and new_id is not None) if row.key == key
        else replace(row, pc_id=selected.pc_id, enabled=row.enabled and selected.pc_id is not None)
        if new_id is not None and row.mode == 'fixed' and row.pc_id == new_id else row
        for row in profile.slots
    ))


def _legacy_section(path):
    parser = configparser.ConfigParser(interpolation=None)
    with path.open(encoding='utf-8-sig') as file:
        parser.read_file(file)
    return parser['agent']


def _preferences(profile, section):
    readers = {'port': section.getint, 'interval': section.getfloat, 'sensors': section.getboolean}
    keys = ('display', 'port', 'name', 'interval', 'sensors', 'storage', 'interface')
    return replace(profile, **{
        key: readers[key](key) if key in readers else section[key].strip()
        for key in keys if key in section
    })


def _legacy_slots(section, inventory, profile, *, overlay=False):
    if not {'id', 'gpu', 'gpu_slot'}.intersection(section):
        return profile
    known = adapter_map(inventory)
    main = max(known.values(), key=lambda adapter: adapter.dedicated_bytes, default=None)
    previous = profile.slots if overlay else ()
    first = previous[0] if previous else None
    requested = [(section.getint('id', first.pc_id if first and first.pc_id is not None else 0),
                  section.get('gpu', '').strip(), first if 'gpu' not in section else None)]
    for line in section.get('gpu_slot', '').splitlines():
        if line.strip():
            ident, selector = line.split('=', 1)
            requested.append((int(ident), selector.strip(), None))
    slots = []
    for ident, selector, retained in requested:
        if retained:
            slots.append(replace(retained, pc_id=ident, enabled=True, mode='fixed')
                         if 'id' in section or retained.mode == 'fixed' else retained)
            continue
        try:
            adapter = select_gpu(tuple(known.values()), selector) if selector else main
        except ValueError:
            adapter = None
        if adapter:
            row = GpuSlot(adapter.hardware_key, adapter.name, ident, True)
        elif selector:
            row = GpuSlot(f'legacy:{selector}', selector, ident, True)
        else:
            row = GpuSlot('system', 'System telemetry', ident, True)
        slots.append(row)
    if previous:
        tail = previous[2 if 'gpu_slot' in section else 1:]
        slots.extend(row for row in tail if row.key not in {slot.key for slot in slots})
    return replace(profile, slots=tuple(slots))


def read_profile(directory, inventory, *, migrated=None):
    """Return settings plus any provisioning file to consume after a successful save."""
    settings = directory / 'settings.json'
    legacy = directory / 'agent.ini'
    provision = directory / 'provision.ini'
    try:
        if settings.is_file():
            saved = json.loads(settings.read_text(encoding='utf-8'))
            if saved.pop('version') != 1:
                raise ValueError('Unsupported settings file version.')
            saved['slots'] = tuple(GpuSlot(**row) for row in saved.get('slots', ()))
            profile = Profile(**saved)
        elif legacy.is_file():
            section = _legacy_section(legacy)
            profile = _legacy_slots(section, inventory, _preferences(Profile(), section))
        else:
            profile = reconcile(Profile(), inventory, enable_new=True)
            if not profile.slots:
                profile = replace(profile, slots=(GpuSlot('system', 'System telemetry', 0, True),))
        if provision.is_file():
            section = _legacy_section(provision)
            previous_endpoint = profile.endpoint
            profile = _legacy_slots(section, inventory, _preferences(profile, section),
                                    overlay=settings.is_file() or legacy.is_file())
            if profile.endpoint != previous_endpoint:
                profile = replace(profile, pairing_blob='')
        previous = profile
        profile = reconcile(profile, inventory)
        profile.validate()
        if migrated is not None:
            migrated.extend(gpu_migrations(previous, profile))
    except (OSError, configparser.Error, KeyError, TypeError, ValueError, UnicodeError) as error:
        raise ValueError(f'Could not load PMN settings. {error}') from error
    return profile, provision if provision.is_file() else None


def write_profile(directory, profile):
    profile.validate()
    _write_json(directory / 'settings.json', {'version': 1, **asdict(profile)})


def _write_json(path, data):
    temporary = path.with_suffix('.tmp')
    with temporary.open('w', encoding='utf-8') as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.write('\n')
        file.flush()
        os.fsync(file.fileno())
    temporary.replace(path)


def read_lease_history(directory, endpoint):
    try:
        history = json.loads((directory / 'leases.json').read_text(encoding='utf-8'))
        if history['endpoint'] == list(endpoint):
            return {key: pc_id for key, pc_id in history['ids'].items()
                    if HEX_KEY.fullmatch(key) and type(pc_id) is int and pc_id in IDS}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return {}


def write_lease_history(directory, endpoint, ids):
    _write_json(directory / 'leases.json', {'endpoint': endpoint, 'ids': ids})


def collector_plan(profile, inventory, sample=False):
    adapter_by_key = adapter_map(inventory)
    hostname = profile.name or socket.gethostname()
    selected = [row for row in profile.slots
                if row.enabled and (row.key in adapter_by_key or row.key == 'system')]
    slots = []
    for row in selected:
        adapter = adapter_by_key.get(row.key)
        name = hostname
        if len(selected) > 1 and adapter:
            label = ' / ' + adapter.name[:32]
            name = hostname[:48 - len(label)] + label
        slots.append((AUTO_ID if row.mode == 'automatic' else row.pc_id, name, adapter))
    args = SimpleNamespace(
        display=profile.display, port=profile.port, interval=profile.interval, sensors=profile.sensors,
        storage=profile.storage, interface=profile.interface or None, sample=sample,
    )
    return args, slots
