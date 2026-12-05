"""Windows installer coordination; no installer dependency at run time."""
from contextlib import contextmanager
import errno
import tempfile
import time
import uuid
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


class LaunchInbox:
    def __init__(self, directory):
        self.directory = directory

    def attach(self, app):
        def check():
            try:
                for request in sorted(self.directory.glob('*.ready')):
                    path = request.read_text(encoding='utf-8')
                    grabbed = app.grab_current()
                    window = grabbed or app
                    if app.state() == 'iconic':
                        app.deiconify()
                    window.winfo_toplevel().lift()
                    if not grabbed:
                        app.focus_force()
                    if path and (grabbed or app._opening):
                        break
                    request.unlink()
                    if path and Path(path).is_file():
                        app.open_book(path)
            finally:
                app.after(300, check)
        app.after(300, check)


def try_lock(stream):
    stream.seek(0)
    try:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        if error.errno in (errno.EACCES, errno.EAGAIN):
            return False
        raise
    return True


@contextmanager
def profile_session(directory, book=None):
    """Lock this data folder before reading any state. Closing the handle releases it."""
    directory.mkdir(parents=True, exist_ok=True)
    lock_path = directory / '.quiet-reader.lock'
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(fd, 'r+b', buffering=0) as lock:
        deadline = time.monotonic() + 5
        while not try_lock(lock):
            # Byte zero is locked. The remaining bytes identify the active inbox.
            lock.seek(1)
            marker = lock.read(120).decode('ascii', errors='ignore').split()
            if len(marker) == 2 and marker[0].isdecimal() and marker[1].startswith('quiet-launch-') and Path(marker[1]).name == marker[1]:
                inbox = Path(tempfile.gettempdir()) / marker[1]
                staged = inbox / (uuid.uuid4().hex + '.tmp')
                try:
                    staged.write_text(str(book) if book else '', encoding='utf-8')
                    staged.replace(staged.with_suffix('.ready'))
                except FileNotFoundError:
                    pass  # The previous process is closing; retry the lock.
                else:
                    if os.name == 'nt':
                        ctypes.windll.user32.AllowSetForegroundWindow(int(marker[0]))
                    yield None
                    return
            if time.monotonic() >= deadline:
                raise RuntimeError('Quiet Reader is already using this reading profile.')
            time.sleep(.05)
        name = uuid.uuid4().hex
        with tempfile.TemporaryDirectory(prefix='quiet-launch-'+name+'-', dir=tempfile.gettempdir()) as folder:
            inbox = Path(folder)
            try:
                lock.seek(1)
                lock.write(f'{os.getpid()} {inbox.name}'.encode('ascii'))
                lock.truncate()
                yield LaunchInbox(inbox)
            finally:
                lock.truncate(1)
