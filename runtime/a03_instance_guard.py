from contextlib import contextmanager
import ctypes
from ctypes import wintypes


@contextmanager
def single_instance():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL

    handle = kernel.CreateMutexW(None, True, "Local\\PBFM00_RAM_Unlock_Operation_v1")
    if not handle:
        raise OSError(ctypes.get_last_error(), "CreateMutexW failed")
    try:
        if ctypes.get_last_error() == 183:
            raise RuntimeError("已有另一个 PBFM00 操作在运行")
        yield
    finally:
        kernel.CloseHandle(handle)
