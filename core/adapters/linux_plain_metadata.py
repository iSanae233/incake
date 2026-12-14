"""Single-file replacement on Linux for ordinary, unextended files only.

This adapter has no ACL serialization or recovery protocol. Never use it as
a capability for the multi-file native journal. A new database or directory
with extended ACLs needs an explicit permissions policy.
"""
from array import array
import errno
import fcntl
import os
import stat
import sys


def _reject(message):
    raise OSError(errno.ENOTSUP, message)


def empty_acl():
    if sys.platform != 'linux' or not all(hasattr(os, fn) for fn in ('getxattr', 'listxattr')):
        _reject('Linux permission inspection unavailable')
    return b''


def require_no_special_xattrs(path):
    # listxattr alone can conceal unsupported metadata. Also probe the
    # access ACL explicitly, accepting only a definite ENODATA response.
    flags = {} if isinstance(path, int) else {'follow_symlinks': False}
    if os.listxattr(path, **flags):
        _reject('cannot preserve extended attributes on this file')
    try:
        os.getxattr(path, 'system.posix_acl_access', **flags)
    except OSError as exc:
        if exc.errno != errno.ENODATA:
            raise
    else:
        _reject('extended permissions require an ACL-aware writer')


def _check_flags(fd):
    # Linux UAPI <linux/fs.h> and <asm-generic/ioctl.h>. On these LP64
    # targets FS_IOC_GETFLAGS is _IOR('f', 1, long), returning an int.
    if sys.maxsize != 2**63 - 1 or os.uname().machine not in ('x86_64', 'aarch64'):
        _reject('unverified Linux inode flags ABI')
    flags = array('I', [0])
    fcntl.ioctl(fd, 0x80086601, flags, True)
    # Extent allocation is a filesystem implementation detail. No other
    # flag, including NODUMP, is silently lost when replacing the inode.
    if flags[0] & ~0x00080000:
        _reject('special inode flags cannot be preserved')


def read_acl(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not os.path.samestat(info, os.lstat(path)):
            _reject('file changed during permission inspection')
        return read_fd_acl(fd)
    finally:
        os.close(fd)


def read_fd_acl(fd):
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_mode & (stat.S_ISUID | stat.S_ISGID | stat.S_ISVTX):
        _reject('only ordinary permission bits can be preserved')
    _check_flags(fd)
    require_no_special_xattrs(fd)
    return empty_acl()


def has_entries(value):
    return value != empty_acl()


def set_fd_acl(fd, value):
    # Never strip inherited grants. Abort while the staged file is empty.
    if has_entries(value) or read_fd_acl(fd) != value:
        _reject('cannot apply or verify extended permissions')
