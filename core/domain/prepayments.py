"""Purchased service terms and month-end release from the posted prepayment."""
from datetime import date
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
import json
import re

from core.contracts.period import month_last_day


ACCOUNT = "Assets:Prepayments:Services"
META = "prepaid_service"
PURCHASE_TAG = "prepaid-service"
EXPENSE_TAG = "prepaid-amortization"
_MONTH = re.compile(r"(?!0000)[0-9]{4}-(0[1-9]|1[0-2])")
_CENT = Decimal("0.01")


def offset(month, delta):
    year, number = map(int, month.split("-"))
    quotient, remainder = divmod(year * 12 + number - 1 + delta, 12)
    return date(quotient, remainder + 1, 1).isoformat()[:7]


def terms(value, acquired):
    if not isinstance(value, dict) or set(value) != {"expense_account", "start_month", "months"}:
        raise ValueError("请完整选择摊销费用科目、起始月和期数。")
    account, start, months = (value[field] for field in ("expense_account", "start_month", "months"))
    if not isinstance(account, str) or not account.startswith("Expenses:") or account == "Expenses:Uncategorized":
        raise ValueError("请选择可用的摊销费用明细。")
    if (not isinstance(start, str) or not _MONTH.fullmatch(start)
            or start < acquired.strftime("%Y-%m")):
        raise ValueError("摊销起始月不能早于付款月。")
    if type(months) is not int or not 1 <= months <= 1200:
        raise ValueError("摊销期数须为 1 至 1200 个整月。")
    try:
        offset(start, months - 1)
    except ValueError as exc:
        raise ValueError("摊销结束月超出账本日期范围。") from exc
    return dict(value)


def installments(cost, months):
    if not cost.is_finite() or cost <= 0:
        raise ValueError("预付取得成本须为正数。")
    recurrent = (cost / months).quantize(_CENT, rounding=ROUND_HALF_UP)
    if recurrent * (months - 1) > cost:
        recurrent = (cost / months).quantize(_CENT, rounding=ROUND_DOWN)
    return recurrent, cost - recurrent * (months - 1)


def preview(basis, decision, *, estimated=False):
    cost, months = basis["cost"], decision["months"]
    repeated, final = installments(cost, months)
    return dict(cost=format(cost, "f"), currency=basis["currency"],
                start_month=decision["start_month"], end_month=offset(decision["start_month"], months - 1),
                first_amount=format(final if months == 1 else repeated, "f"),
                last_amount=format(final, "f"), estimated=estimated)


def encode(decision, basis, month, entry_id, quote_evidence):
    return json.dumps({
        **decision, "source_month": month, "source_item": entry_id,
        "cost": format(basis["cost"], "f"), "currency": basis["currency"],
        "quotes": quote_evidence,
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def registration(txn):
    raw = (txn.meta or {}).get(META)
    if not raw:
        return None
    try:
        reg = json.loads(raw)
        terms({k: reg[k] for k in ("expense_account", "start_month", "months")}, txn.date)
        cost = Decimal(reg["cost"])
        principals = [p for p in txn.postings if p.account == ACCOUNT]
        if (PURCHASE_TAG in (txn.tags or ()) and cost.is_finite() and cost > 0
                and len(principals) == 1
                and (getattr(principals[0].units, "number", None),
                     getattr(principals[0].units, "currency", None)) == (cost, reg["currency"])):
            return reg
    except (KeyError, TypeError, ValueError, ArithmeticError):
        pass
    raise ValueError("预付登记与账面取得成本不一致，请先核对原凭证。")


def releases(txn, through):
    reg = registration(txn)
    if not reg:
        return
    cost = Decimal(reg["cost"])
    repeated, final = installments(cost, reg["months"])
    for index in range(reg["months"]):
        day = month_last_day(offset(reg["start_month"], index))
        if day > through:
            break
        amount = final if index == reg["months"] - 1 else repeated
        if amount:
            yield day, index + 1, amount, reg


def due_in(txn, month):
    reg = registration(txn)
    if reg is None:
        return False
    y, m = map(int, month.split("-"))
    start_y, start_m = map(int, reg["start_month"].split("-"))
    index = (y - start_y) * 12 + m - start_m
    if not 0 <= index < reg["months"]:
        return False
    repeated, final = installments(Decimal(reg["cost"]), reg["months"])
    return bool(final if index == reg["months"] - 1 else repeated)


def plan(summary, payment_month):
    """Show the same month-end releases as posting, including any final cent adjustment."""
    cost = remaining = Decimal(summary["cost"])
    first, last = Decimal(summary["first_amount"]), Decimal(summary["last_amount"])
    month, end = summary["start_month"], summary["end_month"]
    periods = []
    while True:
        expense = last if month == end else first
        remaining -= expense
        periods.append(dict(month=month, expense=format(expense, "f"), remaining=format(remaining, "f")))
        if month == end:
            break
        month = offset(month, 1)
    current = first if payment_month == summary["start_month"] else Decimal("0.00")
    return dict(**summary, payment_month=payment_month, payment_expense=format(current, "f"),
                payment_remaining=format(cost - current, "f"), periods=periods)
