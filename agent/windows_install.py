"""Configuration and lifecycle for an installed per-user Windows agent."""

import ctypes as ct
from ctypes import wintypes as wt
import hashlib
import logging
from logging.handlers import RotatingFileHandler
import os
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
ADMIN_OPTION = 'run-as-administrator'


def windows_identity():
    kernel = ct.WinDLL('kernel32.dll', use_last_error=True)
    security = ct.WinDLL('advapi32.dll', use_last_error=True)
    kernel.GetCurrentProcess.restype = wt.HANDLE
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    kernel.LocalFree.argtypes = [ct.c_void_p]
    kernel.LocalFree.restype = ct.c_void_p
    security.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ct.POINTER(wt.HANDLE)]
    security.GetTokenInformation.argtypes = [wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD, ct.POINTER(wt.DWORD)]
    security.ConvertSidToStringSidW.argtypes = [ct.c_void_p, ct.POINTER(wt.LPWSTR)]
    token = wt.HANDLE()
    if not security.OpenProcessToken(kernel.GetCurrentProcess(), 8, ct.byref(token)):  # TOKEN_QUERY
        raise ct.WinError(ct.get_last_error())
    try:
        elevation = wt.DWORD()
        size = wt.DWORD()
        if not security.GetTokenInformation(token, 18, ct.byref(elevation), ct.sizeof(elevation), ct.byref(size)):
            raise ct.WinError(ct.get_last_error())
        security.GetTokenInformation(token, 1, None, 0, ct.byref(size))  # TokenUser
        data = ct.create_string_buffer(size.value)
        if not security.GetTokenInformation(token, 1, data, size, ct.byref(size)):
            raise ct.WinError(ct.get_last_error())
        sid = wt.LPWSTR()
        if not security.ConvertSidToStringSidW(ct.cast(data, ct.POINTER(ct.c_void_p))[0], ct.byref(sid)):
            raise ct.WinError(ct.get_last_error())
        try:
            return sid.value, elevation.value
        finally:
            kernel.LocalFree(ct.cast(sid, ct.c_void_p))
    finally:
        kernel.CloseHandle(token)


def request_elevation(show_settings, sid):
    shell = ct.WinDLL('shell32.dll', use_last_error=True)
    shell.ShellExecuteW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, ct.c_int]
    shell.ShellExecuteW.restype = ct.c_void_p
    launcher = install_dir() / 'PMN-Agent-Background.exe'
    action = '--settings' if show_settings else '--tray'
    # A self-launch in one-file builds must unpack independently of this process.
    previous = os.environ.get('PYINSTALLER_RESET_ENVIRONMENT')
    os.environ['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    try:
        result = shell.ShellExecuteW(None, 'runas', str(launcher), f'{action} --elevation-owner {sid}', str(launcher.parent), 1)
        return bool(result and result > 32)
    finally:
        if previous is None:
            del os.environ['PYINSTALLER_RESET_ENVIRONMENT']
        else:
            os.environ['PYINSTALLER_RESET_ENVIRONMENT'] = previous


def is_administrator():
    return bool(ct.windll.shell32.IsUserAnAdmin())


class EventSecurity(ct.Structure):
    _fields_ = [('size', wt.DWORD), ('descriptor', ct.c_void_p), ('inherit', wt.BOOL)]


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
            'LocalFree': ([ct.c_void_p], ct.c_void_p),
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

    def create(self, suffix='', manual_reset=True, *, shared=False):
        descriptor = ct.c_void_p()
        attributes = None
        if shared:
            sid, _ = windows_identity()
            security = ct.WinDLL('advapi32.dll', use_last_error=True)
            convert = security.ConvertStringSecurityDescriptorToSecurityDescriptorW
            convert.argtypes = [wt.LPCWSTR, wt.DWORD, ct.POINTER(ct.c_void_p), ct.POINTER(wt.DWORD)]
            # The signed-in user can signal Stop and Show across medium/high integrity.
            sddl = f'D:P(A;;GA;;;SY)(A;;GA;;;{sid})S:(ML;;NW;;;ME)'
            if not convert(sddl, 1, ct.byref(descriptor), None):
                raise ct.WinError(ct.get_last_error())
            attributes = ct.byref(EventSecurity(ct.sizeof(EventSecurity), descriptor, False))
        try:
            ct.set_last_error(0)
            handle = self.kernel.CreateEventW(attributes, manual_reset, False, self.name + suffix)
            error = ct.get_last_error()
            if not handle:
                raise ct.WinError(error)
            return handle, error == 183  # ERROR_ALREADY_EXISTS
        finally:
            if descriptor:
                self.kernel.LocalFree(descriptor)


def request_settings(api):
    for _ in range(10):
        handle = api.open('-show')
        if handle:
            try:
                api.kernel.SetEvent(handle)
            finally:
                api.kernel.CloseHandle(handle)
            return
        time.sleep(0.1)


def launch_administrator(show_settings, expected_owner=None):
    """Return whether the administrator launch was handled, plus a diagnostics message."""
    if not expected_owner and not (install_dir() / ADMIN_OPTION).is_file():
        return False, ''
    sid, elevation = windows_identity()
    if expected_owner and sid != expected_owner:
        user = ct.WinDLL('user32.dll', use_last_error=True)
        user.MessageBoxW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT]
        user.MessageBoxW(None, 'Approve the request with the Windows account that runs PMN Manager.', 'PMN Manager', 0x10)
        return True, ''
    if elevation == 2 or is_administrator():
        return False, ''
    if elevation != 3:  # TokenElevationTypeLimited identifies a split administrator token.
        return False, 'Administrator mode requires an administrator Windows account. Using standard rights.'

    api = EventApi()
    running = api.open()
    if running:
        api.kernel.CloseHandle(running)
        if show_settings:
            request_settings(api)
        return True, ''
    guard, pending = api.create('-uac')
    try:
        if pending or request_elevation(show_settings, sid):
            return True, ''
        return False, 'Windows did not grant administrator access. Using standard rights.'
    finally:
        api.kernel.CloseHandle(guard)


class InstalledRun:
    def __enter__(self):
        self.api = EventApi()
        self.handle, self.already_running = self.api.create(shared=True)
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
        self.show_event, _ = self.api.create('-show', manual_reset=False, shared=True)

    def settings_requested(self):
        return self._wait(self.show_event, 0)

    def request_settings(self):
        request_settings(self.api)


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
