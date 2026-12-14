"""Shared physical month evidence. No monthly-state or eligibility coordinator.

Read snapshots belong only to request_memo.scope; has_issued remains a fresh
writer predicate. Operational locks/publication leases are never cached here.
"""
from datetime import date
import hashlib
from pathlib import Path

from core.adapters.monthly_records import (
    CLOSE_SENTINELS, LEDGER_DIGEST, MAIN_DIGEST, MONTH, POLICY_DIGEST, PRICES_DIGEST,
    WORKBOOK_PREFIXES, _children, _collect, _exists, _in_main, _is_dir,
    _is_file, _issued, _month_file, _physical_root, _read_text, _reports_ready,
    _revision, _storage, _validated_read, calendar_period, has_issued,
)


from core.contracts import request_memo
from core.contracts.month_files import (
    EXTRACT_TRAILER_HEAD, INCLUDE_MONTH_RE as _INCLUDE_MONTH_RE,
    auto_block_filled as _block_filled, included_month, measurement_start,
)
from core.application.ports.month_read_files import MonthFileFacts
from core.adapters.issuance_records import formal_archive, is_closed, issuance_status
from core.adapters.extract_sections import _EXTRACT_D_RE, _INPUT_LINE_RE, _INPUTS_RE, read_extract_trailer


from core.contracts.errors import PeriodError


def _mtime(p):
    if not _exists(p):return 0
    current=_revision(p)
    if current.kind=='missing':raise FileNotFoundError(2,'No such file or directory',str(p))
    return dict(current.metadata)['mtime_ns']

@_validated_read
def _imports_files(root, month):
    d = root / "imports" / month
    if not _is_dir(d):
        return []
    # API 凭据 yaml 是「激活开关」，不算用户上传的账单资料
    return sorted(f.name for f in _children(d)
                  if _is_file(f) and f.suffix.lower() != ".yaml")


@_validated_read
def _newest_report(rdir):
    """该月交付件目录里最新那份文件的 mtime（stale 判定的基准时刻）。

    从前只看 `*.xlsx`——xlsx 停止自动生成之后那个 max() 恒为 0，
    「账本已变动」就会在每个新结的月上永久亮着。改成看**整个目录**：
    口径/内容摘要、附注 yaml、审核队列归档都是结账那一刻落盘的，
    取全目录最大值就是「上次出表是什么时候」，比原先只认 xlsx 更准。
    """
    return max((_mtime(f) for f in _children(rdir) if _is_file(f)), default=0)


@_validated_read
def is_block_filled(root, month):
    """该月的 auto-import 块是否已并账写入（块内有实内容）。

    「已并账」的判据是块内真有内容——演示工作区预置**空**自动块
    （main.bean 的 include 需要文件存在），空块只是接缝，不是并账痕迹。

    从 `month_state()` 抽出，供 `core/queue_api.py` 的 overrides 待生效
    摘要复用同一份判据（坑 116 同族口径，不许两处各写一份）。
    """
    root = Path(root)
    mf = _month_file(root, month)
    return _block_filled(_read_text(mf), month) if _exists(mf) else False


def read_files(root, month, as_of=None):
    with request_memo.capture() as root_observations:root = _physical_root(root)
    period = calendar_period(month, as_of)
    today = period["today"]
    def collect():
        mf = _month_file(root, month)
        exists = _exists(mf)
        text = _read_text(mf) if exists else ""
        marker = f";; >>> auto-import {month}" in text
        issue = issuance_status(root, month, today)
        return MonthFileFacts(root, month, today, tuple(_imports_files(root, month)),
            _is_file(root/"ledger"/f"extracted-{month}.bean"),
            _exists(root/"review"/f"{month}.yaml"), exists, marker,
            _block_filled(text, month),
            bool(text.strip()) and not marker,
            issue.reports_ready, issue.issued, issue.closed, issue.formal, issue.early)
    return request_memo.memo("month-files", (str(root), month, today),
        lambda:_collect('month-files',collect,root_observations), copy=True)


def main_digest(root, month):
    ""
























    p = Path(root) / "main.bean"
    try:
        text = p.read_text(encoding="utf-8")
    except OSError:
        return ""
    kept = []
    for raw in text.splitlines():
        line = raw.rstrip()
        s = line.strip()
        if not s or s.startswith(";"):
            continue
        # A verified new measurement link starts after all existing editions.
        # Its earlier content, if later modified, remains covered by ledger_digest.
        m = included_month(s) or measurement_start(s)
        if m and m > str(month):
            continue
        kept.append(line)
    return hashlib.sha256(
        "\n".join(kept).encode("utf-8")).hexdigest()[:16]
