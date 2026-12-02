import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from windows_gpu import Adapter
from windows_profile import Profile, assign_id, collector_plan, read_lease_history, read_profile, reconcile, write_lease_history, write_profile
from windows_sender import adapter_client


NVIDIA = Adapter('RTX 4070', 0x10DE, 0x2786, 11, 12, (0, 10), (1, 0, 0))
INTEL = Adapter('Intel UHD 770', 0x8086, 0xA780, 10, 1, (0, 11), (0, 2, 0))
AMD = Adapter('AMD Radeon RX 7600', 0x1002, 9, 2, 8, (0, 12), (3, 0, 0))


class ProfileTest(unittest.TestCase):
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


if __name__ == '__main__':
    unittest.main()
