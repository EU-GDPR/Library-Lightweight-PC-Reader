import ctypes
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from reader_runtime import hold_install_mutex, mutex_name, profile_session


@unittest.skipUnless(os.name == 'nt', 'Windows installer coordination')
class RuntimeTests(unittest.TestCase):
    def test_second_process_forwards_path_then_lock_can_be_reacquired(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            book = directory / 'Example book.pdf'
            child = ('from pathlib import Path; from reader_runtime import profile_session; '
                     'import sys; session = profile_session(Path(sys.argv[1]), Path(sys.argv[2])); '
                     'assert session.__enter__() is None; session.__exit__(None, None, None)')
            with profile_session(directory) as owner:
                subprocess.run([sys.executable, '-B', '-c', child, temp, str(book)], check=True, timeout=8)
                request, = owner.directory.glob('*.ready')
                self.assertEqual(request.read_text(encoding='utf-8'), str(book))
            with profile_session(directory) as next_owner:
                self.assertIsNotNone(next_owner)

    def test_mutex_exists_only_while_its_installation_is_running(self):
        with tempfile.TemporaryDirectory() as directory:
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel.OpenMutexW.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_wchar_p]
            kernel.OpenMutexW.restype = ctypes.c_void_p
            kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            def exists(path):
                handle = kernel.OpenMutexW(0x00100000, False, mutex_name(path))
                if handle:
                    kernel.CloseHandle(handle)
                return bool(handle)
            self.assertFalse(exists(directory))
            release = hold_install_mutex(directory)
            try:
                self.assertTrue(exists(directory))
                self.assertTrue(exists(directory.upper()))
                self.assertFalse(exists(Path(directory) / 'Other installation'))
            finally:
                release()
            self.assertFalse(exists(directory))


if __name__ == '__main__':
    unittest.main()
