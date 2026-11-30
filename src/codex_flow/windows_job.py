"""Windows 10+ process creation with membership in a private job at creation time."""
from contextlib import ExitStack
import ctypes as C
from ctypes import wintypes as W
import msvcrt
import os
from pathlib import Path
import subprocess
import time
from uuid import uuid4

from .contracts import ProcessIdentity


_kernel = C.WinDLL("kernel32", use_last_error=True)
_size = C.c_size_t


class _Startup(C.Structure):
    _fields_ = [
        ("cb", W.DWORD), ("reserved", W.LPWSTR), ("desktop", W.LPWSTR), ("title", W.LPWSTR),
        ("x", W.DWORD), ("y", W.DWORD), ("xs", W.DWORD), ("ys", W.DWORD),
        ("xc", W.DWORD), ("yc", W.DWORD), ("fill", W.DWORD), ("flags", W.DWORD),
        ("show", W.WORD), ("reserved_size", W.WORD), ("reserved_ptr", W.LPVOID),
        ("stdin", W.HANDLE), ("stdout", W.HANDLE), ("stderr", W.HANDLE),
    ]


class _StartupEx(C.Structure):
    _fields_ = [("startup", _Startup), ("attributes", W.LPVOID)]


class _ProcessInfo(C.Structure):
    _fields_ = [("process", W.HANDLE), ("thread", W.HANDLE), ("pid", W.DWORD), ("tid", W.DWORD)]


class _BasicLimit(C.Structure):
    _fields_ = [
        ("process_time", C.c_int64), ("job_time", C.c_int64), ("flags", W.DWORD),
        ("min_working_set", _size), ("max_working_set", _size), ("process_limit", W.DWORD),
        ("affinity", _size), ("priority", W.DWORD), ("scheduling", W.DWORD),
    ]


class _ExtendedLimit(C.Structure):
    _fields_ = [("basic", _BasicLimit), ("io_counters", C.c_uint64 * 6),
                ("process_mem", _size), ("job_mem", _size), ("peak_process", _size), ("peak_job", _size)]


class _Accounting(C.Structure):
    _fields_ = [("times", C.c_int64 * 4), ("page_faults", W.DWORD), ("total", W.DWORD),
                ("active", W.DWORD), ("terminated", W.DWORD)]


def _function(name, result, *args):
    fn = getattr(_kernel, name)
    fn.restype, fn.argtypes = result, args
    return fn


_create_job = _function("CreateJobObjectW", W.HANDLE, W.LPVOID, W.LPCWSTR)
_set_job = _function("SetInformationJobObject", W.BOOL, W.HANDLE, C.c_int, W.LPVOID, W.DWORD)
_query_job = _function("QueryInformationJobObject", W.BOOL, W.HANDLE, C.c_int, W.LPVOID, W.DWORD, W.LPVOID)
_terminate = _function("TerminateJobObject", W.BOOL, W.HANDLE, W.UINT)
_close = _function("CloseHandle", W.BOOL, W.HANDLE)
_init_attrs = _function("InitializeProcThreadAttributeList", W.BOOL, W.LPVOID, W.DWORD, W.DWORD, C.POINTER(_size))
_set_attr = _function("UpdateProcThreadAttribute", W.BOOL, W.LPVOID, W.DWORD, _size, W.LPVOID, _size, W.LPVOID, W.LPVOID)
_del_attrs = _function("DeleteProcThreadAttributeList", None, W.LPVOID)
_create = _function("CreateProcessW", W.BOOL, W.LPCWSTR, W.LPWSTR, W.LPVOID, W.LPVOID, W.BOOL,
                    W.DWORD, W.LPVOID, W.LPCWSTR, C.POINTER(_StartupEx), C.POINTER(_ProcessInfo))
_wait = _function("WaitForSingleObject", W.DWORD, W.HANDLE, W.DWORD)
_exit_code = _function("GetExitCodeProcess", W.BOOL, W.HANDLE, C.POINTER(W.DWORD))
_times = _function("GetProcessTimes", W.BOOL, W.HANDLE, W.LPVOID, W.LPVOID, W.LPVOID, W.LPVOID)


def _check(result):
    if not result:
        raise C.WinError(C.get_last_error())
    return result


def product_version(executable):
    """Read a standalone native binary's PE version resource without running it."""
    version = C.WinDLL("version", use_last_error=True)
    size_of = version.GetFileVersionInfoSizeW
    size_of.argtypes, size_of.restype = [W.LPCWSTR, C.POINTER(W.DWORD)], W.DWORD
    read = version.GetFileVersionInfoW
    read.argtypes, read.restype = [W.LPCWSTR, W.DWORD, W.DWORD, W.LPVOID], W.BOOL
    query = version.VerQueryValueW
    query.argtypes, query.restype = [W.LPVOID, W.LPCWSTR, C.POINTER(W.LPVOID), C.POINTER(W.UINT)], W.BOOL
    size = _check(size_of(str(executable), None))
    if size > 4 * 1024 * 1024:
        raise OSError("version resource exceeds bound")
    data = C.create_string_buffer(size)
    _check(read(str(executable), 0, size, data))
    pointer, length = W.LPVOID(), W.UINT()
    _check(query(data, "\\", C.byref(pointer), C.byref(length)))
    if length.value < 13 * 4:
        raise OSError("invalid version resource")
    info = C.cast(pointer, C.POINTER(W.DWORD))
    if info[0] != 0xFEEF04BD:
        raise OSError("invalid version signature")
    parts = [info[4] >> 16, info[4] & 0xffff, info[5] >> 16, info[5] & 0xffff]
    return ".".join(map(str, parts if parts[-1] else parts[:3]))


class OwnedProcess:
    def __init__(self, argv: list[str], cwd: Path, env: dict[str, str]):
        # Persistent handles use their own stack. A partial initialization closes
        # the job as well, terminating any child already created inside it.
        with ExitStack() as persistent, ExitStack() as setup:
            job_name = "Local\\CodexFlow-" + uuid4().hex
            C.set_last_error(0)
            self.job = _check(_create_job(None, job_name))
            if C.get_last_error() == 183:
                _close(self.job)
                self.job = None
                raise OSError("Job name collision")
            persistent.callback(self.close_job)
            limits = _ExtendedLimit()
            limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, no breakaway
            _check(_set_job(self.job, 9, C.byref(limits), C.sizeof(limits)))
            child_handles = []
            parent_pipes = []
            for child_reads in (True, False, False):
                read, write = os.pipe()
                child, parent = (read, write) if child_reads else (write, read)
                setup.callback(os.close, child)
                parent_pipes.append(persistent.enter_context(os.fdopen(parent, "wb" if child_reads else "rb", buffering=0)))
                handle = msvcrt.get_osfhandle(child)
                os.set_handle_inheritable(handle, True)
                child_handles.append(handle)
            self.stdin, self.stdout, self.stderr = parent_pipes
            size = _size()
            _init_attrs(None, 2, 0, C.byref(size))
            if C.get_last_error() != 122:  # documented sizing call returns ERROR_INSUFFICIENT_BUFFER
                raise C.WinError(C.get_last_error())
            attrs = C.create_string_buffer(size.value)
            _check(_init_attrs(attrs, 2, 0, C.byref(size)))
            setup.callback(_del_attrs, attrs)
            handles = (W.HANDLE * 3)(*child_handles)
            jobs = (W.HANDLE * 1)(self.job)
            # HANDLE_LIST and JOB_LIST respectively. Failure must precede any execution.
            _check(_set_attr(attrs, 0, 0x20002, handles, C.sizeof(handles), None, None))
            _check(_set_attr(attrs, 0, 0x2000D, jobs, C.sizeof(jobs), None, None))
            startup = _StartupEx()
            startup.startup.cb = C.sizeof(startup)
            startup.startup.flags = 0x100  # STARTF_USESTDHANDLES
            startup.startup.stdin, startup.startup.stdout, startup.startup.stderr = child_handles
            startup.attributes = C.addressof(attrs)
            block = "\0".join(f"{k}={v}" for k, v in sorted(env.items(), key=lambda kv: kv[0].upper())) + "\0"
            environ = C.create_unicode_buffer(block)
            command = C.create_unicode_buffer(subprocess.list2cmdline(argv))
            info = _ProcessInfo()
            flags = 0x08000000 | 0x00080000 | 0x00000400
            _check(_create(argv[0], command, None, None, True, flags, environ, str(cwd),
                           C.byref(startup), C.byref(info)))
            setup.callback(_close, info.thread)
            self.handle = info.process
            persistent.callback(_close, self.handle)
            times = [C.c_uint64() for _ in range(4)]
            # Creation succeeded already. Transfer ownership even if the
            # timestamp query fails so the supervisor can confirm termination.
            try:
                _check(_times(self.handle, *(C.byref(value) for value in times)))
                creation_time = times[0].value
            except OSError:
                creation_time = None
            self.identity = ProcessIdentity(info.pid, creation_time, job_name)
            self._resources = persistent.pop_all()

    def poll(self) -> int | None:
        status = _wait(self.handle, 0)
        if status == 258:  # WAIT_TIMEOUT
            return None
        if status != 0:
            raise C.WinError(C.get_last_error())
        result = W.DWORD()
        _check(_exit_code(self.handle, C.byref(result)))
        return result.value

    def stop_tree(self):
        _check(_terminate(self.job, 1))
        deadline = time.monotonic() + 10
        counts = _Accounting()
        while True:
            _check(_query_job(self.job, 1, C.byref(counts), C.sizeof(counts), None))
            if counts.active == 0:
                return
            if time.monotonic() >= deadline:
                raise OSError("owned job termination unconfirmed")
            time.sleep(0.01)

    def close(self):
        self.close_job()
        self._resources.close()

    def close_job(self):
        if self.job is not None:
            _close(self.job)
            self.job = None
