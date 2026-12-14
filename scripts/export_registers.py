"""Register workbook CLI and original programmatic entry points."""
import os
import sys
from pathlib import Path

from openpyxl import Workbook

CODE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_ROOT))
ROOT = Path(os.environ.get("LEDGER_ROOT") or CODE_ROOT)

from config import policy
from core import durables
from core.adapters.beancount_read import read_ledger
from core.application import register_reports
from core.composition.ledger_queries import queries as bound_queries
from scripts import register_sheets

_pct = register_reports.percent
_fmt_val = register_sheets._fmt_val


def _root(root):
    return ROOT if root is None else Path(root)


def _legacy_policy(root):
    if root is not None:
        return bound_queries.report_files.policy_files.pair(_root(root))
    try:
        return bound_queries.report_files.policy_files.pair(ROOT)
    except FileNotFoundError:
        return policy.load(), policy.load_changes()


def fixed_assets_sheet(ws, month, root=None):
    return register_sheets.fixed_assets_sheet(ws, register_reports.fixed_assets(_root(root), month, files=bound_queries.report_files))


def investments_sheet(ws, entries, month, cn, root=None):
    document, changes = _legacy_policy(root)
    return register_sheets.investments_sheet(
        ws, register_reports.investments(entries, cn, month, document=document, changes=changes))


def policy_lines(month, root=None):
    document, changes = _legacy_policy(root)
    return register_reports.policy_lines(month, document=document, changes=changes)


def policy_sheet(ws, month, root=None):
    return register_sheets.policy_sheet(ws, month, policy_lines(month, root))


def policy_changes_sheet(ws, month, root=None):
    return register_sheets.policy_changes_sheet(ws, month, register_reports.policy_changes(
        _root(root), month, files=bound_queries.report_files, facts=_legacy_policy(root)))


def append_sheets(wb, month, entries, root, suffix):
    return register_sheets.append_sheets(wb, register_reports.build(root, month, entries, files=bound_queries.report_files), suffix)


def write_month(root, month, suffix="", *, output_dir=None, entries=None):
    root = Path(root)
    outdir = root / "reports" / month if output_dir is None else Path(output_dir)
    outdir.mkdir(parents=True, exist_ok=True)
    if entries is None:
        entries, _ = read_ledger(root)
    document = register_reports.build(root, month, entries, files=bound_queries.report_files)
    wb = Workbook()
    wb.remove(wb.active)
    register_sheets.append_sheets(wb, document, "")

    path = outdir / f"台账与附注_{month}{suffix}.xlsx"
    wb.save(path)
    print("台账与附注工作簿已生成")
    from core.contracts.run_logging import debug_lines
    print(debug_lines(str(path)))


def main():
    month = sys.argv[1] if len(sys.argv) > 1 else "2026-07"
    suffix = sys.argv[2] if len(sys.argv) > 2 else ""
    write_month(ROOT, month, suffix, output_dir=ROOT / "exports" / month)


if __name__ == "__main__":
    main()
