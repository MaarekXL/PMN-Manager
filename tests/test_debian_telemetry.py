import hmac
from pathlib import Path
import socket
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'agent'))

from pc_stats_agent import GIB, LinuxGpu, LinuxTelemetry, discover_gpus, gpu_plan, intel_reclaimable_mib
from pmn_lease import AUTO_ID, LeaseClient, client_id


class DebianTelemetryTest(unittest.TestCase):
    def test_map_and_pci_identity(self):
        plan = gpu_plan('0000:03:00.0=auto,0000:00:02.0=0,system=off')
        self.assertEqual(list(plan.values()), [AUTO_ID, 0, None])
        with self.assertRaisesRegex(ValueError, 'ID 0 appears twice'):
            gpu_plan('0000:00:02.0=0,system=0')
        with self.assertRaisesRegex(ValueError, 'Only 16'):
            gpu_plan(','.join(f'0000:{i:02x}:00.0=auto' for i in range(17)))
        self.assertNotEqual(client_id('one', 'system'), client_id('two', 'system'))

    def test_inventory_order_is_independent_of_card_number(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for address, card in [('0000:03:00.0', 'card0'), ('0000:00:02.0', 'card7')]:
                dev = root / address
                (dev / 'drm' / card).mkdir(parents=True)
                (dev / 'class').write_text('0x030000')
                (dev / 'vendor').write_text('0x8086')
            result = discover_gpus(root)
            self.assertEqual(list(result), ['0000:00:02.0', '0000:03:00.0'])
            self.assertEqual(result['0000:00:02.0'].card.name, 'card7')

    def test_capacity_includes_fixed_ids_in_the_automatic_range(self):
        automatic = ','.join(f'0000:{i:02x}:00.0=auto' for i in range(7))
        self.assertEqual(len(gpu_plan(automatic + ',system=0,0000:07:00.0=8')), 9)
        with self.assertRaisesRegex(ValueError, 'PC1 to PC7 have room for seven assignments'):
            gpu_plan(automatic + ',system=1')
        with self.assertRaisesRegex(ValueError, 'PC1 to PC7 have room for seven assignments'):
            gpu_plan(automatic + ',system=auto')

    def test_vram_is_reported_at_the_root_for_each_gpu(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            amd = root / '0000:01:00.0'
            amd.mkdir()
            (amd / 'mem_info_vram_used').write_text('0\n')
            (amd / 'mem_info_vram_total').write_text(f'{8 * GIB}\n')
            (amd / 'mem_info_gtt_total').write_text(f'{32 * GIB}\n')
            models = {
                amd.name: LinuxGpu(amd, None, '0x1002', 'amdgpu', 'Radeon'),
                '0000:02:00.0': LinuxGpu(root / '0000:02:00.0', None, '0x10de', 'nvidia', 'GeForce'),
                '0000:03:00.0': LinuxGpu(root / '0000:03:00.0', None, '0x10de', 'nvidia', 'GeForce'),
                '0000:00:02.0': LinuxGpu(root / '0000:00:02.0', None, '0x8086', 'i915', 'Iris Xe'),
            }
            assignments = {address: index for index, address in enumerate(models)}
            rows = ('00000000:03:00.0, GeForce B, 10, 52, 2200, 20, [N/A], 8192\n'
                    '00000000:02:00.0, GeForce A, 20, 54, 2300, 40, 1536, 12288\n')
            args = SimpleNamespace(single_gpu=False, name='debian')
            with (patch('pc_stats_agent.Collector') as collector,
                  patch('pc_stats_agent.shutil.which', return_value='/usr/bin/nvidia-smi'),
                  patch('pc_stats_agent.command_output', return_value=rows) as command):
                collector.return_value.sample.return_value = {'v': 1, 'cpu': {'name': 'CPU', 'watts': None}}
                telemetry = LinuxTelemetry(args, models, assignments, key=None)
                samples = [sample for _, sample in telemetry.samples()]
                self.assertEqual([sample['vram'] for sample in samples],
                                 [{'used': 0, 'total': 8}, {'used': 1.5, 'total': 12}, None, None])
                self.assertTrue(all('vram' not in sample['gpu'] for sample in samples))
                self.assertEqual(samples[2]['gpu']['temp'], 52)
                command.assert_called_once()
                self.assertIn('memory.used,memory.total', command.call_args.args[0][1])

    def test_i915_buffer_counter_requires_an_integrated_memory_region(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            device = root / '0000:00:02.0'
            card = device / 'drm' / 'card2'
            gpu = LinuxGpu(device, card, '0x8086', 'i915', 'Iris Xe')
            service = root / 'service'
            service.mkdir()
            debug = root / 'debug' / device.name
            debug.mkdir(parents=True)
            counter = service / card.name
            fixture = '1053 shrinkable [0 free] objects, 622628864 bytes\nsystem: total:0x03d5692000 bytes\n'
            counter.write_text(fixture + 'stolen-local: total:0x0003c00000 bytes\n')
            self.assertIsNone(intel_reclaimable_mib(gpu, service, debug.parent))
            (debug / 'i915_gem_objects').write_text(fixture + 'stolen-system: total:0x0003c00000 bytes\n')
            self.assertEqual(intel_reclaimable_mib(gpu, service, debug.parent), 593.79)
            counter.write_text('0 shrinkable [0 free] objects, 0 bytes\nstolen-system: total:0x03c00000 bytes\n')
            self.assertEqual(intel_reclaimable_mib(gpu, service, debug.parent), 0)

    def test_signed_wire_and_ack(self):
        key = b'1234567890abcdef1234567890abcdef'
        boot = b'a' * 32
        stamp = b'12345678'
        identity = 'b' * 32
        fixture = {'v': 1, 'id': AUTO_ID, 'name': 'debian'}
        errors = []

        def sign(body):
            return hmac.digest(key, body, 'sha256').hex().encode('ascii')

        def server(display):
            try:
                raw, peer = display.recvfrom(1024)
                query, nonce, signature = raw.split(b'|')
                self.assertEqual(query, b'Q')
                self.assertEqual(signature, sign(b'Q|' + nonce))
                hello = b'|'.join((b'H', nonce, boot, stamp, b'1'))
                display.sendto(hello + b'|' + sign(hello), peer)
                raw, _ = display.recvfrom(1024)
                frame, actual_stamp, client, signature, data = raw.split(b'|', 4)
                self.assertEqual((frame, actual_stamp, client), (b'T', stamp, identity.encode('ascii')))
                self.assertEqual(signature, sign(b'|'.join((b'T', boot, stamp, client, data))))
                self.assertIn(b'"id":255', data)
                ack = b'|'.join((b'A', boot, stamp, client, b'ok', b'1', b'3'))
                display.sendto(ack + b'|' + b'0' * 64, peer)
                display.sendto(ack + b'|' + sign(ack), peer)
            except Exception as error:
                errors.append(error)

        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as display, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            display.bind(('127.0.0.1', 0))
            display.settimeout(2)
            sender.connect(display.getsockname())
            worker = threading.Thread(target=server, args=(display,))
            worker.start()
            try:
                self.assertEqual(LeaseClient(sender, key).send([(identity, fixture)]), ({identity: ('ok', 1)}, 3))
            finally:
                worker.join()
            self.assertEqual(errors, [])


if __name__ == '__main__':
    unittest.main()
