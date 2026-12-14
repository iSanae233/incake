"""Read public task status and log slices without starting or repairing a run."""
import codecs
import json
from pathlib import Path

from core.adapters import run_records
from core.adapters.run_records import log_path, pid_alive as _pid_alive, read_lock, runs_dir
from core.contracts.operation_paths import SOURCE_PUBLISHING, source_result_path


def read_meta(root, run_id):
    meta = run_records.read_meta(root, run_id)
    if not isinstance(meta, dict) or meta.get("run_id") != run_id:
        return None
    result = {}
    if meta.get("stage") in ("extract", "all"):
        if not (Path(root) / SOURCE_PUBLISHING).exists():
            orphaned = False
            if meta.get("running") and "--sources-json" in meta.get("cmd", ()):
                held = read_lock(root) or {}
                orphaned = (held.get("run_id") != run_id or not held.get("pid")
                            or not _pid_alive(held["pid"]))
            if orphaned or not meta.get("running"):
                result_path = source_result_path(root, run_id)
                try:
                    value = json.loads(result_path.read_text(encoding="utf-8"))
                    if isinstance(value, dict):
                        result = value
                except (ValueError, OSError):
                    pass
                if orphaned:
                    outcome = result.get("extract_outcome")
                    # A durable aggregate is the terminal fact for extract.
                    # An interrupted all cannot prove its later apply/close.
                    code = (0 if outcome in ("complete", "partial") else 1) if outcome and meta["stage"] == "extract" else -1
                    meta = {**meta, "running": False, "cancellable": False, "exit_code": code}

    public = {key:value for key,value in meta.items() if key not in ("pid", "worker_started", "worker_ready")}
    return {**public, "extract_outcome": result.get("extract_outcome"),
            "source_results": result.get("source_results", [])}


def active(root):
    """当前在跑的任务 meta；无则 None。"""
    held = read_lock(root)
    if not held or not held.get("run_id"):
        return None
    if held.get("pid") and not _pid_alive(held["pid"]):
        return None
    meta = read_meta(root, held["run_id"])
    # **meta 优先于锁**：_watch 是「先落 meta 再放锁」，两步之间有个窗口，
    # 窗口里子进程其实已经退出（proc.wait() 已返回）。只看锁的话，刚跑完的
    # 瞬间会把结束的任务报成在跑——界面横幅赖着不走是小事，写入类接口
    # （上传、改队列）会据此拒服务，用户刚跑完提取想补传结单就吃 409。
    if meta and not meta.get("running"):
        return None
    return meta




def history(root, month=None, limit=20):
    d = runs_dir(root)
    if not d.is_dir():
        return []
    metas = []
    for f in d.glob("*.json"):
        m = read_meta(root, f.stem)
        if m and (month is None or m.get("month") == month):
            metas.append(m)
    metas.sort(key=lambda m: m.get("started") or 0, reverse=True)
    return metas[:limit]


# ── 日志增量读取 ────────────────────────────────────────────────

def tail(root, run_id, offset=0):
    """从字节偏移 offset 起读日志增量。

    返回 {run_id, running, exit_code, offset, next_offset, text}。
    next_offset 只前进到**最后一个完整 UTF-8 字符**的边界——日志满屏中文，
    裸 decode 会在字符中间炸；用 errors='replace' 兜底则会把汉字永久毁成
    U+FFFD 且偏移继续漂。text 里的 CRLF 已在服务端归一成 LF。
    """
    root = Path(root)
    meta = read_meta(root, run_id) or {}
    base = {
        "run_id": run_id,
        "running": bool(meta.get("running")),
        "exit_code": meta.get("exit_code"),
        "cancelled": bool(meta.get("cancelled")),
        "extract_outcome": meta.get("extract_outcome"),
        "source_results": meta.get("source_results", []),
        "offset": offset,
    }
    p = log_path(root, run_id)
    if not p.exists():
        return {**base, "next_offset": 0, "text": ""}

    offset = max(0, int(offset))
    size = p.stat().st_size
    if offset > size:      # 日志被重建或截断
        offset = 0
        base["offset"] = 0
    with open(p, "rb") as f:
        f.seek(offset)
        chunk = f.read()

    # 脏 offset 防御：跳过开头的续字节（0b10xxxxxx）。增量解码器救不了
    # invalid start byte，必须先对齐到字符起点。
    skip = 0
    while skip < len(chunk) and (chunk[skip] & 0xC0) == 0x80:
        skip += 1
    body = chunk[skip:]

    dec = codecs.getincrementaldecoder("utf-8")()
    text = dec.decode(body, False)          # final=False：尾部残字节留到下轮
    pending = len(dec.getstate()[0])
    consumed = skip + len(body) - pending

    # 结尾孤立的 \r 悬挂到下一轮，否则会把 \r\n 劈成两半、多出一个空行
    if text.endswith("\r"):
        text = text[:-1]
        consumed -= 1
    text = text.replace("\r\n", "\n")

    return {**base, "next_offset": offset + consumed, "text": text}
