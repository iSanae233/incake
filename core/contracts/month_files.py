"""Persisted names shared by month file readers and their publishing workflows."""
import re

MEASUREMENT_OUTPUTS = {
    "ledger/depreciation.bean": "depreciate.py",
    "ledger/fairvalue.bean": "fair_value.py",
    "ledger/fxreval.bean": "fx_reval.py",
}
_MEASUREMENT_INCLUDE = re.compile(
    r'include "(?:' + '|'.join(map(re.escape, MEASUREMENT_OUTPUTS))
    + r')" ; measurement-from ([0-9]{4}-(?:0[1-9]|1[0-2]))'
)


def measurement_start(line):
    match = _MEASUREMENT_INCLUDE.fullmatch(line)
    return match[1] if match else None


AUTO_MARK_IN = ";; >>> auto-import {month}（close_month.py 生成，勿手改本块；手工分录写在块外）"
AUTO_MARK_OUT = ";; <<< auto-import {month}"
INCLUDE_MONTH_RE = re.compile(
    r'^include[ \t]+"ledger/([0-9]{4})/([0-9]{2})\.bean"[ \t]*(?:;.*)?$')


def included_month(line):
    """Read an active month directive, ignoring mentions inside comments."""
    match = INCLUDE_MONTH_RE.fullmatch(line.strip())
    return f"{match[1]}-{match[2]}" if match else None


def auto_block_filled(text, month):
    """Only content between the two markers counts as an imported booking."""
    marker = f";; >>> auto-import {month}"
    match = re.search(re.escape(marker) + r"[^\n]*\n(.*?);; <<< auto-import", text, re.S)
    return bool(match and match.group(1).strip())


def empty_auto_month_text(month):
    return (f"; {month} 序时账（自动块由 close_month.py 维护）\n\n"
            + AUTO_MARK_IN.format(month=month) + "\n\n"
            + AUTO_MARK_OUT.format(month=month) + "\n")


POLICY_DIGEST = ".policy.digest"
PRICES_DIGEST = ".prices.digest"
MAIN_DIGEST = ".main.digest"
LEDGER_DIGEST = ".ledger.digest"
EXTRACT_TRAILER_HEAD = (";; ═══ 提取输入快照（close_month.stage_extract 写；"
                        "月度状态机据此判「账单有变动」，勿改）═══")


def matching_report_path(root, month):
    return root / "review" / f"{month}-matching.yaml"


def enrich_report_path(root, month):
    return root / "review" / f"{month}-enrich.yaml"


def reconciliation_path(root, month):
    return root / "config" / "account-reconciliation" / f"{month}.json"


def statement_method_path(root, month):
    return root / "config" / "statement-methods" / f"{month}.json"
