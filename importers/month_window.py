""


































import json
from core.domain.source_diagnostics import window_notice as notice
import os
import sys
from datetime import date
from pathlib import Path

from core.journal.core import data

# 本层口径的版本号（约定同 importers/__init__.py：口径变了就 +1）。不进
# `import.py` 的渠道版本表——它是注册表层的一道筛，不属于任何一个渠道；
# 提取留档头里单列一行记它（只在真的筛掉了东西时）。
from core.contracts.source_formats import WINDOWED, window
from core.contracts.importer_versions import IMPORTER_VERSIONS

VERSION = IMPORTER_VERSIONS["month_window"]

# 用户自选区间导出、可能多月合并的账单渠道（+ 自然月结单 za/za_invest，
# 见模块文档串）。`hsbc` 故意不在其中。


REPORT_ENV = "LEDGER_WINDOW_REPORT"

# 本进程里每份文件的筛选结果：{文件名: {...}}。识别复核（同进程）直接读。
STATS = {}


def split(entries, month):
    """`(保留, 筛掉)`，两边都保持原顺序。"""
    start, nxt = window(month)
    kept, dropped = [], []
    for e in entries:
        d = getattr(e, "date", None)
        if isinstance(e, data.Transaction):
            ok = start <= d < nxt
        elif isinstance(e, (data.Balance, data.Price)):
            ok = start <= d <= nxt
        else:
            ok = True
        (kept if ok else dropped).append(e)
    return kept, dropped


def summarize(name, month, kept, dropped):
    """一份文件的筛选结论（JSON 友好，不含金额/商户——只有条数与月份）。"""
    txn_months = {}
    other = 0
    for e in dropped:
        if isinstance(e, data.Transaction):
            k = e.date.strftime("%Y-%m")
            txn_months[k] = txn_months.get(k, 0) + 1
        else:
            other += 1
    return {
        "name": name,
        "month": month,
        "kept_txns": sum(isinstance(e, data.Transaction) for e in kept),
        "other_month_txns": sum(txn_months.values()),
        "other_month_by_month": dict(sorted(txn_months.items())),
        "other_month_records": other,
    }


def _file_name(arg):
    return Path(getattr(arg, "name", arg) or "").name


class MonthWindow:
    """Target month and diagnostics owned by one importer operation."""

    def __init__(self, month, report_path=None, *, stats=None):
        self.month = month
        self.report_path = report_path
        self.stats = {} if stats is None else stats

    def _write_report(self):
        if not self.report_path:
            return
        try:
            Path(self.report_path).write_text(json.dumps(
                {"version": VERSION, "files": list(self.stats.values())},
                ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            print(f"[月窗口] 筛选报告写不进去（不影响提取）：{exc}", file=sys.stderr)

    def filter(self, entries, filepath, *, source="statement"):
        if not self.month or not entries:
            return entries
        kept, dropped = split(entries, self.month)
        name = _file_name(filepath)
        stats = summarize(name, self.month, kept, dropped)
        if source == "api":
            stats["source"] = source
        self.stats[name] = stats
        if msg := notice(stats):
            print(f"[月窗口] {name}：{msg}", file=sys.stderr)
            self._write_report()
        return kept

    def wrap(self, importer):
        return _wrap(importer, self.filter)


def filter_entries(entries, filepath, *, source="statement"):
    """Compatibility for standalone importer helpers using CLI environment."""
    legacy = MonthWindow(os.environ.get("LEDGER_MONTH"), os.environ.get(REPORT_ENV), stats=STATS)
    return legacy.filter(entries, filepath, source=source)


def wrap(importer):
    """Compatibility for direct standalone calls; assembled runs use MonthWindow.wrap."""
    return _wrap(importer, filter_entries)


def _wrap(importer, filter_month):
    if getattr(importer, "_month_window_wrapped", False):
        return importer
    inner = importer.extract

    def extract(filepath, *args, **kwargs):
        return filter_month(inner(filepath, *args, **kwargs), filepath)

    importer.extract = extract
    importer._month_window_wrapped = True
    importer._month_window_inner = inner
    return importer
