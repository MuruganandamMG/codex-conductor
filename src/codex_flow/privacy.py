"""Windows private storage roots and managed file validation."""
from contextlib import ExitStack, contextmanager
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path, PureWindowsPath
import re


_kernel = C.WinDLL("kernel32", use_last_error=True)
_security = C.WinDLL("advapi32", use_last_error=True)


def _function(dll, name, result, *args):
    function = getattr(dll, name)
    function.restype, function.argtypes = result, args
    return function


def _check(result):
    if not result:
        raise C.WinError(C.get_last_error())
    return result


class _SecurityAttributes(C.Structure):
    _fields_ = [("length", W.DWORD), ("descriptor", W.LPVOID), ("inheritable", W.BOOL)]


class _StandardInfo(C.Structure):
    _fields_ = [("allocation", C.c_int64), ("size", C.c_int64), ("links", W.DWORD),
                ("delete_pending", C.c_ubyte), ("directory", C.c_ubyte)]


class _Ace(C.Structure):
    _fields_ = [("type", C.c_ubyte), ("flags", C.c_ubyte), ("size", W.WORD), ("mask", W.DWORD)]


_ptr = C.POINTER(W.LPVOID)
_dword = C.POINTER(W.DWORD)
_close = _function(_kernel, "CloseHandle", W.BOOL, W.HANDLE)
_free = _function(_kernel, "LocalFree", W.LPVOID, W.LPVOID)
_current_process = _function(_kernel, "GetCurrentProcess", W.HANDLE)
_open_token = _function(_security, "OpenProcessToken", W.BOOL, W.HANDLE, W.DWORD, _ptr)
_token_info = _function(_security, "GetTokenInformation", W.BOOL, W.HANDLE, C.c_int, W.LPVOID, W.DWORD, _dword)
_sid_string = _function(_security, "ConvertSidToStringSidW", W.BOOL, W.LPVOID, _ptr)
_from_sddl = _function(_security, "ConvertStringSecurityDescriptorToSecurityDescriptorW", W.BOOL,
                       W.LPCWSTR, W.DWORD, _ptr, _dword)
_create_directory = _function(_kernel, "CreateDirectoryW", W.BOOL, W.LPCWSTR, C.POINTER(_SecurityAttributes))
_create_file = _function(_kernel, "CreateFileW", W.HANDLE, W.LPCWSTR, W.DWORD, W.DWORD, W.LPVOID,
                         W.DWORD, W.DWORD, W.HANDLE)
_file_info = _function(_kernel, "GetFileInformationByHandleEx", W.BOOL, W.HANDLE, C.c_int, W.LPVOID, W.DWORD)
_drive_type = _function(_kernel, "GetDriveTypeW", W.UINT, W.LPCWSTR)
_volume_info = _function(_kernel, "GetVolumeInformationByHandleW", W.BOOL, W.HANDLE, W.LPWSTR,
                         W.DWORD, _dword, _dword, _dword, W.LPWSTR, W.DWORD)
_security_info = _function(_security, "GetSecurityInfo", W.DWORD, W.HANDLE, C.c_int, W.DWORD,
                           _ptr, _ptr, _ptr, _ptr, _ptr)
_descriptor_control = _function(_security, "GetSecurityDescriptorControl", W.BOOL,
                                W.LPVOID, C.POINTER(W.WORD), _dword)
_acl_info = _function(_security, "GetAclInformation", W.BOOL, W.LPVOID, W.LPVOID, W.DWORD, C.c_int)
_get_ace = _function(_security, "GetAce", W.BOOL, W.LPVOID, W.DWORD, _ptr)

_ADMINISTRATORS = "S-1-5-32-544"
_SYSTEM = "S-1-5-18"
_READ_CONTROL = 0x20000
_READ_ATTRIBUTES = 0x80
_INVALID_HANDLE = W.HANDLE(-1).value
_UNSAFE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def validate_name(name: str) -> str:
    if (not isinstance(name, str) or not name or _UNSAFE_NAME.search(name)
            or name.endswith((".", " ")) or PureWindowsPath(name).is_reserved()):
        raise ValueError("A managed file requires an unambiguous Windows name")
    return name


def _sid_text(sid):
    result = W.LPVOID()
    _check(_sid_string(sid, C.byref(result)))
    try:
        return C.wstring_at(result)
    finally:
        _free(result)


def _user_sid():
    token = W.HANDLE()
    _check(_open_token(_current_process(), 8, C.byref(token)))  # TOKEN_QUERY
    try:
        length = W.DWORD()
        _token_info(token, 1, None, 0, C.byref(length))  # TokenUser
        if C.get_last_error() != 122 or not length.value:
            raise C.WinError(C.get_last_error())
        data = C.create_string_buffer(length.value)
        _check(_token_info(token, 1, data, length, C.byref(length)))
        return _sid_text(C.cast(data, _ptr)[0])
    finally:
        _close(token)


def _trusted_sids(user):
    return {user, _SYSTEM, _ADMINISTRATORS}


def _make_root(root, user):
    descriptor = W.LPVOID()
    entries = "".join(f"(A;OICI;FA;;;{sid})" for sid in sorted(_trusted_sids(user)))
    _check(_from_sddl(f"O:{user}D:P{entries}", 1, C.byref(descriptor), None))
    try:
        attributes = _SecurityAttributes(C.sizeof(_SecurityAttributes), descriptor, False)
        if not _create_directory(str(root), C.byref(attributes)) and C.get_last_error() != 183:
            raise C.WinError(C.get_last_error())
    finally:
        _free(descriptor)


@contextmanager
def _open_checked(path, *, directory, writable=False, create=False, security=True):
    access = _READ_ATTRIBUTES | (_READ_CONTROL if security else 0)
    if writable:
        access |= 0xC0000000  # GENERIC_READ | GENERIC_WRITE
    # Reject reparse points in the named component and pin the object against deletion.
    handle = _create_file(str(path), access, 3, None, 4 if create else 3, 0x02200000, None)
    if handle == _INVALID_HANDLE:
        error = C.get_last_error()
        if error in (2, 3):
            raise FileNotFoundError(error, "Managed path does not exist", path)
        raise C.WinError(error)
    try:
        attributes = (W.DWORD * 2)()
        _check(_file_info(handle, 9, attributes, C.sizeof(attributes)))  # FileAttributeTagInfo
        if attributes[0] & 0x400 or bool(attributes[0] & 0x10) != directory:
            raise PermissionError(f"Invalid or reparse-point managed path: {path}")
        if not directory:
            standard = _StandardInfo()
            _check(_file_info(handle, 1, C.byref(standard), C.sizeof(standard)))  # FileStandardInfo
            if standard.links != 1 or standard.delete_pending:
                raise PermissionError(f"Linked or pending deletion managed file: {path}")
        yield handle
    finally:
        _close(handle)


def _check_security(handle, user, *, directory, root=False):
    descriptor, owner, acl = W.LPVOID(), W.LPVOID(), W.LPVOID()
    status = _security_info(handle, 1, 5, C.byref(owner), None, C.byref(acl), None, C.byref(descriptor))
    if status:
        raise C.WinError(status)
    try:
        trusted = _trusted_sids(user)
        expected_owners = {user} if root else trusted
        if not owner or _sid_text(owner) not in expected_owners or not acl:
            raise PermissionError("Unexpected owner or missing DACL on private storage")
        control, revision = W.WORD(), W.DWORD()
        _check(_descriptor_control(descriptor, C.byref(control), C.byref(revision)))
        if not control.value & 4 or (root and not control.value & 0x1000):
            raise PermissionError("Private storage root must have a protected DACL")
        counts = (W.DWORD * 3)()
        _check(_acl_info(acl, counts, C.sizeof(counts), 2))  # AclSizeInformation
        seen = set()
        expected_flags = 3 if directory else 0  # OBJECT_INHERIT | CONTAINER_INHERIT for directories
        for index in range(counts[0]):
            pointer = W.LPVOID()
            _check(_get_ace(acl, index, C.byref(pointer)))
            entry = _Ace.from_address(pointer.value)
            # The inherited marker is expected only on children.
            flags = entry.flags if root else entry.flags & ~0x10
            if entry.type != 0 or entry.size < C.sizeof(_Ace) + 8 or flags != expected_flags or entry.mask != 0x1F01FF:
                raise PermissionError("Unexpected DACL entry on private storage")
            sid = _sid_text(pointer.value + C.sizeof(_Ace))
            if sid not in trusted or sid in seen:
                raise PermissionError("Unexpected trustee on private storage")
            seen.add(sid)
        if seen != trusted:
            raise PermissionError("Private storage DACL is missing an approved trustee")
    finally:
        _free(descriptor)


@contextmanager
def private_root(root: Path, *, create=True):
    """Hold checked directory handles while using paths below an owned root."""
    root = Path(root)
    if not re.fullmatch(r"[A-Za-z]:\\", root.anchor) or len(root.parts) < 2:
        raise ValueError("Private storage requires an absolute local Windows path")
    for component in root.parts[1:]:
        validate_name(component)
    if _drive_type(root.anchor) != 3:  # DRIVE_FIXED, excludes UNC and mapped shares
        raise PermissionError("Private storage requires a local fixed volume")
    user = _user_sid()
    with ExitStack() as pins:
        ancestor = Path(root.anchor)
        volume = pins.enter_context(_open_checked(ancestor, directory=True, security=False))
        flags = W.DWORD()
        _check(_volume_info(volume, None, 0, None, None, C.byref(flags), None, 0))
        if not flags.value & 8:  # FILE_PERSISTENT_ACLS
            raise PermissionError("Private storage volume lacks persistent ACLs")
        for part in root.parts[1:-1]:
            ancestor /= part
            pins.enter_context(_open_checked(ancestor, directory=True, security=False))
        if create:
            _make_root(root, user)
        handle = pins.enter_context(_open_checked(root, directory=True))
        _check_security(handle, user, directory=True, root=True)
        yield user


def ensure_private_root(root: Path) -> None:
    with private_root(root):
        pass


@contextmanager
def managed_file(path: Path, user: str, *, writable=False, create=False):
    validate_name(path.name)
    with _open_checked(path, directory=False, writable=writable, create=create) as handle:
        _check_security(handle, user, directory=False)
        yield handle
