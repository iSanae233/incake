""


















from __future__ import annotations

import errno
import os
from pathlib import Path
import stat
import sys
import tempfile
import time

# Recovery imports the native metadata API directly. Selecting the plain
# single-file implementation here cannot enable the native apply protocol.
if sys.platform == 'linux':
    from core.adapters import linux_plain_metadata as metadata
else:
    from core.adapters import posix_file_metadata as metadata


class AtomicReplaceError(OSError):
    """I/O failure with a visibility result, not a rollback assertion.

    published=False: replace was not entered; this call left the target intact.
    published=None: replace raised; outcome is conservatively unknown (including
      wrappers/filesystems that fail after publishing). Re-read under caller lock.
    published=True: replace returned; later failure cannot mean 'nothing written'.
    stage identifies the failed operation; __cause__ preserves the original error.
    cleanup_error, if set, means temporary-file removal also failed.
    """

    def __init__(self, path, stage, published, cause):
        super().__init__(cause.errno or errno.EIO,
                         f'atomic replacement failed at {stage}: {cause}', str(path))
        self.stage = stage
        self.published = published
        self.original_error = cause
        self.cleanup_error = None
        if hasattr(cause, 'winerror'):
            self.winerror = cause.winerror


def replace_bytes(path, data: bytes, *, sharing_attempts=1, mode_policy='legacy-temp',
                  sync_directory=False):
    ""

















    if not isinstance(data, bytes):
        raise TypeError('data must be bytes')
    if type(sharing_attempts) is not int:
        raise TypeError('sharing_attempts must be an integer')
    if not 1 <= sharing_attempts <= 5:
        raise ValueError('sharing_attempts must be between 1 and 5')
    if not isinstance(mode_policy, str):
        raise TypeError('mode_policy must be a string')
    if mode_policy not in ('legacy-temp', 'preserve-posix'):
        raise ValueError('unknown mode_policy')
    if type(sync_directory) is not bool:
        raise TypeError('sync_directory must be a bool')
    if sync_directory and (os.name != 'posix' or not hasattr(os, 'O_DIRECTORY')):
        raise ValueError('sync_directory requires POSIX directory descriptors')
    raw_path = os.fspath(path)
    if not isinstance(raw_path, str):
        raise TypeError('path must be a text path')
    if not raw_path or '\x00' in raw_path:
        raise ValueError('path must be nonempty and contain no NUL')
    target = Path(raw_path)
    if not target.name or target.name in ('.', '..'):
        raise ValueError('path must name a file')
    if mode_policy == 'preserve-posix' and os.name != 'posix':
        raise ValueError('preserve-posix requires POSIX')

    stage, published = 'mkdir', False
    temporary, fd, directory_fd = None, None, None
    failure = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        stage = 'metadata'
        before, original_acl = None, None
        if mode_policy == 'preserve-posix':
            # Also validates platform/API availability for a new target.
            private_acl = metadata.empty_acl()
            try:
                before = target.lstat()
            except FileNotFoundError:
                pass
            if before is not None:
                if not stat.S_ISREG(before.st_mode):
                    raise OSError(errno.ENOTSUP, 'preserve-posix requires a regular file')
                if getattr(before, 'st_flags', 0):
                    raise OSError(errno.ENOTSUP, 'file flags preservation is unsupported')
                metadata.require_no_special_xattrs(target)
                original_acl = metadata.read_acl(target)
        stage = 'temp-create'
        fd, name = tempfile.mkstemp(prefix=target.name + '.', suffix='.part', dir=target.parent)
        temporary = Path(name)
        if mode_policy == 'preserve-posix':
            stage = 'metadata'
            staged = os.fstat(fd)
            if getattr(staged, 'st_flags', 0):
                raise OSError(errno.ENOTSUP, 'staged flags are unsupported')
            metadata.require_no_special_xattrs(temporary)
            if before is not None and (staged.st_uid, staged.st_gid) != (before.st_uid, before.st_gid):
                raise OSError(errno.ENOTSUP, 'owner/group preservation requires identical staged owner/group')
            if before is None and staged.st_uid != os.geteuid():
                raise OSError(errno.ENOTSUP, 'new file owner is not the effective creator')
            if before is None and metadata.has_entries(metadata.read_fd_acl(fd)):
                raise OSError(errno.ENOTSUP, 'new file inherits ACL entries; explicit caller policy required')
            # Empty temp may have inherited grants: remove BEFORE writing data.
            metadata.set_fd_acl(fd, private_acl)
        stage = 'open'
        stream = os.fdopen(fd, 'wb')
        fd = None  # stream now owns the descriptor
        with stream:
            stage = 'write'
            if stream.write(data) != len(data):
                raise OSError(errno.EIO, 'short staged write')
            stage = 'flush'
            stream.flush()
            stage = 'mode'
            if os.name == 'posix':
                os.fchmod(stream.fileno(), stat.S_IMODE(before.st_mode) if before else 0o600)
            if mode_policy == 'preserve-posix':
                stage = 'metadata-apply'
                metadata.set_fd_acl(stream.fileno(), original_acl if original_acl is not None else private_acl)
                final = os.fstat(stream.fileno())
                expected_mode = stat.S_IMODE(before.st_mode) if before else 0o600
                if (stat.S_IMODE(final.st_mode) != expected_mode
                        or (final.st_uid, final.st_gid) != (staged.st_uid, staged.st_gid)
                        or getattr(final, 'st_flags', 0)):
                    raise OSError(errno.ENOTSUP, 'staged mode/owner/group/flags verification failed')
            stage = 'file-sync'
            os.fsync(stream.fileno())
            stage = 'close'
        if sync_directory:
            stage = 'directory-open'
            directory_fd = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
        stage = 'replace'
        for attempt in range(sharing_attempts):
            try:
                published = None  # A raised replace must not imply no publication.
                os.replace(temporary, target)
                published = True
                break
            except PermissionError as exc:
                if (getattr(exc, 'winerror', None) not in (5, 32, 33)
                        or attempt + 1 == sharing_attempts or not temporary.exists()):
                    raise
                time.sleep(.01 * (attempt + 1))
        if sync_directory:
            stage = 'directory-sync'
            os.fsync(directory_fd)
            stage = 'directory-close'
            closing, directory_fd = directory_fd, None
            os.close(closing)
    except OSError as exc:
        failure = AtomicReplaceError(target, stage, published, exc)
        raise failure from exc
    finally:
        cleanup_error = None
        if directory_fd is not None:
            try:
                os.close(directory_fd)
            except OSError as exc:
                cleanup_error = exc
        if fd is not None:
            try:
                os.close(fd)
            except OSError as exc:
                cleanup_error = exc
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError as exc:
                cleanup_error = exc
        if cleanup_error is not None:
            if failure is not None:
                failure.cleanup_error = cleanup_error
                failure.add_note(f'temporary cleanup also failed: {cleanup_error}')
            else:
                raise AtomicReplaceError(target, 'cleanup', published, cleanup_error) from cleanup_error
