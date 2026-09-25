import ctypes
import os
from pathlib import Path
import tempfile
import unittest
from reader_runtime import hold_install_mutex, mutex_name


@unittest.skipUnless(os.name == 'nt', 'Windows installer coordination')
class RuntimeTests(unittest.TestCase):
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
