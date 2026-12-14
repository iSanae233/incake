"""Per-transaction facts shared by parsers, matching, queue and reporting."""
from decimal import Decimal
from fractions import Fraction

from core.journal.core.number import MISSING

from core.domain.account_vocabulary import UNCATEGORIZED as UNCATEGORIZED

TRANSFER_WINDOW_DAYS = 3

BANK_FEE_ACCOUNT = "Expenses:Fees"
REVERSAL_TAG = "reversal"
REVERSAL_PAIR_KEY = "reversal_pair"
MERGE_SOURCES_KEY = "merged_sources"
MERGE_ROUND_KEY = "merged_round"
ENRICHED_FROM_META = "enriched_from"
ENRICH_REF_META = "enrich_ref"


def cash_leg(e):
    """本笔的资金腿：第一条带**显式金额**的 posting。

    与 `close_month.scan_items` 取 `amount`/`account` 的口径逐字相同——
    队列卡上显示的那个金额与账户，就是这一腿。
    """
    for p in e.postings:
        if p.units is not None and p.units is not MISSING:
            return p
    return None


def statement_card_credit(txn):
    """A receipt on a verified card statement, never a cash deposit."""
    if txn is None or not str((txn.meta or {}).get("source_provider") or "").startswith("csv_"):
        return False
    leg = cash_leg(txn)
    return (leg is not None and leg.account.startswith("Liabilities:")
            and isinstance(leg.units.number, Decimal) and leg.units.number.is_finite() and leg.units.number > 0)


def bank_fee_components(txn):
    """Prove one ordinary purchase and one separately booked bank fee."""
    if len(txn.postings) != 3 or {"transfer", "reversal", "durable"}.intersection(txn.tags or ()):
        return None
    meta = txn.meta or {}
    if (meta.get("approved_financial_fact") or meta.get("manual_source_link")
            or meta.get("wise_funding_purchase_account")):
        return None
    cash = cash_leg(txn)
    if cash is None or not cash.account.startswith(("Assets:", "Liabilities:")):
        return None
    fees = [p for p in txn.postings if p.account == BANK_FEE_ACCOUNT]
    if len(fees) != 1:
        return None
    fee = fees[0]
    purchase = next(p for p in txn.postings if p is not cash and p is not fee)
    if not purchase.account.startswith("Expenses:") or purchase.account == "Expenses:Invest:Fees":
        return None
    for posting in (cash, purchase, fee):
        units = posting.units
        number = getattr(units, "number", None)
        if (posting.cost is not None or posting.price is not None
                or not isinstance(number, Decimal) or not number.is_finite()
                or units.currency != cash.units.currency):
            return None
    payment, cost, charge = (p.units.number for p in (cash, purchase, fee))
    if cost <= 0 or charge <= 0 or Fraction(payment) + Fraction(cost) + Fraction(charge) != 0:
        return None
    return cash, purchase, fee
