"""Verified statement observations and the purchase scope a user may approve."""
from decimal import Decimal

from core.contracts.source_formats import source_file_basename
from core.domain.investment_facts import REWARD, digest, money

CASH_REBATE = "cash_rebate_purchase"
ZAINV_LABEL = "za_income_event_label"
ZAINV_QUANTITY = "za_income_event_quantity"
ZAINV_INCOME = "za_income_event_account"


def event_evidence(event):
    keys = ("source_file", "source_sha256", "label", "date", "kind", "cash_account",
            "currency", "amount", "symbol", "quantity")
    return {key: event[key] for key in keys if key in event}


def statement_event(source, txn, sha):
    """A provider income-section row supplies a cash or explicit stock observation."""
    meta = txn.meta or {}
    label = meta.get(ZAINV_LABEL)
    if not isinstance(label, str) or not label.strip() or len(txn.postings) != 2:
        return None
    funding, other = txn.postings
    units = funding.units
    if (not funding.account.startswith("Assets:") or not getattr(units, "currency", None)
            or not isinstance(units.number, Decimal) or not units.number.is_finite()
            or any(p.cost is not None or p.price is not None for p in txn.postings)
            or not other.account.startswith(("Income:", "Expenses:"))):
        return None
    other_units = other.units
    if getattr(other_units, "currency", None) and (
            other_units.currency != units.currency or other_units.number != -units.number):
        return None
    quantity, symbol = meta.get(ZAINV_QUANTITY), meta.get("symbol")
    if units.number > 0 and quantity is None:
        kind = CASH_REBATE
    elif (units.number == 0 and isinstance(symbol, str) and symbol
          and isinstance(quantity, Decimal) and quantity.is_finite() and quantity > 0):
        kind = REWARD
    else:
        return None
    fact = {"source_file": source_file_basename(source), "source_sha256": sha, "label": label,
            "date": str(txn.date), "kind": kind, "cash_account": funding.account,
            "currency": units.currency, "amount": money(units.number)}
    if kind == REWARD:
        fact.update(symbol=symbol, quantity=money(quantity), income_account=meta.get(ZAINV_INCOME))
    return {"id": digest(event_evidence(fact)), **fact}


def applies(program, event):
    return (program["label"], program["kind"], program["cash_account"]) == (
        event["label"], event["kind"], event["cash_account"])


def matches(event, purchase):
    if (event["cash_account"] != purchase["cash_account"] or event["currency"] != purchase["currency"]
            or event["date"] not in (purchase["date"], purchase["settlement_date"])):
        return False
    if event["kind"] == CASH_REBATE:
        return event["amount"] == purchase["amount"]
    return (event["symbol"], event["quantity"]) == (purchase["symbol"], purchase["quantity"])
