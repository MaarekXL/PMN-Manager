"""Loopback tests for the Windows sender and the documented firmware frames."""

import base64
from concurrent.futures import ThreadPoolExecutor
import hmac
import json
from pathlib import Path
import socket
import sys
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pmn_lease import LeaseCancelled, LeaseClient
from windows_pairing import protect_key, unprotect_key
from windows_sender import WindowsBatch, adapter_client


KEY = b'0123456789abcdef0123456789abcdef'  # Published protocol test vector.
GPU_A = adapter_client('00000000000000000000000000000001', 'PCI-a')
GPU_B = adapter_client('00000000000000000000000000000001', 'PCI-b')


def sign(body, key=KEY):
    return hmac.digest(key, body, 'sha256').hex().encode('ascii')


def sample(client, ident=255):
    return (client, {'v': 1, 'id': ident, 'name': 'test|desktop'})


class Peer:
    def __init__(self):
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind(('127.0.0.1', 0))
        self.socket.settimeout(0.05)
        self.stopped = threading.Event()
        self.sources = set()
        self.history = []
        self.boot = b'a' * 32
        self.stamp = 0
        self.key = KEY
        self.drop = False
        self.suppress_discovery = False
        self.foreign_ack = False
        self.mask = 1  # An existing fixed stream on PC0.
        self.assignments = {}

    def __enter__(self):
        self.worker = threading.Thread(target=self.run, daemon=True)
        self.worker.start()
        return self

    def __exit__(self, *_):
        self.stopped.set()
        self.worker.join(timeout=1)
        self.socket.close()

    def connected_sender(self):
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sender.connect(self.socket.getsockname())
        return sender

    def run(self):
        while not self.stopped.is_set():
            try:
                packet, address = self.socket.recvfrom(1500)
            except TimeoutError:
                continue
            self.sources.add(address)
            self.history.append(packet)
            if packet.startswith(b'Q|') and not self.suppress_discovery:
                body, signature = packet.rsplit(b'|', 1)
                if signature != sign(body, self.key):
                    continue
                self.stamp += 1
                challenge = b'H|' + body[2:] + b'|' + self.boot + f'|{self.stamp}|{self.mask}'.encode()
                self.socket.sendto(challenge + b'|' + sign(challenge, self.key), address)
            elif packet.startswith(b'T|'):
                _, stamp, client, signature, data = packet.split(b'|', 4)
                if signature != sign(b'T|' + self.boot + b'|' + stamp + b'|' + client + b'|' + data, self.key):
                    continue
                if json.loads(data)['id'] != 255:
                    continue
                ident = self.assignments.get(client)
                if ident is None:
                    ident = next((i for i in range(1, 8) if not self.mask & (1 << i)), -1)
                if ident >= 0:
                    self.assignments[client] = ident
                    self.mask |= 1 << ident
                status = 'ok' if ident >= 0 else 'full'
                ack = b'A|' + self.boot + b'|' + stamp + b'|' + client + f'|{status}|{ident}|{self.mask}'.encode()
                if self.foreign_ack:
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as foreign:
                        foreign.sendto(ack + b'|' + sign(ack, self.key), address)
                elif not self.drop:
                    self.socket.sendto(ack + b'|' + sign(ack, self.key), address)
                else:
                    self.socket.sendto(ack + b'|' + b'0' * 64, address)


class WindowsLeaseTest(unittest.TestCase):
    def test_hmac_vectors(self):
        client = LeaseClient(None, KEY)
        vectors = {
            b'Q|00000000000000000000000000000001':
                b'5a8df7a8510b701bc9f4d9d37ed20698c502173b2e830a15ce91de6e7eca2676',
            b'H|00000000000000000000000000000001|aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa|12345678|1':
                b'd3e9ad4a80f42012afd4ce392d79e1522ae4a4cf169d30c28398e2fa2bfd95ac',
            b'T|aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa|12345678|bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb|{"v":1,"id":255,"name":"win11"}':
                b'c11e43a06ab782629e2eb1fa53b4bb600bf4728f4007dc2262aec916e1986906',
            b'A|aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa|12345678|bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb|ok|1|3':
                b'0461d9658cb2838bac1b943251a4ec4f951def45f0f4be9d39fe740022600ffb',
        }
        for body, signature in vectors.items():
            self.assertEqual(client.sign(body), signature)

    def test_mixed_batch_stable_ids_and_one_socket(self):
        with Peer() as peer, peer.connected_sender() as sender:
            batch = WindowsBatch(sender, KEY, threading.Event())
            first = batch.send([sample(None, 8), sample(GPU_A), sample(GPU_B)])
            self.assertTrue(first.fixed_sent)
            self.assertEqual(first.automatic, {GPU_A: ('ok', 1), GPU_B: ('ok', 2)})
            self.assertEqual(first.occupied, 7)
            second = batch.send([sample(GPU_B), sample(GPU_A)])
            self.assertEqual(second.automatic, first.automatic)
            self.assertEqual(len(peer.sources), 1)
            self.assertEqual(json.loads(peer.history[0])['id'], 8)

    def test_pool_exhaustion_and_rediscovery(self):
        with Peer() as peer, peer.connected_sender() as sender:
            batch = WindowsBatch(sender, KEY, threading.Event())
            peer.mask = 255
            self.assertEqual(batch.send([sample(GPU_A)]).automatic[GPU_A], ('full', -1))
            peer.mask &= ~(1 << 6)
            self.assertEqual(batch.send([sample(GPU_A)]).automatic[GPU_A], ('ok', 6))
            peer.boot = b'b' * 32
            peer.mask = 1
            peer.assignments.clear()
            self.assertEqual(batch.send([sample(GPU_A)]).automatic[GPU_A], ('ok', 1))
            peer.key = b'f' * 32
            self.assertEqual(batch.send([sample(GPU_A)]).automatic[GPU_A], ('unconfirmed', -1))

    def test_two_installations_receive_distinct_ids(self):
        barrier = threading.Barrier(2)

        def reserve(peer, client):
            with peer.connected_sender() as sender:
                barrier.wait(timeout=2)
                return WindowsBatch(sender, KEY, threading.Event()).send([sample(client)]).automatic[client]

        other_client = adapter_client('00000000000000000000000000000002', 'PCI-a')
        with Peer() as peer, ThreadPoolExecutor(max_workers=2) as workers:
            first = workers.submit(reserve, peer, GPU_A)
            second = workers.submit(reserve, peer, other_client)
            self.assertEqual({first.result(), second.result()}, {('ok', 1), ('ok', 2)})
            self.assertEqual(len(peer.sources), 2)

    def test_invalid_mac_and_wrong_source_are_unconfirmed(self):
        with Peer() as peer, peer.connected_sender() as sender:
            batch = WindowsBatch(sender, KEY, threading.Event())
            peer.drop = True
            self.assertEqual(batch.send([sample(GPU_A)]).automatic[GPU_A], ('unconfirmed', -1))
            peer.foreign_ack = True
            self.assertEqual(batch.send([sample(GPU_A)]).automatic[GPU_A], ('unconfirmed', -1))
            self.assertTrue(all(packet[:2] in (b'Q|', b'T|') for packet in peer.history))

    def test_cancelled_discovery_and_missing_key_have_no_fallback(self):
        stop = threading.Event()
        with Peer() as peer, peer.connected_sender() as sender:
            peer.suppress_discovery = True
            result = WindowsBatch(sender, None, stop).send([sample(GPU_A)])
            self.assertEqual(result.automatic[GPU_A], ('pairing', -1))
            self.assertFalse(result.sent)
            started = time.monotonic()
            timer = threading.Timer(0.025, stop.set)
            timer.start()
            try:
                with self.assertRaises(LeaseCancelled):
                    WindowsBatch(sender, KEY, stop).send([sample(GPU_A)])
            finally:
                timer.cancel()
                timer.join()
            self.assertLess(time.monotonic() - started, 0.3)
            self.assertTrue(all(packet.startswith(b'Q|') for packet in peer.history))

    @unittest.skipUnless(sys.platform == 'win32', 'DPAPI is available on Windows only')
    def test_user_scoped_key_storage(self):
        protected = protect_key(KEY.decode())
        self.assertNotIn(KEY, base64.b64decode(protected))
        self.assertEqual(unprotect_key(protected), KEY)
        with self.assertRaises(ValueError):
            unprotect_key('bad data')
        with self.assertRaises(ValueError):
            protect_key(KEY.decode().upper())


if __name__ == '__main__':
    unittest.main()
