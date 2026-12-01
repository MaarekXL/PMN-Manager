"""PARMETON settings window and Windows notification-area application."""

from dataclasses import replace
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import sys
import threading
import time
import tkinter as tk
from tkinter import simpledialog, ttk
import webbrowser

from PIL import Image, ImageDraw, ImageOps, ImageTk
import pystray

from windows_install import InstalledRun, install_dir, set_starts_at_signin, starts_at_signin
from windows_profile import Profile, adapter_map, assign_id, collector_plan, read_profile, reconcile, write_profile
from windows_stats import WindowsCollector, inventory_or_empty


BG = '#060A18'
SURFACE = '#0D1530'
FIELD = '#121C3D'
TEXT = '#EDEFF3'
MUTED = '#9AA3B8'
CYAN = '#22E5EA'
RED = '#FF5F73'


def brand_mark(size):
    root = Path(getattr(sys, '_MEIPASS', Path(__file__).parent))
    with Image.open(root / 'installer' / 'p-mark.webp') as image:
        return ImageOps.contain(image.convert('RGBA'), (size, size))


def tray_image(mark, color):
    image = Image.new('RGBA', (64, 64))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((1, 1, 62, 62), radius=13, fill=BG)
    image.alpha_composite(mark, ((64 - mark.width) // 2, (57 - mark.height) // 2))
    draw.ellipse((45, 45, 63, 63), fill=BG)
    draw.ellipse((48, 48, 61, 61), fill=color)
    return image


class ConfirmSwap(simpledialog.Dialog):
    def __init__(self, parent, change):
        self.change = change
        super().__init__(parent, 'Swap PC IDs')

    def body(self, frame):
        ttk.Label(frame, text=self.change, padding=12).pack()

    def apply(self):
        self.result = True


class Desktop:
    def __init__(self, root, lifetime, send_samples):
        self.root, self.lifetime, self.send_samples = root, lifetime, send_samples
        self.directory = install_dir()
        self.events = SimpleQueue()
        self.inventory = inventory_or_empty(include_location=True)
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
        self.persisted = (self.directory / 'settings.json').is_file()
        try:
            self.saved, provision = read_profile(self.directory, self.inventory)
            if provision or (not self.persisted and (self.directory / 'agent.ini').is_file()):
                self.store(self.saved)
                if provision:
                    provision.unlink()
        except (ValueError, OSError) as error:
            self.load_error = str(error)
            self.saved = reconcile(Profile(), self.inventory, enable_new=True)
            print(self.load_error, file=sys.stderr)
        self.draft = self.saved
        self.status = ''
        self.mark = brand_mark(46)
        self.tray = pystray.Icon('PMNManagerAgent', tray_image(self.mark, MUTED), 'PMN Manager',
                                 menu=pystray.Menu(
                                     pystray.MenuItem('Settings', self.enqueue('show'), default=True),
                                     pystray.MenuItem('Start telemetry', self.enqueue('start')),
                                     pystray.MenuItem('Pause telemetry', self.enqueue('pause')),
                                     pystray.Menu.SEPARATOR,
                                     pystray.MenuItem('Diagnostics', self.enqueue('diagnostics')),
                                     pystray.MenuItem('Open logs', self.enqueue('logs')),
                                     pystray.MenuItem('Exit', self.enqueue('quit')),
                                 ))
        self.configure_window()
        self.load_fields()
        self.tray_thread = threading.Thread(target=self.tray.run, daemon=True)
        self.tray_thread.start()
        self.request_run()
        root.after(100, self.tick)

    def enqueue(self, action):
        return lambda *_: self.events.put((action, None))

    def configure_window(self):
        root = self.root
        root.title('PMN Manager')
        root.configure(bg=BG)
        root.geometry('793x645')
        root.minsize(630, 545)
        root.protocol('WM_DELETE_WINDOW', root.withdraw)
        root.bind('<Control-s>', lambda _: self.save())
        self.header_image = ImageTk.PhotoImage(brand_mark(58))
        root.iconphoto(True, self.header_image)
        style = ttk.Style(root)
        style.theme_use('clam')
        style.configure('.', background=BG, foreground=TEXT, fieldbackground=FIELD,
                        font=('Segoe UI', 10), bordercolor='#293553', insertcolor=TEXT,
                        lightcolor=FIELD, darkcolor=FIELD, troughcolor=SURFACE)
        style.configure('TFrame', background=BG)
        style.configure('Card.TFrame', background=SURFACE)
        style.configure('TLabel', background=BG, foreground=TEXT)
        style.configure('Card.TLabel', background=SURFACE)
        style.configure('Subtle.TLabel', background=SURFACE, foreground=MUTED)
        style.configure('Title.TLabel', font=('Segoe UI Semibold', 25), foreground=TEXT)
        style.configure('Brand.TLabel', font=('Segoe UI Semibold', 9), foreground=CYAN)
        style.configure('Status.TLabel', background=SURFACE, padding=(12, 7), font=('Segoe UI Semibold', 10))
        style.configure('Section.TLabel', background=SURFACE, font=('Segoe UI Semibold', 13))
        style.configure('TEntry', fieldbackground=FIELD, foreground=TEXT, padding=5, bordercolor=FIELD)
        style.map('TEntry', bordercolor=[('focus', CYAN)])
        style.configure('TButton', background=FIELD, padding=(10, 5), bordercolor=FIELD)
        style.map('TButton', background=[('active', '#253658'), ('pressed', SURFACE)])
        style.configure('Primary.TButton', background=CYAN, foreground=BG, font=('Segoe UI Semibold', 10))
        style.map('Primary.TButton', background=[('active', '#70F3F4'), ('pressed', '#0FB6BB')],
                  foreground=[('active', BG), ('pressed', BG)])
        style.configure('TCheckbutton', background=SURFACE, foreground=TEXT, indicatorbackground=FIELD)
        style.map('TCheckbutton', background=[('active', SURFACE)], indicatorcolor=[('selected', CYAN)])
        style.configure('TNotebook', borderwidth=0, tabmargins=(0, 0, 0, 9))
        style.configure('TNotebook.Tab', padding=(17, 7), background=BG, foreground=MUTED, borderwidth=0)
        style.map('TNotebook.Tab', background=[('selected', SURFACE)], foreground=[('selected', CYAN)])
        style.configure('Treeview', background=FIELD, fieldbackground=FIELD, foreground=TEXT, rowheight=27, borderwidth=0)
        style.configure('Treeview.Heading', background=SURFACE, foreground=MUTED, font=('Segoe UI Semibold', 9))
        style.map('Treeview', background=[('selected', '#234058')], foreground=[('selected', TEXT)])
        style.configure('Vertical.TScrollbar', background=FIELD, arrowcolor=MUTED)
        header = ttk.Frame(root, padding=(20, 15, 20, 12))
        header.pack(fill='x')
        ttk.Label(header, image=self.header_image).pack(side='left', padx=(0, 12))
        heading = ttk.Frame(header)
        heading.pack(side='left')
        ttk.Label(heading, text='PARMETON NETWORK', style='Brand.TLabel').pack(anchor='w')
        ttk.Label(heading, text='PMN Manager', style='Title.TLabel').pack(anchor='w')
        self.badge = ttk.Label(header, style='Status.TLabel')
        self.badge.pack(side='right')
        tk.Frame(root, bg='#E5112E', height=2).pack(fill='x', padx=20)

        footer = ttk.Frame(root, padding=(20, 8, 20, 11))
        footer.pack(side='bottom', fill='x')
        self.notice = ttk.Label(footer, foreground=MUTED, wraplength=420)
        self.notice.pack(side='left', fill='x', expand=True)
        ttk.Button(footer, text='Close to tray', command=root.withdraw).pack(side='right')
        ttk.Button(footer, text='Apply settings', style='Primary.TButton', command=self.save).pack(side='right', padx=8)
        self.tabs = ttk.Notebook(root)
        self.tabs.pack(expand=True, fill='both', padx=20, pady=10)
        self.tabs.enable_traversal()
        settings = ttk.Frame(self.tabs)
        advanced = ttk.Frame(self.tabs)
        self.diagnostics_tab = ttk.Frame(self.tabs)
        self.tabs.add(settings, text='Settings')
        self.tabs.add(advanced, text='Advanced')
        self.tabs.add(self.diagnostics_tab, text='Diagnostics')
        self.build_settings(settings)
        self.build_advanced(advanced)
        self.build_diagnostics()

    def field(self, parent, label, name, column, row=0):
        variable = tk.StringVar()
        self.fields[name] = variable
        ttk.Label(parent, text=label, style='Subtle.TLabel').grid(row=row, column=column, sticky='w', padx=(0, 10))
        ttk.Entry(parent, textvariable=variable).grid(row=row + 1, column=column, sticky='ew', padx=(0, 10), pady=(2, 8))

    def build_settings(self, parent):
        self.fields = {}
        target = ttk.Frame(parent, style='Card.TFrame', padding=12)
        target.pack(fill='x', pady=(0, 10))
        ttk.Label(target, text='Display connection', style='Section.TLabel').grid(
            row=0, column=0, columnspan=3, sticky='w', pady=(0, 5))
        self.field(target, 'Display IPv4 address or host name', 'display', 0, row=1)
        self.field(target, 'UDP port', 'port', 1, row=1)
        self.field(target, 'PC name (optional)', 'name', 2, row=1)
        target.columnconfigure(0, weight=3)
        target.columnconfigure(1, weight=1)
        target.columnconfigure(2, weight=2)
        self.autostart = tk.BooleanVar()
        ttk.Checkbutton(target, text='Start PMN Manager when I sign in to Windows', variable=self.autostart).grid(
            row=3, column=0, columnspan=3, sticky='w')

        cards = ttk.Frame(parent, style='Card.TFrame', padding=12)
        cards.pack(fill='both', expand=True)
        ttk.Label(cards, text='Graphics cards', style='Section.TLabel').pack(anchor='w')
        self.gpu_hint = ttk.Label(cards, style='Subtle.TLabel',
                                  text='Use a different PC ID for each GPU and PC connected to the display.',
                                  wraplength=580)
        self.gpu_hint.pack(anchor='w', pady=(2, 7))
        table = ttk.Frame(cards, style='Card.TFrame')
        table.pack(fill='both', expand=True)
        self.gpus = ttk.Treeview(table, columns=('id', 'send', 'status'), selectmode='browse', height=4)
        self.gpus.heading('#0', text='GPU', anchor='w')
        self.gpus.heading('id', text='PC ID')
        self.gpus.heading('send', text='Send')
        self.gpus.heading('status', text='Availability', anchor='w')
        self.gpus.column('#0', width=300, minwidth=175)
        self.gpus.column('id', width=55, stretch=False, anchor='center')
        self.gpus.column('send', width=55, stretch=False, anchor='center')
        self.gpus.column('status', width=105, stretch=False)
        self.gpus.pack(side='left', fill='both', expand=True)
        scroll = ttk.Scrollbar(table, orient='vertical', command=self.gpus.yview)
        self.gpus.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.gpus.bind('<Double-1>', lambda _: self.edit_id())
        controls = ttk.Frame(cards, style='Card.TFrame', padding=(0, 7, 0, 0))
        controls.pack(fill='x')
        ttk.Button(controls, text='Detect GPUs', command=lambda: self.scan(True)).pack(side='left')
        ttk.Button(controls, text='Enable / disable', command=self.toggle_gpu).pack(side='left', padx=5)
        ttk.Button(controls, text='Change ID', command=self.edit_id).pack(side='left')
        ttk.Button(controls, text='Use next free ID', command=self.next_id).pack(side='left', padx=5)

    def build_advanced(self, parent):
        card = ttk.Frame(parent, style='Card.TFrame', padding=14)
        card.pack(fill='x')
        ttk.Label(card, text='Telemetry collection', style='Section.TLabel').grid(
            row=0, column=0, columnspan=2, sticky='w', pady=(0, 10))
        self.field(card, 'Update interval (seconds)', 'interval', 0, row=1)
        self.field(card, 'Storage (all or a drive path)', 'storage', 1, row=1)
        self.field(card, 'Network interface (blank for automatic)', 'interface', 0, row=3)
        card.columnconfigure((0, 1), weight=1)
        self.sensors = tk.BooleanVar()
        ttk.Checkbutton(card, text='Read additional hardware sensors', variable=self.sensors).grid(
            row=5, column=0, columnspan=2, sticky='w', pady=(5, 0))

    def build_diagnostics(self):
        card = ttk.Frame(self.diagnostics_tab, style='Card.TFrame', padding=14)
        card.pack(fill='both', expand=True)
        ttk.Label(card, text='Telemetry diagnostics', style='Section.TLabel').pack(anchor='w')
        self.diagnostic = tk.Text(card, height=9, bg=FIELD, fg=TEXT, font=('Consolas', 10), relief='flat',
                                  wrap='word', padx=10, pady=8)
        self.diagnostic.pack(fill='both', expand=True, pady=8)
        self.diagnostic.configure(state='disabled')
        controls = ttk.Frame(card, style='Card.TFrame')
        controls.pack(fill='x')
        ttk.Button(controls, text='Copy diagnostics', command=self.copy_diagnostics).pack(side='left')
        ttk.Button(controls, text='Open logs', command=self.logs).pack(side='left', padx=5)
        ttk.Button(controls, text='Open display', command=self.open_display).pack(side='left')

    def load_fields(self):
        for key, variable in self.fields.items():
            variable.set(getattr(self.draft, key))
        try:
            self.autostart.set(starts_at_signin())
        except OSError as error:
            self.notify(f'Windows startup status is unavailable. {error}', error=True)
        self.sensors.set(self.draft.sensors)
        if self.load_error:
            self.notify(self.load_error, error=True)
        self.refresh_gpus()

    def refresh_gpus(self):
        selection = self.gpus.selection()
        self.gpus.delete(*self.gpus.get_children())
        known = adapter_map(self.inventory)
        for row in self.draft.slots:
            status = 'Detected' if row.key in known else 'Unavailable'
            if row.key == 'system':
                status = 'System only'
            name = row.name
            if '@' in row.key and sum(item.name == name for item in self.draft.slots) > 1:
                name += f' (PCI {row.key.split("@", 1)[1]})'
            self.gpus.insert('', 'end', iid=row.key, text=name,
                             values=('-' if row.pc_id is None else row.pc_id, 'Yes' if row.enabled else 'No', status))
        for adapter in self.inventory:
            if adapter.hardware_key not in known:
                self.gpus.insert('', 'end', iid=f'ambiguous:{adapter.luid}', text=adapter.name,
                                 values=('-', 'No', 'Identity unclear'))
        if selection and self.gpus.exists(selection[0]):
            self.gpus.selection_set(selection[0])

    def notify(self, text, *, error=False):
        self.notice.configure(text=text, foreground=RED if error else MUTED)

    def selected_gpu(self):
        selected = self.gpus.selection()
        if not selected:
            self.notify('Select a GPU first.')
            return None
        row = next((row for row in self.draft.slots if row.key == selected[0]), None)
        if row is None:
            self.notify('Windows could not identify this GPU uniquely.', error=True)
        return row

    def toggle_gpu(self):
        row = self.selected_gpu()
        if not row:
            return
        if not row.enabled and (row.pc_id is None or
                                (row.key not in adapter_map(self.inventory) and row.key != 'system')):
            self.notify('Enable a detected GPU after assigning a PC ID.', error=True)
            return
        self.draft = replace(self.draft, slots=tuple(
            replace(item, enabled=not item.enabled) if item == row else item for item in self.draft.slots
        ))
        self.refresh_gpus()
        self.notify('Apply settings to update telemetry.')

    def edit_id(self):
        row = self.selected_gpu()
        if not row:
            return
        value = simpledialog.askstring('Change PC ID', 'Enter a PC ID from 0 to 15. Leave blank to release the ID.',
                                       initialvalue='' if row.pc_id is None else str(row.pc_id), parent=self.root)
        if value is None:
            return
        value = value.strip()
        if value and value not in {str(i) for i in range(16)}:
            self.notify('PC ID must be between 0 and 15.', error=True)
            return
        new_id = int(value) if value else None
        if row.pc_id == new_id:
            return
        affected = next((item for item in self.draft.slots if item.pc_id == new_id and item.key != row.key), None)
        if new_id is not None and affected:
            if row.pc_id is None:
                self.notify(f'PC ID {new_id} is assigned to {affected.name}. Move that GPU first.', error=True)
                return
            change = f'{row.name} → {new_id}\n{affected.name} → {row.pc_id}\n\nSwap these PC IDs?'
            if not ConfirmSwap(self.root, change).result:
                return
        self.draft = assign_id(self.draft, row.key, new_id)
        self.refresh_gpus()
        self.notify('Apply settings to update the PC IDs.')

    def next_id(self):
        row = self.selected_gpu()
        if not row:
            return
        used = {slot.pc_id for slot in self.draft.slots}
        free = next((ident for ident in range(16) if ident not in used), None)
        if free is None:
            self.notify('All 16 PC IDs are assigned on this PC.', error=True)
            return
        self.draft = assign_id(self.draft, row.key, free)
        self.refresh_gpus()
        self.notify(f'PC ID {free} is free on this PC. Apply settings to use it.')

    def store(self, profile):
        write_profile(self.directory, profile)
        self.persisted = True

    def save(self):
        text = {key: value.get().strip() for key, value in self.fields.items()}
        try:
            text['port'] = int(text['port'])
            text['interval'] = float(text['interval'])
        except ValueError:
            self.notify('Enter a valid UDP port and update interval.', error=True)
            return
        proposed = replace(self.draft, **text, sensors=self.sensors.get(), paused=self.saved.paused)
        try:
            if proposed.storage != 'all' and not Path(proposed.storage).exists():
                raise ValueError('The selected storage path is not available.')
            proposed.validate()
            self.store(proposed)
        except (ValueError, OSError) as error:
            self.notify(str(error), error=True)
            return
        self.saved = self.draft = proposed
        self.load_error = ''
        self.request_run()
        try:
            set_starts_at_signin(self.autostart.get())
        except OSError as error:
            self.notify(f'Settings applied. Windows startup could not be updated. {error}', error=True)
        else:
            self.notify('Settings applied.')

    def pause(self, paused):
        if self.load_error:
            self.show()
            return
        proposed = replace(self.saved, paused=paused)
        if proposed == self.saved:
            return
        try:
            self.store(proposed)
        except (ValueError, OSError) as error:
            self.notify(str(error), error=True)
            self.show()
            return
        self.saved = proposed
        self.request_run()

    def scan(self, manual=False):
        previous = self.inventory
        self.inventory = inventory_or_empty(include_location=True)
        self.last_scan = time.monotonic()
        if self.inventory != previous or manual:
            old_plan = collector_plan(self.saved, previous)[1]
            self.saved = reconcile(self.saved, self.inventory)
            self.draft = reconcile(self.draft, self.inventory)
            self.refresh_gpus()
            if old_plan != collector_plan(self.saved, self.inventory)[1]:
                self.request_run()
        if manual:
            if len(adapter_map(self.inventory)) != len(self.inventory):
                self.notify('Some GPUs could not be uniquely identified. Review the graphics drivers.', error=True)
            else:
                self.notify(f'{len(self.inventory)} GPU(s) detected.')

    def request_run(self):
        self.generation += 1
        self.last_sent = None
        self.last_error = ''
        self.retry_at = None
        self.stop_worker.set()
        self.pending = True

    def start_worker(self):
        self.pending = False
        if self.load_error:
            self.set_status('Settings need attention', RED)
            return
        args, slots = collector_plan(self.saved, self.inventory)
        if self.saved.paused:
            self.set_status('Paused', MUTED)
        elif not args.display:
            self.set_status('Setup required', MUTED)
        elif not slots:
            self.set_status('No enabled GPU available', RED)
        else:
            self.set_status('Starting', MUTED)
            self.stop_worker = threading.Event()
            self.worker = threading.Thread(target=self.run_worker,
                                           args=(args, slots, self.inventory, self.stop_worker, self.generation),
                                           daemon=True)
            self.worker.start()

    def run_worker(self, args, slots, inventory, stop, generation):
        def report(error):
            self.events.put(('report', (generation, error, False)))
        try:
            with WindowsCollector(args, inventory=inventory, slots=slots) as collector:
                print(f'Telemetry started, {args.display}:{args.port}, PC IDs {[row[0] for row in slots]}', file=sys.stderr)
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
            self.set_status('Telemetry error', RED)
            if worker_stopped:
                self.retry_at = time.monotonic() + 10
        else:
            self.last_sent = time.strftime('%H:%M:%S')
            self.set_status('Sending', CYAN)

    def set_status(self, text, color):
        if self.status == text:
            return
        self.status = text
        self.badge.configure(text=text, foreground=color)
        self.tray.title = f'PMN Manager — {text}'
        self.tray.icon = tray_image(self.mark, color)

    def diagnostic_text(self):
        _, slots = collector_plan(self.saved, self.inventory)
        destination = f'{self.saved.display}:{self.saved.port}' if self.saved.display else 'Not configured'
        ids = ', '.join(str(row[0]) for row in slots) or 'None'
        text = (f'Status: {self.status}\nDestination: {destination}\nPC IDs in use on this PC: {ids}\n'
                f'Last UDP send: {self.last_sent or "None"}\n\n'
                'The display firmware does not acknowledge UDP telemetry.\n'
                'To verify reception and ID availability, open the display’s PCs page.')
        if self.load_error or self.last_error:
            text += f'\n\n{self.load_error or self.last_error}'
        text += ''.join(f'\n\nGPU {adapter.name}\nHardware address: {adapter.hardware_key}' for adapter in self.inventory)
        return text

    def update_diagnostics(self):
        text = self.diagnostic_text()
        if getattr(self, 'last_diagnostics', None) == text:
            return
        self.last_diagnostics = text
        self.diagnostic.configure(state='normal')
        self.diagnostic.delete('1.0', 'end')
        self.diagnostic.insert('1.0', text)
        self.diagnostic.configure(state='disabled')

    def copy_diagnostics(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.diagnostic_text())
        self.notify('Diagnostics copied.')

    def open_display(self):
        if self.saved.display:
            webbrowser.open(f'http://{self.saved.display}/pcs')
        else:
            self.notify('Set the display address first.', error=True)

    def logs(self):
        log = self.directory / 'agent.log'
        os.startfile(log if log.is_file() else self.directory)

    def show(self, diagnostics=False):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.tabs.select(self.diagnostics_tab if diagnostics else 0)

    def tick(self):
        if self.lifetime.wait(0) and not self.closing:
            self.quit()
        if not self.closing and self.lifetime.settings_requested():
            self.show()
        while not self.closing:
            try:
                action, value = self.events.get_nowait()
            except Empty:
                break
            if action == 'report':
                self.update_status(value)
            elif action == 'diagnostics':
                self.show(True)
            elif action in ('start', 'pause'):
                self.pause(action == 'pause')
            else:
                getattr(self, action)()
        if self.closing:
            if not (self.worker and self.worker.is_alive()) or time.monotonic() >= self.close_deadline:
                self.tray.stop()
                self.root.destroy()
                return
        else:
            if time.monotonic() - self.last_scan >= 15:
                self.scan()
            if self.retry_at and time.monotonic() >= self.retry_at:
                self.request_run()
            if self.pending and not (self.worker and self.worker.is_alive()):
                self.start_worker()
            if self.tabs.select() == str(self.diagnostics_tab):
                self.update_diagnostics()
        self.root.after(150, self.tick)

    def quit(self):
        self.closing = True
        self.close_deadline = time.monotonic() + 10
        self.root.withdraw()
        self.stop_worker.set()


def run_desktop(show_settings, send_samples):
    with InstalledRun() as instance:
        if instance.already_running:
            if show_settings:
                instance.request_settings()
            return
        instance.listen_for_settings()
        root = tk.Tk()
        root.withdraw()
        desktop = Desktop(root, instance, send_samples)
        if show_settings:
            desktop.show()
        root.mainloop()
