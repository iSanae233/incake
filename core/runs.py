""









































import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from core.adapters import root_lock, run_records
from core.adapters.root_binding import FileRootBinding
from core.contracts.execution_context import ContextRequired
from core.adapters import monthly_protection
from core.adapters.run_queries import active, history, read_meta, tail
from core.contracts.run_logging import LOG_DEBUG_PREFIX, debug_lines
from core.adapters.run_records import (
    Busy, acquire as _acquire, identity_alive, lease_is_live, lock_path, log_path,
    merge_meta as _merge_meta, meta_path, owns_lease, pid_alive as _pid_alive,
    process_birth as _process_birth, read_lock, read_meta as _read_meta,
    release, require_idle, runs_dir, task_running as _lock_task_running,
    write_meta as _write_meta,
)

WINDOWS = os.name == "nt"

from core.contracts.run_stages import CANCELLABLE, CORRECTION_STAGES, STAGES

_MONTH_RE = re.compile(r"[0-9]{4}-[0-9]{2}")

# Flask 以 threaded=True 跑（每请求一线程），故模块级注册表必须加锁。
# 前提：webapp.py 的 debug=False ⇒ use_reloader=False ⇒ 进程内只有一份。
_procs_lock = threading.Lock()
_procs = {}          # run_id -> Popen

# meta 的读-改-写锁（见 _merge_meta）：cancel() 与 _watch() 写同一份 json
# 的不同字段，不串行化就会互相顶掉。



# ── 路径 ────────────────────────────────────────────────────────
# 首参一律 root（产物根）。scripts_root（脚本根）是独立参数：测试要把
# runs/ 放进 tmp_path，同时让命令指向真仓库——两者复用一个常量就没法沙箱化。


# ── 进程存活判定 ────────────────────────────────────────────────




















def _win_tree_pids(pid):
    """枚举以 pid 为根的整棵进程树，**深者在前、树根在末尾**。

    快照一次拿全表再按 ppid 连边：必须在树根**仍存活**时快照，根一死
    ppid 链就断了（这正是模块文档串里「顺序不能反」的那一条）。
    """
    import ctypes
    from ctypes import wintypes

    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),   # ULONG_PTR
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_char * 260),
        ]

    # restype/argtypes 必须显式声明：ctypes 默认把返回值与整数实参当
    # `c_int`（32 位），64 位下会把 HANDLE 截断成另一个句柄值。
    k32 = ctypes.windll.kernel32
    lp_entry = ctypes.POINTER(PROCESSENTRY32)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    for fn in (k32.Process32First, k32.Process32Next):
        fn.restype = wintypes.BOOL
        fn.argtypes = [wintypes.HANDLE, lp_entry]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]

    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return [int(pid)]          # 快照拿不到就至少杀树根

    children = {}
    try:
        e = PROCESSENTRY32()
        e.dwSize = ctypes.sizeof(PROCESSENTRY32)
        ok = k32.Process32First(snap, ctypes.byref(e))
        while ok:
            children.setdefault(int(e.th32ParentProcessID), []).append(
                int(e.th32ProcessID))
            ok = k32.Process32Next(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)

    order, queue, seen = [], [int(pid)], {int(pid)}
    while queue:
        cur = queue.pop(0)
        order.append(cur)
        for kid in children.get(cur, ()):
            if kid not in seen:
                seen.add(kid)
                queue.append(kid)
    order.reverse()                # BFS 逆序 = 深者在前、树根最后
    return order


def _win_terminate(pid, exit_code=1):
    """TerminateProcess 一个 pid；已经死了/没权限都返回 False（不抛）。"""
    import ctypes
    from ctypes import wintypes

    PROCESS_TERMINATE = 0x0001
    k32 = ctypes.windll.kernel32
    # 同 `_win_tree_pids`：句柄相关的 restype/argtypes 一律显式声明。
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.TerminateProcess.restype = wintypes.BOOL
    k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]

    h = k32.OpenProcess(PROCESS_TERMINATE, False, int(pid))
    if not h:
        return False
    try:
        return bool(k32.TerminateProcess(h, exit_code))
    finally:
        k32.CloseHandle(h)


def kill_tree(pid):
    """杀掉以 pid 为根的整棵进程树，返回**真的被终止掉**的 pid 列表。

    Windows：Toolhelp 快照枚举 + TerminateProcess（见本节顶部的注释，
    等价于 `taskkill /F /T /PID` 但不外调、不走 RPC、不会挂住调用线程）。
    POSIX：`killpg`——子进程由 `start()` 以 `start_new_session=True` 起，
    自成一个进程组，整组杀等价于整树杀。

    返回值是空列表 ≠ 出错：树可能已经自然结束了。调用方要判「死没死」
    用 `_pid_alive` 或 `Popen.wait`，不要看这个列表的长度。
    """
    pid = int(pid)
    if not WINDOWS:
        import signal
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
            return [pid]
        except (ProcessLookupError, PermissionError):
            try:
                os.kill(pid, signal.SIGKILL)
                return [pid]
            except (ProcessLookupError, PermissionError):
                return []
    if pid <= 4:
        # 0 = Idle、4 = System。它们的「子进程」是半个系统，绝不能当树根。
        raise ValueError(f"拒绝以系统进程为树根整树杀：pid={pid}")
    return [p for p in _win_tree_pids(pid) if _win_terminate(p)]


# ── 工作区级单槽位锁 ────────────────────────────────────────────
# 一个账本同时只能有一个结账在跑：apply/close 期间多处在用非原子
# write_text 重写 main.bean 要解析的文件，并发会交错损坏账本。


def acquire(root, info):
    """取锁；已被活着的进程持有**且任务确实在跑**则抛 Busy。

    持有者已死、或任务已结束（锁尚未回收）都可夺锁。
    """
    from core.composition.publication import guard as correction_guard
    with root_lock.locked_workspace(root):
        stage, month = info.get('stage'), info.get('month')
        if stage in STAGES and stage not in CORRECTION_STAGES and isinstance(month, str) and _MONTH_RE.fullmatch(month):
            correction_guard.require_monthly(root, month, stage)
        else:
            correction_guard.require(root, write=True)
        return run_records.acquire(root, info)


# ── 启动 ────────────────────────────────────────────────────────


def start(root, month, stage, *, scripts_root=None, python_exe=None, cmd=None, scope=None,
          before_finished=None, after_finished=None):
    """起一个结账任务，返回 meta。

    cmd  测试注入用：整条命令行（list）。生产路径不传。
    """
    root = Path(root)
    if not _MONTH_RE.fullmatch(str(month)):
        raise ValueError(f"月份格式应为 YYYY-MM: {month}")
    if stage not in STAGES:
        raise ValueError(f"阶段应为 {'/'.join(STAGES)} 之一: {stage}")
    if stage in CORRECTION_STAGES and cmd is None:
        raise ValueError('更正任务只能由更正草稿及其有效票据启动')
    if scope is not None and (stage not in ("extract", "all") or cmd is not None):
        raise ValueError("来源范围只用于识别任务")
    if scripts_root is None and cmd is None:
        raise ContextRequired('Explicit code root required for a monthly worker')
    roots = FileRootBinding()
    root = roots.fresh_root(root).path
    # Compatibility for callers that provide the complete external command
    # without code discovery. Production script launches bind a code root.
    scripts_root = roots.fresh_root(scripts_root).path if scripts_root is not None else root
    run_id = f"{month}-{stage}-{time.time_ns()}"

    if cmd is None:
        exe = python_exe or _venv_python(scripts_root)


        cmd = [str(exe), str(scripts_root / "scripts" / "close_month.py"),
               str(month), stage]
        if scope is not None:
            cmd.extend(("--sources-json", json.dumps(scope)))

    with root_lock.locked_workspace(root):
        monthly_protection.require_stage(root, month, stage)
        held = acquire(root, {"run_id": run_id, "month": month, "stage": stage,
                              "owner": "web"})

    runs_dir(root).mkdir(parents=True, exist_ok=True)
    try:
        # 封顶在**起新任务之前**做，给这一份腾出位置：之后该月正好 keep 份
        prune(root, month, keep=RUNS_KEEP_PER_MONTH - 1)
    except Exception:                              # noqa: BLE001
        pass                                       # 清理不是闸：锁已拿到，不许因它卡死

    meta = {
        "run_id": run_id, "month": month, "stage": stage,
        "cmd": [str(c) for c in cmd], "started": time.time(),
        "finished": None, "exit_code": None, "running": True,
        "cancelled": False, "cancellable": stage in CANCELLABLE,
    }
    run_records.write_meta(root, meta)

    # 无缓冲二进制句柄直接交给子进程；stderr 合流，stdin 接 DEVNULL
    # （全仓零交互输入；未来误引入 prompt 会立刻失败而不是静默挂死）
    logf = open(log_path(root, run_id), "wb", buffering=0)
    kwargs = {}
    if WINDOWS:
        # 取消路径要整树杀，进程组是前提
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        # POSIX 同理：不建新会话的话 getpgid 拿到的是**服务进程自己**的
        # 进程组，killpg 会把服务器一起杀掉
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(
            cmd, cwd=str(scripts_root), stdout=logf,
            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            # LEDGER_RUN_ID 告诉子进程「锁已由父进程持有，别再抢」；
            # LEDGER_ROOT 把工作区传给整条脚本链（close_month 及其孙进程）
            # ——每个账本独立结账靠的就是它（坑 35 的正解）
            env=dict(os.environ, PYTHONUTF8="1", PYTHONUNBUFFERED="1",
                     LEDGER_RUN_ID=run_id, LEDGER_ROOT=str(root),
                     LEDGER_WRITE_LEASE=held['nonce']),
            **kwargs,
        )
    except BaseException:
        logf.close()
        release(root)
        meta.update(running=False, exit_code=-1, finished=time.time())
        run_records.write_meta(root, meta)
        raise

    with _procs_lock:
        _procs[run_id] = proc

    try:
        if stage in CORRECTION_STAGES:
            run_records.merge_meta(root,run_id,pid=proc.pid,worker_started=run_records.process_birth(proc.pid),worker_ready=True)
    finally:
        # Even failed durable readiness registration owns a launched process.
        # It must still be reaped and release its run lease after failing closed.
        threading.Thread(target=_watch, args=(root, run_id, proc, logf, before_finished, after_finished),
                         daemon=True).start()
    return {**meta, "extract_outcome": None, "source_results": []}


def _venv_python(scripts_root):
    """优先用仓库自带 .venv 的解释器（依赖全 pin 在那儿）。"""
    cand = Path(scripts_root) / ".venv" / (
        "Scripts/python.exe" if WINDOWS else "bin/python")
    if cand.exists():
        return cand
    import sys as _sys
    return _sys.executable


def _watch(root, run_id, proc, logf, before_finished=None, after_finished=None):
    """等子进程结束 → 落 meta、关句柄、放锁。"""
    try:
        rc = proc.wait()
    finally:
        try:
            logf.close()
        except OSError:
            pass
        if before_finished is not None:
            before_finished(root)
        try:
            # _merge_meta 而不是裸 read+write：`cancel()` 正在并发往同一份
            # meta 写 `cancelled`，两个 read-modify-write 会互相顶掉。
            run_records.merge_meta(root, run_id, running=False,
                        exit_code=proc.returncode, finished=time.time())
        except OSError:
            pass
        with _procs_lock:
            _procs.pop(run_id, None)
        metadata=read_meta(root,run_id) or {}
        if after_finished is not None:
            try:
                after_finished(root, run_id, proc.returncode, metadata.get('cancelled', False))
            except Exception as exc:
                # Durable lease/pending remains for explicit user recovery;
                # do not turn a failed recovery into a successful financial job.
                run_records.merge_meta(root,run_id,correction_recovery_error=type(exc).__name__)
        with root_lock.locked_workspace(root):
            held = read_lock(root)
            if held and held.get("run_id") == run_id:
                release(root)
    return rc


# ── 查询 ────────────────────────────────────────────────────────



def child_identity(run_id):
    with _procs_lock:process=_procs.get(run_id)
    return dict(worker_pid=process.pid,worker_started=run_records.process_birth(process.pid)) if process else {}








RUNS_KEEP_PER_MONTH = 20


def prune(root, month, keep=RUNS_KEEP_PER_MONTH):
    """把该月**已结束**的任务记录删到只剩最近 `keep` 份；返回删掉的 run_id。

    在跑的任务（meta `running`，或锁里登记的那一个）一律不碰。删不掉（被
    别的进程占着）就跳过——下一次起任务再删。
    """
    root = Path(root)
    d = runs_dir(root)
    if not d.is_dir():
        return []
    held = (read_lock(root) or {}).get("run_id")
    metas = []
    for f in d.glob("*.json"):
        m = read_meta(root, f.stem)
        if m and m.get("month") == month:
            metas.append(m)
    metas.sort(key=lambda m: m.get("started") or 0, reverse=True)
    out = []
    for m in metas[keep:]:
        rid = m.get("run_id")
        if not rid or m.get("running") or rid == held:
            continue
        try:
            log_path(root, rid).unlink(missing_ok=True)
            (d / f"{rid}.sources.json").unlink(missing_ok=True)
            meta_path(root, rid).unlink(missing_ok=True)
        except OSError:
            continue
        out.append(rid)
    return out

# ── 取消 ────────────────────────────────────────────────────────

from core.contracts.errors import NotCancellable


def cancel(root, run_id, timeout=10):
    """整树杀掉一个任务。仅 extract / close 允许。

    顺序不可颠倒：必须在**树根仍存活**时整树杀（`kill_tree` 先快照 ppid
    链再逐个终止）——根一死 ppid 链就断了，孙进程（import.py /
    fetch_prices.py / export_*.py）会永久成孤儿并继续往账本写盘。

    整树杀是**进程内**的（不外调 `taskkill.exe`）：这条路径挂在一个外部
    exe 上时，taskkill 的 RPC 不通就会把请求线程挂住一分钟再返回失败，
    而树一个都没死、meta 里 `cancelled` 却已经写成 true。详见 `kill_tree`。
    """
    root = Path(root)
    meta = read_meta(root, run_id)
    if not meta:
        raise KeyError(run_id)
    if not meta.get("running"):
        return meta
    if meta.get("stage") not in CANCELLABLE:
        raise NotCancellable(
            f"{meta.get('stage')} 阶段不可取消：它会分多步重写月文件、"
            "main.bean、rules.yaml 与 durables.yaml，中途中断需整组回滚才安全。"
        )

    with _procs_lock:
        proc = _procs.get(run_id)
    if proc is None:
        return meta






    meta = run_records.merge_meta(root, run_id, cancelled=True)

    kill_tree(proc.pid)

    try:
        proc.wait(timeout=timeout)      # 整树杀之后才等，管道此时才会 EOF
    except subprocess.TimeoutExpired:
        proc.kill()

    # 回最新一份：`_watch` 此时通常已经把 running/exit_code 落好了。
    # 这里**不再写**——写就要带上自己手里那份的 running，会把 _watch 刚
    # 写的 running=False 顶回 true。
    return read_meta(root, run_id) or meta
