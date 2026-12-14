"""Persisted run records and physical task ownership. No financial workflows."""
import json
import os
from pathlib import Path
import threading
import time

from core.adapters import root_lock
from core.adapters.json_files import atomic_bytes
from core.contracts.errors import Busy


WINDOWS = os.name == "nt"
_meta_lock = threading.Lock()


def runs_dir(root):
    return Path(root) / "runs"


def log_path(root, run_id):
    return runs_dir(root) / f"{run_id}.log"


def meta_path(root, run_id):
    return runs_dir(root) / f"{run_id}.json"


def lock_path(root):
    return runs_dir(root) / ".lock"


def pid_alive(pid):
    """跨平台判进程是否存活。

    **不能用 os.kill(pid, 0)**：Windows 上 os.kill 对除 CTRL_C_EVENT/
    CTRL_BREAK_EVENT 之外的任何信号值都调 TerminateProcess——探活会变成杀进程。
    """
    if not WINDOWS:
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True

    import ctypes
    from ctypes import wintypes

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    k32 = ctypes.windll.kernel32
    # `windll.kernel32` 是**进程级单例**，argtypes 一处声明处处生效——所以
    # 凡在本模块里用到的句柄型函数都要声明齐（见 `_win_terminate` 同一段）。
    # 只声明一半更糟：OpenProcess 声明了 restype=HANDLE（返回大整数）而
    # GetExitCodeProcess 没声明（按 32 位 c_int 收），句柄一大就 ArgumentError。
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.GetExitCodeProcess.restype = wintypes.BOOL
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE,
                                       ctypes.POINTER(wintypes.DWORD)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return False
    try:
        code = wintypes.DWORD()
        if k32.GetExitCodeProcess(h, ctypes.byref(code)):
            return code.value == STILL_ACTIVE
        return True
    finally:
        k32.CloseHandle(h)


def read_lock(root):
    p = lock_path(root)
    if not p.exists():
        return None
    try:
        value = json.loads(p.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else None
    except (ValueError, OSError):
        return None


def task_running(root, held):
    """锁记录的那个任务是否**真的**还在跑。

    `_watch` 的顺序是「落 meta(running=False) → … → release()」，两步之间
    锁还在、持锁进程（web 或 pytest）也还活着，但子进程其实已经退出
    （`proc.wait()` 已返回）。只看锁的话，刚跑完就起下一阶段会被拒——
    产品上就是「提取刚完成、点并账说有任务在跑」。

    meta 读不出来时保守当作在跑：宁可多等一下，也不能把一个真在跑的
    任务的锁抢掉（那会让两个 close_month 同时改账本）。
    """
    rid = held.get("run_id")
    if not rid:
        return held.get('owner') == 'cli'
    meta = read_meta(root, rid)
    return not isinstance(meta, dict) or meta.get("run_id") != rid or bool(meta.get("running"))


def lease_is_live(root, held):
    pid = held.get('pid') if held else None
    return type(pid) is int and pid > 0 and pid_alive(pid) and task_running(root, held)


def owns_lease(root, held):
    """A run ID alone does not own the active lease of a physical root."""
    if not held or not held.get('nonce') or held['nonce'] != os.environ.get('LEDGER_WRITE_LEASE'):
        return False
    if held.get('root_scope') != os.path.normcase(str(Path(root).resolve())):
        return False
    run_id = os.environ.get('LEDGER_RUN_ID')
    if held.get('owner') == 'web':
        matches = bool(run_id and run_id == held.get('run_id'))
    else:
        matches = held.get('owner') == 'cli' and not run_id
    return matches and lease_is_live(root, held)


def acquire(root,info):
    if not root_lock.is_held(os.path.normcase(str(Path(root).resolve()))):
        raise RuntimeError('Run reservation requires the owned workspace lock')
    runs_dir(root).mkdir(parents=True, exist_ok=True)
    p = lock_path(root)
    require_idle(root)
    import secrets
    payload = dict(info, pid=os.getpid(), at=time.time(),nonce=secrets.token_hex(24),
                   root_scope=os.path.normcase(str(Path(root).resolve())))
    atomic_bytes(p, json.dumps(payload, ensure_ascii=False).encode())
    return payload


def require_idle(root):
    held = read_lock(root)
    if lease_is_live(root, held):
        raise Busy(held)


def release(root):
    try:
        lock_path(root).unlink()
    except OSError:
        pass


def write_meta(root, meta):
    atomic_bytes(meta_path(root, meta["run_id"]), json.dumps(meta, ensure_ascii=False).encode())


def merge_meta(root, run_id, **fields):
    ""














    with _meta_lock:
        meta = read_meta(root, run_id) or {"run_id": run_id}
        meta.update(fields)
        write_meta(root, meta)
        return dict(meta)


def read_meta(root, run_id):
    p = meta_path(root, run_id)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None


def process_birth(pid):
    """Optional OS creation identity, so an unrelated reused pid is not a worker."""
    if os.name=='nt':
        import ctypes
        from ctypes import wintypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
        kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.GetProcessTimes.argtypes=[wintypes.HANDLE,*([ctypes.POINTER(wintypes.FILETIME)]*4)]
        kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        handle=kernel.OpenProcess(0x1000,False,int(pid))
        if not handle:return None
        try:
            values=[wintypes.FILETIME() for _ in range(4)]
            if not kernel.GetProcessTimes(handle,*(ctypes.byref(v) for v in values)):return None
            return str((values[0].dwHighDateTime<<32)|values[0].dwLowDateTime)
        finally:kernel.CloseHandle(handle)
    path=Path('/proc')/str(pid)/'stat'
    try:return path.read_text().rpartition(') ')[2].split()[19]
    except (OSError,IndexError):return None


def finish_matching_lock(root, run_id, *, returncode=None):
    """Settle metadata and release only the run named by the owned lease."""
    held = read_lock(root)
    if not run_id or not held or held.get('run_id') != run_id:
        return
    meta = read_meta(root,run_id) or {}
    if meta.get('running'):
        merge_meta(root,run_id,running=False,
                   exit_code=returncode if returncode is not None else meta.get('exit_code'))
    release(root)



def identity_alive(identity):
    pid=identity.get('worker_pid')
    if not pid or not pid_alive(pid):return False
    expected=identity.get('worker_started');actual=process_birth(pid)
    return not expected or not actual or expected==actual


def live_record(root):
    held = read_lock(root)
    if not held or not held.get('run_id'):
        return None
    if held.get('pid') and not pid_alive(held['pid']):
        return None
    record = read_meta(root, held['run_id'])
    if (not isinstance(record, dict) or record.get('run_id') != held['run_id']
            or not record.get('running')):
        return None
    return record
