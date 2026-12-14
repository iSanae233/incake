"""Narrow Darwin permission support, NOT a general metadata copier.

ABI source: local MacOSX.sdk/usr/include/sys/acl.h and sys/xattr.h;
semantics: acl_get(3), acl_set(3), acl_copy_ext(3), acl_free(3).
acl_t/acl_entry_t are opaque void pointers; no structure layout is assumed.
ACL_TYPE_EXTENDED=0x100 and XATTR_NOFOLLOW=1 come from those headers.
External ACL bytes are produced/consumed only by Apple's conversion functions.
Other platforms fail closed (no shell or legacy fallback).
"""
from __future__ import annotations

import ctypes as C
import errno
from functools import lru_cache
import os
import sys

ACL_TYPE_EXTENDED = 0x100
XATTR_NOFOLLOW = 1


def _error(operation):
    code = C.get_errno() or errno.EIO
    return OSError(code, f'{operation}: {os.strerror(code)}')


@lru_cache(maxsize=1)
def _api():
    if sys.platform != 'darwin':
        raise OSError(errno.ENOTSUP, 'native permission preservation requires Darwin')
    try:
        lib = C.CDLL('/usr/lib/libSystem.B.dylib', use_errno=True)
        signatures = {
            'acl_get_link_np': ([C.c_char_p, C.c_int], C.c_void_p),
            'acl_get_fd_np': ([C.c_int, C.c_int], C.c_void_p),
            'acl_set_fd_np': ([C.c_int, C.c_void_p, C.c_int], C.c_int),
            'acl_init': ([C.c_int], C.c_void_p),
            'acl_free': ([C.c_void_p], C.c_int),
            'acl_size': ([C.c_void_p], C.c_ssize_t),
            'acl_copy_ext': ([C.c_void_p, C.c_void_p, C.c_ssize_t], C.c_ssize_t),
            'acl_copy_int': ([C.c_void_p], C.c_void_p),
            'acl_get_entry': ([C.c_void_p, C.c_int, C.POINTER(C.c_void_p)], C.c_int),
            'listxattr': ([C.c_char_p, C.c_void_p, C.c_size_t, C.c_int], C.c_ssize_t),
        }
        for name, (args, result) in signatures.items():
            fn = getattr(lib, name)
            fn.argtypes, fn.restype = args, result
        return lib
    except (OSError, AttributeError) as exc:
        raise OSError(errno.ENOTSUP, f'Darwin permission API unavailable: {exc}') from exc


def _export(acl):
    lib = _api()
    if not acl:
        raise _error('ACL retrieval')
    try:
        size = lib.acl_size(acl)
        if size < 0:
            raise _error('acl_size')
        buf = C.create_string_buffer(size)
        count = lib.acl_copy_ext(buf, acl, size)
        if count < 0:
            raise _error('acl_copy_ext')
        return buf.raw[:count]
    finally:
        lib.acl_free(acl)


def read_acl(path):
    acl = _api().acl_get_link_np(os.fsencode(path), ACL_TYPE_EXTENDED)
    if not acl and C.get_errno() == errno.ENOENT:
        # Local Darwin returns ENOENT for an absent extended ACL as well as a
        # missing file (native_probe evidence). Do NOT treat missing files as
        # ACL-free: establish existence again. Not an external-editor CAS.
        os.lstat(path)
        return empty_acl()
    return _export(acl)


def read_fd_acl(fd):
    acl = _api().acl_get_fd_np(fd, ACL_TYPE_EXTENDED)
    if not acl and C.get_errno() == errno.ENOENT:
        os.fstat(fd)  # EBADF is not ACL absence.
        return empty_acl()
    return _export(acl)


def empty_acl():
    return _export(_api().acl_init(0))


def has_entries(acl_bytes):
    lib = _api()
    acl = lib.acl_copy_int(C.create_string_buffer(acl_bytes))
    if not acl:
        raise _error('acl_copy_int')
    try:
        entry = C.c_void_p()
        # Darwin acl_get_entry(3): 0 on success, -1 / EINVAL when no entry.
        C.set_errno(0)
        result = lib.acl_get_entry(acl, 0, C.byref(entry))  # ACL_FIRST_ENTRY
        if result == 0:
            return True
        if C.get_errno() == errno.EINVAL:
            return False
        raise _error('acl_get_entry')
    finally:
        lib.acl_free(acl)


def set_fd_acl(fd, acl_bytes):
    lib = _api()
    acl = lib.acl_copy_int(C.create_string_buffer(acl_bytes))
    if not acl:
        raise _error('acl_copy_int')
    try:
        if lib.acl_set_fd_np(fd, acl, ACL_TYPE_EXTENDED) < 0:
            raise _error('acl_set_fd_np')
    finally:
        lib.acl_free(acl)
    if read_fd_acl(fd) != acl_bytes:
        raise OSError(errno.ENOTSUP, 'Darwin ACL read-back differs from requested ACL')


def require_no_special_xattrs(path):
    # Permission preservation only: com.apple.provenance is automatically
    # present even on locally created empty files here. It is NOT copied or
    # claimed preserved. All other xattrs, including resource forks, are refused.
    lib = _api()
    count = lib.listxattr(os.fsencode(path), None, 0, XATTR_NOFOLLOW)
    if count < 0:
        raise _error('listxattr')
    buf = C.create_string_buffer(count)
    count = lib.listxattr(os.fsencode(path), buf, count, XATTR_NOFOLLOW)
    if count < 0:
        raise _error('listxattr')
    if count > len(buf):
        raise OSError(errno.EAGAIN, 'extended attributes changed during inspection')
    names = set(buf.raw[:count].split(b'\x00')) - {b'', b'com.apple.provenance'}
    if names:
        raise OSError(errno.ENOTSUP, f'extended attributes/resource forks are unsupported: {sorted(names)!r}', os.fspath(path))
