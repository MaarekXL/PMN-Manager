"""Send mixed fixed and automatic Windows telemetry through one UDP endpoint."""

from dataclasses import dataclass
import hashlib
import json
import socket
import time

from pmn_lease import AUTO_ID, LeaseCancelled, LeaseClient, WIRE_LIMIT


def adapter_client(installation, hardware_key):
    return hashlib.sha256(f'pmn-windows:{installation}:{hardware_key}'.encode('utf-8')).hexdigest()[:32]


@dataclass(frozen=True)
class Delivery:
    fixed_sent: bool
    automatic: dict
    occupied: int | None
    sent: bool
    error: str = ''


class WindowsBatch:
    def __init__(self, sender, key, stop):
        self.sender = sender
        self.stop = stop
        self.lease = LeaseClient(sender, key, stopped=stop.is_set) if key else None

    def send(self, samples):
        fixed_sent = False
        automatic = {}
        pending = []
        error = ''
        occupied = None
        for identity, sample in samples:
            if self.stop.is_set():
                raise LeaseCancelled
            if sample['id'] == AUTO_ID:
                automatic[identity] = ('unconfirmed' if self.lease else 'pairing', -1)
                pending.append((identity, sample))
            else:
                try:
                    payload = json.dumps(sample, ensure_ascii=True, separators=(',', ':'), allow_nan=False).encode('ascii')
                    if len(payload) >= WIRE_LIMIT:
                        raise ValueError('A fixed telemetry datagram exceeds the display packet limit.')
                    self.sender.send(payload)
                    fixed_sent = True
                except (OSError, ValueError):
                    error = 'A fixed telemetry datagram could not be sent.'
        sent = fixed_sent
        if pending and self.lease:
            try:
                results, occupied = self.lease.send(pending)
                automatic.update(results)
                sent = True
            except TimeoutError:
                error = 'No signed reply from the display. Check its address and pairing key.'
            except (OSError, ValueError):
                error = 'The automatic telemetry batch could not be sent.'
        return Delivery(fixed_sent, automatic, occupied, sent, error)


def send_windows_batches(args, collect, slots, identity, key, stop, report):
    route = [adapter_client(identity, adapter.hardware_key if adapter else 'system') if pc_id == AUTO_ID
             else None for pc_id, _, adapter in slots]
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        batch = WindowsBatch(sender, key, stop)
        next_send = time.monotonic() + args.interval
        next_lookup = 0
        while not stop.wait(max(0, next_send - time.monotonic())):
            try:
                now = time.monotonic()
                if now >= next_lookup:
                    sender.connect((socket.gethostbyname(args.display), args.port))
                    next_lookup = now + 30
                result = batch.send(zip(route, collect(), strict=True))
            except LeaseCancelled:
                return
            except OSError:
                next_lookup = 0
                result = Delivery(False, {client: ('unconfirmed' if key else 'pairing', -1) for client in route if client},
                                  None, False, 'The display endpoint is unreachable.')
            if stop.is_set():
                return
            report(result)
            now = time.monotonic()
            next_send = max(next_send + args.interval, now)
