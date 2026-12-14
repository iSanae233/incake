"""Booked amounts and editing facts for an ordinary two-sided manual entry."""
from decimal import Decimal
import json

from core.journal.core.amount import Amount
from core.journal.core.data import Posting

KIND = "double_entry"
META = "manual_double_entry"
FIELDS = ("kind", "date", "debit", "credit", "amount", "currency", "settlements", "note", "payee", "preview_token")


def posting_rows(record):
    request = record["request"]
    currency = request["currency"]
    amount = Decimal(request["amount"])
    converted = record["settlements"]
    rows = []
    for side in ("debit", "credit"):
        account = request[side]["account"]
        if account != record["settlement_account"] or not converted:
            rows.append((side, account, amount, currency, None))
            continue
        residual = amount
        for leg in converted:
            equivalent = Decimal(leg["equivalent"])
            rows.append((side, account, Decimal(leg["amount"]), leg["currency"], (equivalent, currency)))
            residual -= equivalent
        if residual:
            rows.append((side, account, residual, currency, None))
    return rows


def postings(record):
    result = []
    for direction, account, amount, currency, price_total in posting_rows(record):
        units = Amount(amount if direction == "debit" else -amount, currency)
        price = Amount(price_total[0] / amount, price_total[1]) if price_total else None
        result.append(Posting(account, units, None, price, None, None))
    return result


def record_of(txn):
    raw = (txn.meta or {}).get(META)
    if raw is None:
        return None
    try:
        record = json.loads(raw)
        if record["request"]["date"] != txn.date.isoformat() or record["request"]["kind"] != KIND:
            raise ValueError
        expected = postings(record)
        if [(p.account, p.units, p.cost, p.price) for p in expected] != [
                (p.account, p.units, p.cost, p.price) for p in txn.postings]:
            raise ValueError
        return record
    except (TypeError, KeyError, ValueError, ArithmeticError) as exc:
        raise ValueError("复式记账依据与实际分录不一致。") from exc


def edit_values(txn, record):
    return {**record["request"], "note": txn.narration or "", "payee": txn.payee or ""}
