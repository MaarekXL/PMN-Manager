import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from windows_gpu import Adapter, dedicated_usage, resolve_adapters
from windows_install import ADMIN_OPTION, launch_administrator
from windows_profile import (GpuSlot, Profile, assign_id, collector_plan, gpu_profile_issues, read_lease_history,
                             read_profile, reconcile, write_lease_history, write_profile)
from windows_sender import adapter_client
from windows_stats import GIB, inspect_cpu_reading, inspect_vram, readings_by_adapter


NVIDIA = Adapter('RTX 4070', 0x10DE, 0x2786, 11, 12, (0, 10), (1, 0, 0))
INTEL = Adapter('Intel UHD 770', 0x8086, 0xA780, 10, 1, (0, 11), (0, 2, 0))
AMD = Adapter('AMD Radeon RX 7600', 0x1002, 9, 2, 8, (0, 12), (3, 0, 0))
ARC = Adapter('Intel(R) Arc(TM) A750 Graphics', 0x8086, 0x56A1, 0x3934172F, 8, (0, 13), (11, 0, 0))


class ProfileTest(unittest.TestCase):
    def test_administrator_opt_in_requires_windows_consent(self):
        sid = 'S-1-5-21-1-2-3-1001'
        with tempfile.TemporaryDirectory() as folder, patch('windows_install.install_dir', return_value=Path(folder)), \
                patch('windows_install.windows_identity', return_value=(sid, 3)), \
                patch('windows_install.is_administrator', return_value=False), \
                patch('windows_install.EventApi') as event_api, patch('windows_install.request_elevation') as request:
            self.assertEqual(launch_administrator(True), (False, ''))
            request.assert_not_called()
            (Path(folder) / ADMIN_OPTION).touch()
            event_api.return_value.open.return_value = None
            event_api.return_value.create.return_value = (1, False)
            request.return_value = False
            handled, notice = launch_administrator(True)
            self.assertFalse(handled)
            self.assertIn('standard rights', notice)
            request.assert_called_once_with(True, sid)
            request.return_value = True
            self.assertEqual(launch_administrator(False), (True, ''))
            with patch('windows_install.windows_identity', return_value=(sid, 2)):
                self.assertEqual(launch_administrator(False, sid), (False, ''))
            self.assertEqual(request.call_count, 2)

    def test_detect_all_and_keep_ids_when_order_changes(self):
        test = reconcile(Profile(), [INTEL, NVIDIA], enable_new=True)
        self.assertEqual([(x.name, x.pc_id, x.enabled) for x in test.slots],
                         [('RTX 4070', 0, True), ('Intel UHD 770', 1, True)])
        self.assertEqual(reconcile(test, [NVIDIA, INTEL]), test)
        self.assertEqual(reconcile(test, [NVIDIA]), test)
        self.assertEqual(len(collector_plan(test, [NVIDIA])[1]), 1)
        extra = reconcile(test, [NVIDIA, AMD])
        self.assertEqual((extra.slots[-1].pc_id, extra.slots[-1].enabled), (2, False))

    def test_swap_and_release(self):
        original = reconcile(Profile(), [NVIDIA, INTEL], enable_new=True)
        swapped = assign_id(original, INTEL.hardware_key, 0)
        self.assertEqual([x.pc_id for x in swapped.slots], [1, 0])
        cleared = assign_id(swapped, INTEL.hardware_key, None)
        self.assertFalse(cleared.slots[-1].enabled)
        cleared.validate()

    def test_legacy_migration_and_provisioning_preserve_other_ids(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            (path / 'agent.ini').write_text('[agent]\nname=Test\nid=4\ngpu=RTX\ngpu_slot=5=UHD\n', encoding='utf-8')
            old, provision = read_profile(path, [NVIDIA, INTEL, AMD])
            self.assertIsNone(provision)
            self.assertEqual([(x.pc_id, x.enabled) for x in old.slots], [(4, True), (5, True), (0, False)])
            write_profile(path, old)
            (path / 'provision.ini').write_text('[agent]\nid=6\ndisplay=192.0.2.10\n', encoding='utf-8')
            new, provision = read_profile(path, [NVIDIA, INTEL, AMD])
            self.assertEqual([x.pc_id for x in new.slots], [6, 5, 0])
            self.assertEqual(new.display, '192.0.2.10')
            self.assertEqual(provision.name, 'provision.ini')

    def test_id_exhaustion_and_ambiguous_hardware(self):
        cards = [Adapter(f'GPU {i}', 1, 2, 3, i, (0, i), (2, i, 0)) for i in range(17)]
        profile = reconcile(Profile(), cards, enable_new=True)
        self.assertEqual(sum(row.enabled for row in profile.slots), 16)
        self.assertEqual(sum(row.pc_id is None for row in profile.slots), 1)
        self.assertEqual(reconcile(Profile(), [NVIDIA, NVIDIA]).slots, ())

    def test_automatic_identity_and_legacy_fixed_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            (path / 'settings.json').write_text(
                '{"version":1,"display":"127.0.0.1","slots":[{"key":"' + NVIDIA.hardware_key +
                '","name":"RTX 4070","pc_id":9,"enabled":true}]}', encoding='utf-8')
            old, _ = read_profile(path, [NVIDIA, INTEL])
            self.assertEqual(old.slots[0].mode, 'fixed')
            self.assertEqual(collector_plan(old, [NVIDIA])[1][0][0], 9)
            new = replace(old, slots=(replace(old.slots[0], mode='automatic'), old.slots[1])).with_identity()
            write_profile(path, new)
            reread, _ = read_profile(path, [INTEL, NVIDIA])
            self.assertEqual(reread.installation_id, new.installation_id)
            self.assertEqual(collector_plan(reread, [INTEL, NVIDIA])[1][0][0], 255)
            identity = adapter_client(new.installation_id, NVIDIA.hardware_key)
            write_lease_history(path, new.endpoint, {identity: 3})
            self.assertEqual(read_lease_history(path, new.endpoint), {identity: 3})
            self.assertEqual(read_lease_history(path, ('another-pmn.local', 42100)), {})

    def test_techmaster_profile_migration_retains_canonical_assignment(self):
        legacy = GpuSlot(ARC.model_key, ARC.name, 1, False, 'automatic')
        current = GpuSlot(ARC.hardware_key, ARC.name, 2, True, 'automatic')
        radeon = GpuSlot(AMD.hardware_key, AMD.name, 0, True, 'automatic')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            saved = Profile(slots=(radeon, legacy, current)).with_identity()
            write_profile(path, saved)
            notices = []
            new, _ = read_profile(path, [AMD, ARC], migrated=notices)
            self.assertEqual(new.slots, (radeon, current))
            self.assertEqual(new.installation_id, saved.installation_id)
            self.assertIn('Reconciled', notices[0])
            _, slots = collector_plan(new, [AMD, ARC])
            self.assertEqual([gpu for _, _, gpu in slots], [AMD, ARC])
        legacy = replace(legacy, enabled=True, mode='fixed', pc_id=8)
        self.assertEqual(reconcile(Profile(slots=(legacy,)), [ARC]).slots, (replace(legacy, key=ARC.hardware_key),))

    def test_duplicate_enumeration_is_reported_without_hiding_identical_physical_cards(self):
        other_arc = replace(ARC, luid=(0, 14), pci=(12, 0, 0))
        no_address = replace(ARC, luid=(0, 15), pci=None)
        same_address = replace(ARC, luid=(0, 16))
        found, issues = resolve_adapters([AMD, ARC, no_address, ARC, other_arc, same_address])
        self.assertCountEqual(found, [AMD, ARC, other_arc])
        self.assertEqual(len(issues), 3)
        self.assertEqual(resolve_adapters([replace(ARC, pci=None)], previous=[ARC]), ([ARC], ()))
        profile = Profile(slots=(GpuSlot(ARC.hardware_key, ARC.name, 8, True),))
        self.assertEqual(reconcile(profile, [no_address], enable_new=True).slots, profile.slots)
        self.assertEqual(collector_plan(profile, [no_address])[1], [])
        self.assertIn('suspended', gpu_profile_issues(profile, [no_address])[0])

    def test_ryzen_zero_and_pawnio_status(self):
        raw = {'Kind': 'cpu', 'Temp': 0.0, 'TempSource': 'Core (Tctl/Tdie)'}
        result = inspect_cpu_reading([raw], 'access_denied', [])
        self.assertEqual(result[:3], (None, None, None))
        self.assertIn('access denied', result[3])
        self.assertIn('outside the accepted range', inspect_cpu_reading([raw], 'available', [])[3])
        good = dict(raw, Temp=50.500008, Watts=39.31)
        self.assertEqual(inspect_cpu_reading([good], 'available', []), (50.5, 39.31, 'Core (Tctl/Tdie)', ''))
        self.assertIsNone(inspect_cpu_reading([good, good], 'available', [])[0])

    def test_intel_sensor_id_and_ambiguous_measurements(self):
        row = {'Kind': 'Intel', 'Name': 'Driver spelling', 'Device': '0x56A1', 'Temp': 50}
        self.assertEqual(readings_by_adapter([INTEL, ARC], [row]), {ARC.luid: row})
        issues = []
        self.assertEqual(readings_by_adapter([INTEL, ARC], [row, row], issues), {})
        self.assertIn('Duplicate sensor readings', issues[0])

    def test_vram_is_attributed_to_each_dxgi_adapter(self):
        nvidia = replace(NVIDIA, dedicated_bytes=12 * GIB)
        intel = replace(INTEL, dedicated_bytes=int(0.125 * GIB))
        usage = dedicated_usage([
            ('luid_0x00000000_0x0000000a_phys_0', 2.5 * GIB),
            ('luid_0x00000000_0x0000000b_phys_0', 0),
            ('luid_0x00000000_0x0000000c_phys_0', float('nan')),
            ('unrelated', 6 * GIB),
        ])
        self.assertEqual(inspect_vram(nvidia, usage), ({'used': 2.5, 'total': 12}, ''))
        self.assertEqual(inspect_vram(intel, usage), ({'used': 0, 'total': 0.12}, ''))
        self.assertNotIn(AMD.luid, usage)

    def test_unavailable_or_ambiguous_vram_is_not_estimated(self):
        vram = replace(AMD, dedicated_bytes=8 * GIB)
        ambiguous = dedicated_usage([
            ('luid_0x00000000_0x0000000c_phys_0', 2 * GIB),
            ('luid_0x00000000_0x0000000c_phys_1', 3 * GIB),
        ])
        self.assertEqual(inspect_vram(vram, ambiguous)[0], {'used': None, 'total': 8})
        self.assertIn('outside', inspect_vram(vram, {vram.luid: 9 * GIB})[1])
        self.assertEqual(inspect_vram(replace(vram, dedicated_bytes=0), {vram.luid: GIB})[0],
                         {'used': None, 'total': None})


if __name__ == '__main__':
    unittest.main()
