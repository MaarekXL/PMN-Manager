"""Protect the display's ASCII telemetry key with current-user Windows DPAPI."""

import base64
import ctypes
from ctypes import wintypes

from pmn_lease import HEX_KEY


class Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(function, data):
    crypt = ctypes.WinDLL('crypt32.dll', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32.dll', use_last_error=True)
    transform = getattr(crypt, function)
    transform.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    transform.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source, result = Blob(len(buffer), buffer), Blob()
    try:
        if not transform(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
            raise ValueError('Windows could not access the protected display key for this user.')
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(buffer, 0, len(buffer))
        if result.data:
            ctypes.memset(result.data, 0, result.size)
            kernel.LocalFree(result.data)


def protect_key(key):
    if not HEX_KEY.fullmatch(key):
        raise ValueError('Enter exactly 32 lowercase hexadecimal characters for the display key.')
    return base64.b64encode(_dpapi('CryptProtectData', key.encode('ascii'))).decode('ascii')


def unprotect_key(protected):
    try:
        key = _dpapi('CryptUnprotectData', base64.b64decode(protected, validate=True))
        if len(key) == 32 and HEX_KEY.fullmatch(key.decode('ascii')):
            return key
    except (ValueError, UnicodeError):
        pass
    raise ValueError('The saved display key could not be opened. Enter it again in Settings.')
