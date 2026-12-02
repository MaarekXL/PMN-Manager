"""Windows tray lifecycle and local WebUI settings bridge."""

from dataclasses import asdict, replace
import json
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import socket
import subprocess
import sys
import threading
import time
import webbrowser

from microsoft_webui import Renderer
from PIL import Image, ImageDraw, ImageOps
import pystray

from pmn_lease import AUTO_ID, AUTOMATIC_SLOTS
from windows_gpu import VENDORS
from windows_install import InstalledRun, install_dir, is_administrator, set_starts_at_signin, starts_at_signin
from windows_pairing import protect_key, unprotect_key
from windows_profile import (Profile, adapter_map, collector_plan, gpu_migrations, gpu_profile_issues, hidden_gpu_slot,
                             location_aliases, read_lease_history, read_profile, reconcile, write_lease_history, write_profile)
from windows_sender import adapter_client, send_windows_batches
from windows_stats import WindowsCollector, inspect_gpu_inventory


BG = '#060a18'
MUTED = '#9aa3b8'
CYAN = '#22e5ea'
RED = '#ff5f73'
PAGES = ('overview', 'settings', 'diagnostics')
LEASE_LABELS = {
    'ok': 'Confirmed', 'unconfirmed': 'Unconfirmed', 'stale': 'Unconfirmed',
    'busy': 'Slot occupied', 'full': 'Automatic pool full', 'pairing': 'Pairing required',
}


def tray_image(color):
    root = Path(getattr(sys, '_MEIPASS', Path(__file__).parent))
    with Image.open(root / 'installer' / 'p-mark.webp') as artwork:
        mark = ImageOps.contain(artwork.convert('RGBA'), (46, 46))
    image = Image.new('RGBA', (64, 64))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((1, 1, 62, 62), radius=13, fill=BG)
    image.alpha_composite(mark, ((64 - mark.width) // 2, (57 - mark.height) // 2))
    draw.ellipse((45, 45, 63, 63), fill=BG)
    draw.ellipse((48, 48, 61, 61), fill=color)
    return image


class WebWindow:
    def __init__(self, directory, events):
        self.directory = directory
        self.assets = directory / 'webui'
        self.events = events
        self.process = None
        self.renderer = None

    def show(self, state, page, *, hidden=False):
        if self.process is not None and self.process.poll() is None:
            if self.send({'host': 'show', 'page': page}):
                return
            raise OSError('The settings window is closing. Open it again in a moment.')
        if self.renderer is None:
            self.renderer = Renderer.from_file(str(self.assets / 'protocol.bin'))
        html = self.renderer.render_text({**state, 'page': page})
        temporary = self.assets / '.settings.tmp'
        temporary.write_text(html, encoding='utf-8')
        temporary.replace(self.assets / '.settings.html')
        command = [str(self.directory / 'ui-host' / 'PMN-WebView.exe'), str(self.assets)]
        if hidden:
            command.append('--hidden')
        self.process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding='utf-8', errors='replace', bufsize=1,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        threading.Thread(target=self.read, args=(self.process,), daemon=True).start()

    def read(self, process):
        with process.stdout:
            for line in process.stdout:
                try:
                    value = json.loads(line)
                except ValueError:
                    continue
                if isinstance(value, dict):
                    self.events.put(('web', (process, value)))

    def send(self, value):
        if self.process is None or self.process.poll() is not None:
            return False
        try:
            self.process.stdin.write(json.dumps(value, ensure_ascii=True) + '\n')
            self.process.stdin.flush()
        except (OSError, ValueError):
            return False
        return True

    def close(self):
        process, self.process = self.process, None
        if process is not None:
            try:
                process.stdin.close()
            except OSError:
                pass
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=2)


class Desktop:
    def __init__(self, lifetime, send_samples, launch_notice=''):
        self.lifetime, self.send_samples = lifetime, send_samples
        self.launch_notice = launch_notice
        self.administrator = is_administrator()
        self.directory = install_dir()
        self.events = SimpleQueue()
        self.window = WebWindow(self.directory, self.events)
        self.inventory, self.inventory_issues = inspect_gpu_inventory()
        self.migrations = []
        self.sensor_health = ()
        self.worker = None
        self.stop_worker = threading.Event()
        self.generation = 0
        self.pending = False
        self.closing = False
        self.last_scan = time.monotonic()
        self.last_sent = None
        self.last_error = ''
        self.retry_at = None
        self.load_error = ''
        self.warning = ''
        self.lease_results = {}
        self.lease_checked = 0
        self.occupied = None
        settings_exist = (self.directory / 'settings.json').is_file()
        try:
            self.saved, provision = read_profile(self.directory, self.inventory, migrated=self.migrations)
            identified = self.saved.with_identity()
            if provision or identified != self.saved or self.migrations or (not settings_exist and (self.directory / 'agent.ini').is_file()):
                self.saved = identified
                self.store(self.saved)
                if provision:
                    provision.unlink()
        except (ValueError, OSError) as error:
            self.load_error = str(error)
            self.saved = reconcile(Profile(), self.inventory, enable_new=True)
            print(self.load_error, file=sys.stderr)
        for issue in (*self.inventory_issues, *self.migrations):
            print(issue, file=sys.stderr)

        self.lease_history = read_lease_history(self.directory, self.saved.endpoint)
        self.status = 'Starting'
        self.tone = 'neutral'
        self.tray = pystray.Icon('PMNManagerAgent', tray_image(MUTED), 'PMN Manager', menu=pystray.Menu(
            pystray.MenuItem('Open PMN Manager', self.enqueue('show'), default=True),
            pystray.MenuItem('Settings', self.enqueue('settings')),
            pystray.MenuItem('Start telemetry', self.enqueue('start')),
            pystray.MenuItem('Pause telemetry', self.enqueue('pause')),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem('Diagnostics', self.enqueue('diagnostics')),
            pystray.MenuItem('Open logs', self.enqueue('logs')),
            pystray.MenuItem('Exit', self.enqueue('quit')),
        ))
        self.tray_thread = threading.Thread(target=self.tray.run, daemon=True)
        self.tray_thread.start()
        self.request_run()

    def enqueue(self, action):
        return lambda *_: self.events.put((action, None))

    def store(self, profile):
        write_profile(self.directory, profile)

    def save(self, data):
        if not isinstance(data, dict):
            raise ValueError('Settings are missing.')
        text = {}
        for field in ('display', 'name', 'storage', 'interface'):
            value = data.get(field)
            if not isinstance(value, str) or len(value) > 1024:
                raise ValueError('Enter valid display and collection settings.')
            text[field] = value.strip()
        try:
            text['port'] = int(data['port'])
            text['interval'] = float(data['interval'])
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError('Enter a valid UDP port and update interval.') from error
        if type(data.get('sensors')) is not bool or type(data.get('autostart')) is not bool:
            raise ValueError('Choose valid hardware and startup settings.')
        slots = {row.key: row for row in self.saved.slots}
        edited = data.get('slots')
        if not isinstance(edited, list) or len(edited) > len(slots):
            raise ValueError('Review the detected adapters and try again.')
        seen = set()
        for item in edited:
            if not isinstance(item, dict) or type(item.get('enabled')) is not bool:
                raise ValueError('Review the GPU assignments and try again.')
            key = item.get('key')
            if not isinstance(key, str) or key not in slots or key in seen:
                raise ValueError('The hardware list changed. Discard these edits and rescan.')
            seen.add(key)
            slots[key] = replace(slots[key], pc_id=item.get('pc_id'), enabled=item['enabled'],
                                 mode=item.get('mode', slots[key].mode))
        proposed = replace(self.saved, **text, sensors=data['sensors'], slots=tuple(slots.values())).with_identity()
        if proposed.storage != 'all' and not Path(proposed.storage).exists():
            raise ValueError('The selected storage path is not available.')
        key = data.get('pairingKey', '')
        forget = data.get('forgetPairing', False)
        if not isinstance(key, str) or type(forget) is not bool or (key and forget):
            raise ValueError('Choose either a replacement key or removal of the saved key.')
        if key and not proposed.display:
            raise ValueError('Set the display address before storing its pairing key.')
        changed_endpoint = proposed.endpoint != self.saved.endpoint
        if forget or changed_endpoint:
            proposed = replace(proposed, pairing_blob='')
        if key:
            proposed = replace(proposed, pairing_blob=protect_key(key.strip()))
        self.store(proposed)
        self.saved = proposed
        if changed_endpoint:
            self.lease_history = read_lease_history(self.directory, proposed.endpoint)
        self.load_error = ''
        self.warning = ('The display changed. Enter its pairing key for automatic IDs.'
                        if changed_endpoint and not key and any(row.mode == 'automatic' for row in proposed.slots) else '')
        try:
            if data['autostart'] != starts_at_signin():
                set_starts_at_signin(data['autostart'])
        except OSError as error:
            self.warning = f'Settings applied. Windows startup could not be updated. {error}'
        self.request_run()

    def pause(self, paused):
        if self.load_error:
            raise ValueError(self.load_error)
        if type(paused) is not bool:
            raise ValueError('Choose Start or Pause.')
        proposed = replace(self.saved, paused=paused)
        if proposed == self.saved:
            return
        self.store(proposed)
        self.saved = proposed
        self.request_run()

    def scan(self):
        previous = self.inventory
        self.inventory, issues = inspect_gpu_inventory(previous)
        if issues != self.inventory_issues:
            for issue in issues:
                print(issue, file=sys.stderr)
        self.inventory_issues = issues
        self.last_scan = time.monotonic()
        if self.inventory != previous:
            old_plan = collector_plan(self.saved, previous)[1]
            current = reconcile(self.saved, self.inventory)
            migrations = gpu_migrations(self.saved, current)
            if migrations and not self.load_error:
                try:
                    self.store(current)
                except OSError:
                    self.warning = 'Could not save the updated GPU assignments.'
                for issue in migrations:
                    print(issue, file=sys.stderr)
                    if issue not in self.migrations:
                        self.migrations.append(issue)
            self.saved = current
            if old_plan != collector_plan(self.saved, self.inventory)[1]:
                self.request_run()

    def request_run(self):
        self.generation += 1
        self.last_sent = None
        self.last_error = ''
        self.retry_at = None
        self.lease_results = {}
        self.lease_checked = 0
        self.occupied = None
        self.sensor_health = ()
        self.stop_worker.set()
        self.pending = True

    def start_worker(self):
        self.pending = False
        if self.load_error:
            self.set_status('Settings need attention', 'error')
            return
        args, slots = collector_plan(self.saved, self.inventory)
        if self.saved.paused:
            self.set_status('Paused', 'neutral')
        elif not args.display:
            self.set_status('Setup required', 'neutral')
        elif not slots:
            self.set_status('No enabled GPU available', 'error')
        else:
            self.set_status('Starting', 'neutral')
            self.stop_worker = threading.Event()
            identity = self.saved.installation_id
            key = None
            managed = any(row[0] == AUTO_ID for row in slots)
            if managed and self.saved.pairing_blob:
                try:
                    key = unprotect_key(self.saved.pairing_blob)
                except ValueError as error:
                    self.warning = str(error)
            self.worker = threading.Thread(target=self.run_worker,
                                           args=(args, slots, self.inventory, self.stop_worker, self.generation,
                                                 managed, identity, key),
                                           daemon=True)
            self.worker.start()

    def run_worker(self, args, slots, inventory, stop, generation, managed, identity, key):
        def report(error):
            self.events.put(('report', (generation, error, False)))

        try:
            with WindowsCollector(args, inventory=inventory, slots=slots,
                                  health=lambda value: self.events.put(('hardware', (generation, value)))) as collector:
                print(f'Telemetry started, {args.display}:{args.port}', file=sys.stderr)
                if managed:
                    send_windows_batches(args, collector.sample, slots, identity, key, stop,
                                         lambda result: self.events.put(('leases', (generation, result))))
                else:
                    self.send_samples(args, collector.sample, stop.wait, report)
        except Exception as error:
            print(f'Telemetry failed: {error}', file=sys.stderr)
            self.events.put(('report', (generation, error, True)))

    def update_status(self, event):
        generation, error, worker_stopped = event
        if generation != self.generation:
            return
        self.last_error = str(error) if error else ''
        if error:
            self.set_status('Telemetry error', 'error')
            if worker_stopped:
                self.lease_results = {}
                self.occupied = None
                self.retry_at = time.monotonic() + 10
        else:
            self.last_sent = time.strftime('%H:%M:%S')
            self.set_status('Sending', 'active')

    def update_leases(self, generation, result):
        if generation != self.generation:
            return
        self.lease_results = result.automatic
        self.lease_checked = time.monotonic()
        self.occupied = result.occupied
        self.last_error = result.error
        if result.sent:
            self.last_sent = time.strftime('%H:%M:%S')
        confirmed = {client: ident for client, (status, ident) in result.automatic.items() if status == 'ok'}
        if any(self.lease_history.get(client) != ident for client, ident in confirmed.items()):
            self.lease_history.update(confirmed)
            try:
                write_lease_history(self.directory, self.saved.endpoint, self.lease_history)
            except OSError:
                print('Could not save the last confirmed PC IDs.', file=sys.stderr)
        failures = {status for status, _ in result.automatic.values()} - {'ok'}
        if result.fixed_sent:
            self.set_status('Sending', 'active')
        elif not failures:
            self.set_status('Confirmed', 'active')
        elif confirmed:
            self.set_status('Partially confirmed', 'neutral')
        else:
            code = next((item for item in ('pairing', 'full', 'busy') if item in failures), 'unconfirmed')
            self.set_status(LEASE_LABELS[code], 'error')

    def current_results(self):
        return self.lease_results if time.monotonic() - self.lease_checked < min(self.saved.interval + 1, 10) else {}

    def set_status(self, text, tone):
        if (self.status, self.tone) == (text, tone):
            return
        self.status, self.tone = text, tone
        self.tray.title = f'PMN Manager — {text}'
        self.tray.icon = tray_image({'neutral': MUTED, 'active': CYAN, 'error': RED}[tone])

    def cards(self):
        known = adapter_map(self.inventory)
        addresses = location_aliases(self.inventory)
        results = self.current_results()
        cards = []
        for row in self.saved.slots:
            if hidden_gpu_slot(row.key, known, addresses):
                continue
            adapter = known.get(row.key)
            vendor = VENDORS.get(adapter.vendor, 'Graphics') if adapter else 'System' if row.key == 'system' else ''
            location = f'PCI {row.key.split("@", 1)[1]}' if '@' in row.key else ''
            if row.key == 'system':
                availability = 'System only'
            else:
                availability = 'Detected' if adapter else 'Unavailable'
            active = bool(adapter or row.key == 'system')
            lease_status, lease_id, history = '', None, None
            if row.mode == 'automatic':
                client = adapter_client(self.saved.installation_id, row.key)
                default = 'unconfirmed' if self.saved.pairing_blob else 'pairing'
                code, ident = results.get(client, (default, -1))
                lease_status = ('Disabled' if not row.enabled else 'Unavailable' if not active else
                                'Paused' if self.saved.paused else 'Setup required' if not self.saved.display else LEASE_LABELS[code])
                if lease_status == 'Confirmed':
                    lease_id = ident
                history = self.lease_history.get(client)
            cards.append({
                'key': row.key, 'name': row.name, 'vendor': vendor.lower(), 'vendorLabel': vendor,
                'location': location, 'availability': availability, 'present': active,
                'idLabel': ('Automatic' if row.mode == 'automatic' else
                            '—' if row.pc_id is None else str(row.pc_id)),
                'sendLabel': 'Enabled' if row.enabled else 'Disabled',
                'leaseStatus': lease_status, 'assignedId': lease_id, 'lastAssignedId': history,
            })
        for adapter in self.inventory:
            if adapter.hardware_key not in known:
                cards.append({
                    'key': f'ambiguous:{adapter.luid}', 'name': adapter.name, 'vendor': '', 'vendorLabel': '',
                    'location': '', 'availability': 'Identity unclear', 'present': False,
                    'idLabel': '—', 'sendLabel': 'Disabled',
                })
        return cards

    def state(self):
        _, slots = collector_plan(self.saved, self.inventory)
        destination = f'{self.saved.display}:{self.saved.port}' if self.saved.display else 'Not configured'
        results = self.current_results()
        assigned = ({row[0] for row in slots if row[0] != AUTO_ID} |
                    {ident for status, ident in results.values() if status == 'ok'})
        ids = ', '.join(map(str, sorted(assigned))) if self.saved.display and not self.saved.paused else ''
        last_sent = self.last_sent or '—'
        text = (f'Status: {self.status}\nDestination: {destination}\nPC IDs in use on this PC: {ids or "None"}\n'
                f'Last UDP send: {last_sent}\n'
                f'Windows privileges: {"Administrator" if self.administrator else "Standard"}\n\n'
                'Fixed telemetry has no acknowledgement. Automatic IDs require a signed display reply.\n'
                'Manage the LCD selection on the display’s PCs page.')
        occupied = self.occupied if results else None
        if occupied is not None:
            listed = ', '.join(str(ident) for ident in range(16) if occupied & (1 << ident))
            free = sum(not bool(occupied & (1 << ident)) for ident in AUTOMATIC_SLOTS)
            text += f'\nOccupied PC IDs: {listed or "None"}\nAutomatic pool: {free}/7 free'
        if self.load_error or self.last_error:
            text += f'\n\n{self.load_error or self.last_error}'
        if self.launch_notice:
            text += f'\n\n{self.launch_notice}'
        hardware_checks = (*self.inventory_issues, *gpu_profile_issues(self.saved, self.inventory),
                           *self.migrations, *self.sensor_health)
        if hardware_checks:
            text += '\n\nHardware checks\n' + '\n'.join(hardware_checks)
        text += ''.join(f'\n\nGPU {adapter.name}\nHardware address: {adapter.hardware_key}' for adapter in self.inventory)
        try:
            autostart = starts_at_signin()
        except OSError:
            autostart = False
        config = asdict(self.saved)
        del config['pairing_blob'], config['installation_id']
        known = adapter_map(self.inventory)
        addresses = location_aliases(self.inventory)
        config['slots'] = [row for row in config['slots'] if not hidden_gpu_slot(row['key'], known, addresses)]
        return {
            'machine': self.saved.name or socket.gethostname(), 'status': self.status, 'tone': self.tone,
            'destination': destination, 'lastSend': last_sent, 'activeIds': ids or '—',
            'detected': len(self.inventory), 'paused': self.saved.paused, 'cards': self.cards(),
            'diagnostics': text, 'config': {**config, 'autostart': autostart},
            'paired': bool(self.saved.pairing_blob), 'occupied': occupied,
            'warning': self.load_error or self.warning,
        }

    def show(self, page='overview'):
        try:
            self.window.show(self.state(), page if page in PAGES else 'overview')
        except (OSError, ValueError) as error:
            print(f'Could not open settings: {error}', file=sys.stderr)
            self.tray.notify('The settings window could not open. See the agent log.', 'PMN Manager')

    def open_display(self):
        if not self.saved.display:
            raise ValueError('Set the display address first.')
        webbrowser.open(f'http://{self.saved.display}/pcs')

    def logs(self):
        log = self.directory / 'agent.log'
        os.startfile(log if log.is_file() else self.directory)

    def handle_web(self, process, message):
        if self.window.process != process:
            return
        if message.get('host') == 'ready':
            print('WebUI settings window ready.', file=sys.stderr)
            return
        if message.get('host') == 'error':
            print(f'WebView2: {message.get("detail", "")}', file=sys.stderr)
            return
        request = message.get('id')
        if type(request) is not int:
            return
        data = message.get('data')
        try:
            match message.get('action'):
                case 'state':
                    pass
                case 'save':
                    self.save(data)
                case 'run':
                    self.pause(data.get('paused') if isinstance(data, dict) else None)
                case 'rescan':
                    self.scan()
                case 'display':
                    self.open_display()
                case 'logs':
                    self.logs()
                case _:
                    raise ValueError('Unknown settings action.')
            self.window.send({'id': request, 'result': self.state()})
        except (ValueError, OSError) as error:
            self.window.send({'id': request, 'error': str(error)})

    def handle_event(self, action, value):
        if action == 'report':
            self.update_status(value)
        elif action == 'leases':
            self.update_leases(*value)
        elif action == 'hardware':
            generation, health = value
            if generation == self.generation:
                self.sensor_health = health
        elif action == 'web':
            self.handle_web(*value)
        elif action in PAGES:
            self.show(action)
        elif action == 'show':
            self.show()
        elif action in ('start', 'pause'):
            try:
                self.pause(action == 'pause')
            except (ValueError, OSError) as error:
                print(error, file=sys.stderr)
                self.show('settings')
        elif action == 'logs':
            self.logs()
        elif action == 'quit':
            self.quit()

    def run(self):
        try:
            while not self.closing:
                if self.lifetime.wait(0):
                    self.quit()
                    break
                if self.lifetime.settings_requested():
                    self.show('settings' if not self.saved.display else 'overview')
                if time.monotonic() - self.last_scan >= 15:
                    self.scan()
                if self.retry_at and time.monotonic() >= self.retry_at:
                    self.request_run()
                if self.status in ('Confirmed', 'Partially confirmed') and not self.current_results():
                    self.set_status('Unconfirmed', 'error')
                if self.pending and not (self.worker and self.worker.is_alive()):
                    self.start_worker()
                try:
                    action, value = self.events.get(timeout=0.12)
                except Empty:
                    continue
                self.handle_event(action, value)
        finally:
            self.stop_worker.set()
            self.window.close()
            if self.worker:
                self.worker.join(timeout=8)
            self.tray.stop()

    def quit(self):
        self.closing = True
        self.stop_worker.set()


def run_desktop(show_settings, send_samples, launch_notice=''):
    with InstalledRun() as instance:
        if instance.already_running:
            if show_settings:
                instance.request_settings()
            return
        instance.listen_for_settings()
        desktop = Desktop(instance, send_samples, launch_notice)
        if show_settings:
            desktop.show('settings' if not desktop.saved.display else 'overview')
        desktop.run()
