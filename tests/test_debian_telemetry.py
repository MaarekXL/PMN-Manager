import hmac
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'agent'))

from pc_stats_agent import discover_gpus, gpu_plan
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
