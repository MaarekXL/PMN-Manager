"""Configuration and lifecycle for an installed per-user Windows agent."""

import ctypes as ct
from ctypes import wintypes as wt
import hashlib
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys
import time
import winreg

import psutil


def install_dir():
    launcher = sys.executable if getattr(sys, 'frozen', False) else __file__
    return Path(launcher).resolve().parent


STARTUP_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
STARTUP_VALUE = 'PMNManagerAgent'


def starts_at_signin():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_KEY) as key:
            return bool(winreg.QueryValueEx(key, STARTUP_VALUE)[0])
    except FileNotFoundError:
        return False


def set_starts_at_signin(enabled):
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, STARTUP_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            launcher = install_dir() / 'PMN-Agent-Background.exe'
            winreg.SetValueEx(key, STARTUP_VALUE, 0, winreg.REG_SZ, f'"{launcher}" --tray')
        else:
            try:
                winreg.DeleteValue(key, STARTUP_VALUE)
            except FileNotFoundError:
                pass


class EventApi:
    def __init__(self):
        digest = hashlib.sha256(str(install_dir()).casefold().encode('utf-8')).hexdigest()
        self.name = f'Local\\PMNAgent-{digest}'
        self.kernel = ct.WinDLL('kernel32.dll', use_last_error=True)
        handle = wt.HANDLE
        methods = {
            'CreateEventW': ([ct.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR], handle),
            'OpenEventW': ([wt.DWORD, wt.BOOL, wt.LPCWSTR], handle),
            'SetEvent': ([handle], wt.BOOL),
            'WaitForSingleObject': ([handle, wt.DWORD], wt.DWORD),
            'CloseHandle': ([handle], wt.BOOL),
        }
        for name, (parameters, result) in methods.items():
            method = getattr(self.kernel, name)
            method.argtypes = parameters
            method.restype = result

    def open(self, suffix=''):
        handle = self.kernel.OpenEventW(0x0002, False, self.name + suffix)  # EVENT_MODIFY_STATE
        if not handle and ct.get_last_error() != 2:  # ERROR_FILE_NOT_FOUND
            raise ct.WinError(ct.get_last_error())
        return handle


class InstalledRun:
    def __enter__(self):
        self.api = EventApi()
        ct.set_last_error(0)
        self.handle = self.api.kernel.CreateEventW(None, True, False, self.api.name)
        if not self.handle:
            raise ct.WinError(ct.get_last_error())
        self.already_running = ct.get_last_error() == 183  # ERROR_ALREADY_EXISTS
        self.show_event = None
        return self

    def __exit__(self, *_):
        if self.show_event:
            self.api.kernel.CloseHandle(self.show_event)
        self.api.kernel.CloseHandle(self.handle)

    def wait(self, seconds):
        return self._wait(self.handle, seconds)

    def _wait(self, handle, seconds):
        status = self.api.kernel.WaitForSingleObject(handle, round(seconds * 1000))
        if status == 0xFFFFFFFF:
            raise ct.WinError(ct.get_last_error())
        return status == 0

    def listen_for_settings(self):
        self.show_event = self.api.kernel.CreateEventW(None, False, False, self.api.name + '-show')
        if not self.show_event:
            raise ct.WinError(ct.get_last_error())

    def settings_requested(self):
        return self._wait(self.show_event, 0)

    def request_settings(self):
        for _ in range(10):
            handle = self.api.open('-show')
            if handle:
                try:
                    self.api.kernel.SetEvent(handle)
                finally:
                    self.api.kernel.CloseHandle(handle)
                return
            time.sleep(0.1)


def stop_installed():
    api = EventApi()
    handle = api.open()
    if not handle:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and starting_installed_agent():
            time.sleep(0.1)
            handle = api.open()
            if handle:
                break
        if not handle:
            return not starting_installed_agent()
    try:
        if not api.kernel.SetEvent(handle):
            raise ct.WinError(ct.get_last_error())
    finally:
        api.kernel.CloseHandle(handle)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        handle = api.open()
        if not handle:
            return True
        api.kernel.CloseHandle(handle)
        time.sleep(0.1)
    return False


def starting_installed_agent():
    launcher = install_dir() / 'PMN-Agent-Background.exe'
    for process in psutil.process_iter(['name']):
        if (process.info['name'] or '').casefold() != launcher.name.casefold():
            continue
        try:
            if (Path(process.exe()).resolve() == launcher and
                    '--stop-installed' not in process.cmdline()[1:]):
                return True
        except (psutil.Error, OSError):
            continue
    return False


class LogStream:
    def __init__(self, logger):
        self.logger = logger

    def write(self, text):
        if text.strip():
            self.logger.info(text.rstrip())

    def flush(self):
        pass


def background_log():
    logger = logging.getLogger('pmn-agent')
    logger.setLevel(logging.INFO)
    handler = RotatingFileHandler(install_dir() / 'agent.log', maxBytes=512_000,
                                  backupCount=1, encoding='utf-8', delay=True)
    handler.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
    logger.addHandler(handler)
    return logger, LogStream(logger)
