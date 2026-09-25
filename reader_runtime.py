"""Windows installer coordination; no installer dependency at run time."""
import ctypes
import hashlib
import os
from pathlib import Path


def mutex_name(directory):
    # Match the installer's UTF-8 hash of its normalized installation directory.
    normalized = str(Path(directory).resolve()).rstrip('\\/').lower()
    return 'Local\\QuietReader-' + hashlib.sha256(normalized.encode('utf-8')).hexdigest()


def hold_install_mutex(directory):
    """Return a release callback; Setup asks the user to close this installation."""
    if os.name != 'nt':
        return lambda: None
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel.CloseHandle.restype = ctypes.c_int
    handle = kernel.CreateMutexW(None, False, mutex_name(directory))
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    return lambda: kernel.CloseHandle(handle)
