"""Reentrant, cross-process ownership of one canonical local workspace directory."""
from contextlib import ExitStack, contextmanager
import hashlib
import math
import os
from pathlib import Path
import stat
import threading
import time

from core.contracts.errors import WalletError


class RootLockTimeout(TimeoutError):
    pass


class RootLockChanged(OSError):
    pass


_locks = {}
_locks_guard = threading.Lock()
_held = threading.local()
_fds = set()
_fds_guard = threading.Lock()


def _after_fork():
    # Only the parent may release its flock. Drop the child's inherited file
    # descriptions so it cannot retain the parent's ownership after it exits.
    global _locks, _locks_guard, _held, _fds, _fds_guard
    for handle in _fds:
        os.close(handle)
    _locks, _locks_guard, _held = {}, threading.Lock(), threading.local()
    _fds, _fds_guard = set(), threading.Lock()


def _before_fork():
    _fds_guard.acquire()


def _after_fork_in_parent():
    _fds_guard.release()


if hasattr(os, 'register_at_fork'):
    os.register_at_fork(before=_before_fork, after_in_parent=_after_fork_in_parent,
                        after_in_child=_after_fork)


def _identity(info):
    return info.st_dev, info.st_ino


def _same_directory(root, identity):
    try:
        info = root.stat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return stat.S_ISDIR(info.st_mode) and _identity(info) == identity


def _require_same_directory(root, identity):
    if not _same_directory(root, identity):
        raise RootLockChanged('Workspace directory changed while acquiring the lock')


def _remaining(deadline):
    return max(0, deadline - time.monotonic())


@contextmanager
def _directory_flock(root, deadline):
    import fcntl

    process = os.getpid()
    with _fds_guard:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        _fds.add(fd)
    acquired = False
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except BlockingIOError:
                remaining = _remaining(deadline)
                if not remaining:
                    raise RootLockTimeout from None
                time.sleep(min(.05, remaining))
        yield _identity(os.fstat(fd))
    finally:
        if os.getpid() == process:
            try:
                if acquired:
                    fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                with _fds_guard:
                    try:
                        os.close(fd)
                    finally:
                        _fds.remove(fd)


class _WindowsMutexes:
    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self.ctypes = ctypes
        self.handles = wintypes.HANDLE
        kernel = self.kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.CreateMutexW.restype = wintypes.HANDLE
        kernel.WaitForMultipleObjects.argtypes = [
            wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE), wintypes.BOOL, wintypes.DWORD]
        kernel.WaitForMultipleObjects.restype = wintypes.DWORD
        kernel.ReleaseMutex.argtypes = kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.ReleaseMutex.restype = kernel.CloseHandle.restype = wintypes.BOOL

    def error(self):
        return self.ctypes.WinError(self.ctypes.get_last_error())

    def create(self, name):
        handle = self.kernel.CreateMutexW(None, False, name)
        if not handle:
            raise self.error()
        return handle

    def wait_all(self, handles, milliseconds):
        raw = (self.handles * len(handles))(*handles)
        return self.kernel.WaitForMultipleObjects(len(handles), raw, True, milliseconds)

    def release(self, handle):
        if not self.kernel.ReleaseMutex(handle):
            raise self.error()

    def close(self, handle):
        if not self.kernel.CloseHandle(handle):
            raise self.error()


@contextmanager
def _windows_bridge(key, deadline):
    """Wait for BOTH old names together, without holding either while waiting."""
    api = _WindowsMutexes()
    digest = hashlib.sha256(key.encode()).hexdigest()
    handles = []
    with ExitStack() as cleanup:
        for kind in ('wallet', 'refund'):
            handle = api.create(f'Local\\ledger-{kind}-{digest}')
            handles.append(handle)
            cleanup.callback(api.close, handle)
        status = api.wait_all(handles, math.ceil(_remaining(deadline) * 1000))
        if status == 0x102:  # WAIT_TIMEOUT
            raise RootLockTimeout
        if status == 0xFFFFFFFF:  # WAIT_FAILED
            raise api.error()
        if not (0 <= status < len(handles) or 0x80 <= status < 0x80 + len(handles)):
            raise OSError(f'Unexpected Windows mutex wait result {status:#x}')
        # WAIT_ABANDONED also owns both mutexes. Workflow journals and fresh
        # admission remain responsible for checking the persistent state.
        for handle in handles:
            cleanup.callback(api.release, handle)
        yield


@contextmanager
def _system_lock(root, key, deadline):
    if os.name == 'nt':
        identity = _identity(root.stat())
        with _windows_bridge(key, deadline):
            yield identity
    else:
        with _directory_flock(root, deadline) as identity:
            yield identity


@contextmanager
def locked(root, *, timeout=10):
    """Acquire the OS lock and yield the exact canonical directory it owns."""
    process = os.getpid()
    deadline = time.monotonic() + timeout
    root = Path(root).resolve()
    key = os.path.normcase(str(root))
    with _locks_guard:
        thread_lock = _locks.setdefault(key, threading.RLock())
    if not thread_lock.acquire(timeout=_remaining(deadline)):
        raise RootLockTimeout
    try:
        owned = getattr(_held, 'roots', None)
        if owned is None:
            owned = _held.roots = {}
        if key in owned:
            _require_same_directory(root, owned[key])
            yield root
            return
        with _system_lock(root, key, deadline) as identity:
            _require_same_directory(root, identity)
            owned[key] = identity
            try:
                yield root
            finally:
                del owned[key]
    finally:
        if os.getpid() == process:
            thread_lock.release()


def is_held(physical_scope):
    """Prove current-thread ownership for the same directory at its canonical path."""
    if not isinstance(physical_scope, str):
        return False
    identity = getattr(_held, 'roots', {}).get(physical_scope)
    if identity is None:
        return False
    root = Path(physical_scope)
    return (os.path.normcase(str(root.resolve())) == physical_scope
            and _same_directory(root, identity))


@contextmanager
def locked_workspace(root):
    """Translate acquisition failures for the workspace mutation entries."""
    with ExitStack() as stack:
        try:
            physical = stack.enter_context(locked(root))
        except RootLockTimeout:
            raise WalletError('另一个账户操作尚未结束，请稍后重试', 'account_id', 409) from None
        except RootLockChanged:
            raise WalletError('账本目录在等待期间已变化，请重新打开账本', 'account_id', 409) from None
        yield physical
