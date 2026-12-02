"""Authenticated PMN slot discovery and per-sample reservations over UDP."""

import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import socket
import sys
import time


AUTO_ID = 255
AUTOMATIC_SLOTS = range(1, 8)
HEX_KEY = re.compile(r'[0-9a-f]{32}')
WIRE_LIMIT = 1024


def read_key(path):
    key = Path(path).read_text(encoding='ascii').strip()
    if not HEX_KEY.fullmatch(key):
        raise ValueError('The telemetry key must contain 32 lowercase hexadecimal characters.')
    return key.encode('ascii')


def client_id(machine, adapter):
    return hashlib.sha256(f'pmn-telemetry:{machine}:{adapter}'.encode()).hexdigest()[:32]


class LeaseClient:
    def __init__(self, sender, key):
        self.sender = sender
        self.key = key

    def sign(self, value):
        return hmac.digest(self.key, value, 'sha256').hex().encode('ascii')

    def receive(self, deadline):
        while (remaining := deadline - time.monotonic()) > 0:
            self.sender.settimeout(remaining)
            try:
                packet = self.sender.recv(256)
            except TimeoutError:
                return
            body, _, signature = packet.rpartition(b'|')
            if hmac.compare_digest(self.sign(body), signature):
                yield body.split(b'|')

    def discover(self):
        nonce = secrets.token_hex(16).encode('ascii')
        body = b'Q|' + nonce
        self.sender.send(body + b'|' + self.sign(body))
        for fields in self.receive(time.monotonic() + 0.35):
            if len(fields) == 5 and fields[:2] == [b'H', nonce]:
                _, _, boot, stamp, mask = fields
                return boot, stamp, int(mask)
        raise TimeoutError('No signed response from the display. Check its address and telemetry key.')

    def send(self, samples):
        boot, stamp, occupied = self.discover()
        pending = set()
        for identity, sample in samples:
            client = identity.encode('ascii')
            data = json.dumps(sample, ensure_ascii=True, separators=(',', ':'), allow_nan=False).encode('ascii')
            if len(data) >= WIRE_LIMIT:
                raise ValueError('A telemetry datagram exceeds the display packet limit.')
            header = stamp + b'|' + client
            signature = self.sign(b'T|' + boot + b'|' + header + b'|' + data)
            self.sender.send(b'T|' + header + b'|' + signature + b'|' + data)
            pending.add(client)

        results = {}
        for fields in self.receive(time.monotonic() + 0.35):
            if len(fields) != 7 or fields[:3] != [b'A', boot, stamp] or fields[3] not in pending:
                continue
            _, _, _, client, result, raw_id, raw_occupied = fields
            pending.remove(client)
            occupied = int(raw_occupied)
            results[client.decode('ascii')] = (result.decode('ascii'), int(raw_id))
            if not pending:
                break
        for client in pending:
            results[client.decode('ascii')] = ('unconfirmed', -1)
        return results, occupied


def send_managed(args, collect, key):
    previous = None
    next_log = 0
    destination = None
    refresh_address = 0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        client = LeaseClient(sender, key)
        while True:
            started = time.monotonic()
            try:
                if destination is None or started >= refresh_address:
                    address = socket.gethostbyname(args.display)
                    sender.connect((address, args.port))
                    destination = address
                    refresh_address = started + 30
                samples = list(collect())
                if samples:
                    results, mask = client.send(samples)
                    labels = {identity: sample['name'] for identity, sample in samples}
                    statuses = {'busy': 'ID occupied', 'full': 'no automatic slot available', 'stale': 'sample replaced',
                                'unconfirmed': 'delivery unconfirmed'}
                    summary = '; '.join(f'{labels[identity]}: ' + (f'PC{id} confirmed' if status == 'ok' else
                                         statuses.get(status, status)) for identity, (status, id) in sorted(results.items()))
                    all_confirmed = all(status == 'ok' for status, _ in results.values())
                    if not all_confirmed:
                        occupied = ', '.join(str(id) for id in range(16) if mask & (1 << id))
                        summary += f' (occupied IDs: {occupied or "none"})'
                else:
                    summary = 'Waiting for configured GPUs.'
                    all_confirmed = False
            except (OSError, ValueError) as error:
                summary = str(error)
                all_confirmed = False
            now = time.monotonic()
            if summary != previous or (not all_confirmed and now >= next_log):
                print(summary, file=sys.stderr, flush=True)
                previous = summary
                next_log = now + 60
            time.sleep(max(0, args.interval - (time.monotonic() - started)))
