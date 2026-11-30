"""Native, process-owned byte range locks; no persistent ownership assertions."""
from contextlib import contextmanager
import ctypes as C
from ctypes import wintypes as W
import time
from .privacy import private_root, managed_file, _function, _kernel

class LockBusy(TimeoutError):
    pass

class _Overlapped(C.Structure):
    _fields_ = [('internal', C.c_size_t), ('internal_high', C.c_size_t),
                ('offset', W.DWORD), ('offset_high', W.DWORD), ('event', W.HANDLE)]

_lock = _function(_kernel, 'LockFileEx', W.BOOL, W.HANDLE, W.DWORD, W.DWORD, W.DWORD, W.DWORD, C.POINTER(_Overlapped))
_unlock = _function(_kernel, 'UnlockFileEx', W.BOOL, W.HANDLE, W.DWORD, W.DWORD, W.DWORD, C.POINTER(_Overlapped))

@contextmanager
def file_lock(path, *, exclusive=True, timeout=5.0):
    with private_root(path.parent) as user, managed_file(path, user, writable=True, create=True) as handle:
        overlapped = _Overlapped()
        deadline = time.monotonic() + timeout
        while not _lock(handle, 1 | (2 if exclusive else 0), 0, 1, 0, C.byref(overlapped)):
            error = C.get_last_error()
            if error not in (33, 158):
                raise C.WinError(error)
            if time.monotonic() >= deadline:
                raise LockBusy(f'Storage lock busy: {path.name}')
            time.sleep(min(0.02, max(0, deadline - time.monotonic())))
        try:
            yield
        finally:
            if not _unlock(handle, 0, 1, 0, C.byref(overlapped)):
                raise C.WinError(C.get_last_error())
