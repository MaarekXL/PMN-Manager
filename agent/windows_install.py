"""Configuration and lifecycle for an installed per-user Windows agent."""

import configparser
import ctypes as ct
from ctypes import wintypes as wt
import hashlib
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys
import time


def install_dir():
    launcher = sys.executable if getattr(sys, 'frozen', False) else __file__
    return Path(launcher).resolve().parent


def load_config(args, parser):
    parser_config = configparser.ConfigParser(interpolation=None)
    path = install_dir() / 'agent.ini'
    try:
        with path.open(encoding='utf-8-sig') as file:
            parser_config.read_file(file)
        section = parser_config['agent']
        args.display = section.get('display', '').strip()
        args.port = section.getint('port', 42100)
        args.id = section.getint('id', 0)
        args.name = section.get('name', '').strip() or args.name
        args.gpu = section.get('gpu', '').strip() or None
        args.interval = section.getfloat('interval', 1)
        args.storage = section.get('storage', 'all').strip()
        args.interface = section.get('interface', '').strip() or None
        args.sensors = section.getboolean('sensors', True)
        args.gpu_slot = [line.strip() for line in section.get('gpu_slot', '').splitlines() if line.strip()]
    except (OSError, UnicodeError, KeyError, ValueError, configparser.Error) as error:
        parser.error(f'Cannot read {path}: {error}')
    if not 0 <= args.id <= 15:
        parser.error('PC ID must be between 0 and 15.')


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

    def open(self):
        handle = self.kernel.OpenEventW(0x0002, False, self.name)  # EVENT_MODIFY_STATE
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
        return self

    def __exit__(self, *_):
        self.api.kernel.CloseHandle(self.handle)

    def wait(self, seconds):
        status = self.api.kernel.WaitForSingleObject(self.handle, round(seconds * 1000))
        if status == 0xFFFFFFFF:
            raise ct.WinError(ct.get_last_error())
        return status == 0


def stop_installed():
    api = EventApi()
    handle = api.open()
    if not handle:
        return True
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
