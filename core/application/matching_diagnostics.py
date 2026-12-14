"""Read diagnostic inputs and compare matched statement and ledger flows."""
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from core.journal.core.data import Transaction
from core.contracts.period import month_window
from core.contracts.month_files import auto_block_filled
from core.domain.cashflow import cash_accounts
from core.matching_rules import apply_plan, keyed_postings, merge_plan, pair


def _month_merged(root, month):
    """诊断也比较手工账簿。手工分录本身不能证明已采用识别结果。"""
    y, mm = month[:4], month[5:7]
    mf = Path(root) / "ledger" / y / f"{mm}.bean"
    if not mf.is_file():
        return False
    text = mf.read_text(encoding="utf-8")
    if f";; >>> auto-import {month}" in text:
        return auto_block_filled(text, month)
    return bool(text.strip())


# ── 体检报告：findings() ──────────────────────────────────────────


def _fmt_record(rec):
    """记录 → YAML-safe 字典（Beancount 对象/date 转字符串）。"""
    return {
        "date": rec["date"].isoformat(),
        "amount": str(rec["units"]),
        "narration": rec["narration"],
        "tags": rec["tags"],
        "src": rec["src"],
    }


def findings(root, month, generated_at=None, *, bill_reader, book_reader, mode):
    ""

































    root = Path(root)
    start, end = month_window(month)
    from core.ledger_validation import LedgerValidationError
    try:
        entries, _ = book_reader(root, tolerate_balance=True)
    except LedgerValidationError as error:
        # Extraction repairs stale imports, so diagnostics must not prevent it.
        # Do not compare invalid entries or claim that an unchecked book is clean.
        out = {
            "month": month,
            "notes": ["账本校验未通过，账本侧暂未核对；修复并重新入账后再核对。", str(error)],
            "accounts": [],
            "summary": {"merged": _month_merged(root, month),
                        "merge_mode": mode, "merged_pairs": 0,
                        "ledger_invalid": True, "clean": False,
                        "counts": {"bill_only": 0, "ledger_only": 0, "serial_mismatch": 0},
                        "attention": 1},
        }
        if generated_at is not None:
            out["generated_at"] = generated_at
        return out
    # 现金判据从**这一份** entries 派生（本函数已经把账本读进来了，
    # 不必再走 cash_of() 那条带缓存的路）
    cash = cash_accounts(entries)
    book = keyed_postings(
        [("ledger", e) for e in entries if isinstance(e, Transaction)],
        start, end, cash)
    raw_bill, notes = bill_reader(root, month)
    # 账单侧也要按同一份合并政策折一次：账本里那笔已经是合并后的**一条**，
    # 账单侧不折就是两条，对拎结果凭空多出一笔 bill_only——体检报告会为
    # 「合并成功」这件事报警，那是彻头彻尾的假阳性。
    bill_plan = merge_plan(raw_bill, month, cash, mode)
    bill = keyed_postings(
        apply_plan(raw_bill, bill_plan["merges"], queue_flag=False),
        start, end, cash)

    merged = _month_merged(root, month)
    accounts = []
    total_bill_only = total_ledger_only = total_mismatch = 0
    for acct in sorted(set(book) | set(bill)):
        k = book.get(acct, [])
        if acct not in bill:
            flows_book = defaultdict(Decimal)
            for rec in k:
                flows_book[rec["units"].currency] += rec["units"].number
            accounts.append({
                "account": acct,
                "bill_side": False,
                "book_flows": {c: str(v) for c, v in sorted(flows_book.items())},
            })
            continue

        b = bill[acct]
        flows_bill, flows_book = defaultdict(Decimal), defaultdict(Decimal)
        for rec in b:
            flows_bill[rec["units"].currency] += rec["units"].number
        for rec in k:
            flows_book[rec["units"].currency] += rec["units"].number
        ccy_flows = {}
        for c in sorted(set(flows_bill) | set(flows_book)):
            bv, kv = flows_bill.get(c, Decimal()), flows_book.get(c, Decimal())
            ccy_flows[c] = {"bill": str(bv), "book": str(kv), "match": bv == kv}

        result = pair(b, k)
        bill_only = sorted(result["bill_only"], key=lambda r: r["date"])
        ledger_only = sorted(result["ledger_only"], key=lambda r: r["date"])
        mismatch = sorted(result["amount_mismatch"], key=lambda x: x[0]["date"])
        total_bill_only += len(bill_only)
        total_ledger_only += len(ledger_only)
        total_mismatch += len(mismatch)

        accounts.append({
            "account": acct,
            "bill_side": True,
            "ccy_flows": ccy_flows,
            "bill_only": [_fmt_record(r) for r in bill_only],
            "ledger_only": [_fmt_record(r) for r in ledger_only],
            "serial_mismatch": [
                {"bill": _fmt_record(rb), "ledger": _fmt_record(rk)}
                for rb, rk in mismatch
            ],
        })

    attention = total_ledger_only + total_mismatch + (total_bill_only if merged else 0)
    out = {
        "month": month,
        "notes": notes,
        "accounts": accounts,
        "summary": {
            "merged": merged,
            "merge_mode": mode,
            "merged_pairs": len(bill_plan["merges"]),
            "clean": attention == 0,
            "counts": {
                "bill_only": total_bill_only,
                "ledger_only": total_ledger_only,
                "serial_mismatch": total_mismatch,
            },
            "attention": attention,
        },
    }
    if generated_at is not None:
        out["generated_at"] = generated_at
    return out
