"""Discover the visible month keys for one ledger, including corrected source dates."""
from pathlib import Path
import re
from core import read_context
from core.adapters.source_overlay import active
from core.contracts.request_memo import cached
from core.contracts.period import MONTH_KEY_RE as MONTH_RE



def recorded_months(root):
    """工作区里出现过的月份（升序）：账单目录 ∪ 月账本 ∪ 报表目录 ∪ 审核队列。"""
    root = Path(root)
    found = set()
    for d in (root / "imports", root / "reports", root / "archives"):
        if read_context.path_kind(d) == "directory":
            found |= {p.name for p in read_context.directory_members(d)
                      if MONTH_RE.fullmatch(p.name) and read_context.path_kind(p) == "directory"}
    ld = root / "ledger"
    if read_context.path_kind(ld) == "directory":
        for ydir in read_context.directory_members(ld):
            if re.fullmatch(r"\d{4}", ydir.name) and read_context.path_kind(ydir) == "directory":
                found |= {f"{ydir.name}-{f.stem}" for f in read_context.directory_members(ydir)
                          if f.match("*.bean") and re.fullmatch(r"\d{2}", f.stem)}
    rv = root / "review"
    if read_context.path_kind(rv) == "directory":
        found |= {f.stem for f in read_context.directory_members(rv)
                  if f.match("*.yaml") and MONTH_RE.fullmatch(f.stem)}
    for directory in ("account-reconciliation", "statement-methods"):
        folder = root / "config" / directory
        if read_context.path_kind(folder) == "directory":
            found |= {p.stem for p in read_context.directory_members(folder)
                      if p.suffix == ".json" and MONTH_RE.fullmatch(p.stem)
                      and read_context.path_kind(p) == "file"}
    return found


def first_reporting_month(root):
    """Read the period anchor from a completed initialization."""
    from core.adapters.initialization_state import COMPLETE, read_record

    document = read_record(root, COMPLETE, {})
    return document.get("start_month") if document else None


@cached('known-months', copy=True)
def known_months(root):
    found = recorded_months(root)
    found.update(row['effective_values']['date'][:7] for row in active(root))
    return sorted(found)
