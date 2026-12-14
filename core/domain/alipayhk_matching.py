"""Shared, pure AlipayHK bank/wallet matching facts."""
import json
import re
import unicodedata

from core.journal.core import data

from core.contracts.queue_identity import PAYEE_RAW_META
from core.contracts.source_formats import source_file_basename


# A bounded settlement window, including month boundaries. Never use a later
# wallet event to explain an earlier refund receipt.
MAX_LAG_DAYS = 3


def is_alipay(narration):
    return re.search(r"\balipay(?:hk)?\b", narration or "", re.I) is not None


def merchant_key(text, *, bank=False):
    """Only normalize presentation; no fuzzy names or inferred merchants."""
    text = unicodedata.normalize("NFKC", text or "").casefold()
    if bank:
        text = re.sub(r"\balipay(?:hk)?\s*[*:：-]?", "", text)
        text = re.sub(r"\bza\s+card(?:\s+(?:refund|消费退回|消費退回))?", "", text)
        # The repeated Chinese column header can be appended to a description
        # at a page break. Strip only this observed full template; keep the
        # original bank narration intact as evidence.
        text = re.sub(r"日期\s+收支详情\s+存入\s+支出\s+结余", "", text)
    # Bank card descriptions omit the legal suffix from some merchant names.
    text = re.sub(r"\b(?:limited|ltd\.?)\s*$", "", text.strip())
    return re.sub(r"[\W_]+", "", text)


def _cash(entry, account):
    if not isinstance(entry, data.Transaction):
        return None
    legs = [p for p in entry.postings if p.account == account and p.units]
    return legs[0].units if len(legs) == 1 else None


def _source(entry):
    return {"file": source_file_basename((entry.meta or {}).get("filename", "")),
            "line": (entry.meta or {}).get("lineno", 0)}


def _fact(entry, account):
    units = _cash(entry, account)
    return {"date": entry.date.isoformat(), "amount": str(units.number),
            "currency": units.currency, "account": account,
            "merchant": entry.payee or entry.narration or "", "narration": entry.narration or "",
            "source": _source(entry)}


def _report_item_key(item):
    """Order evidence only; never reorder cash entries or matching candidates."""
    primary = item.get("bank") or item.get("wallet") or {}
    source = primary.get("source") or {}
    wallet_source = (item.get("wallet") or {}).get("source") or {}
    return (primary.get("date", ""), source.get("file", ""), source.get("line", 0),
            wallet_source.get("file", ""), wallet_source.get("line", 0),
            json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def merchant_conflict(wallet, bank):
    w = merchant_key(wallet.payee)
    b = merchant_key(bank.narration, bank=True)
    # NUCC identifies a clearing network, not the underlying merchant.
    unknown = {"", "nucc", "payment", "alipay", "alipayhk"}
    return w not in unknown and b not in unknown and w != b


def _refund(entry):
    return "refund" in (entry.tags or ())


def _identity(entry, account):
    # Same source event repeated in overlapping exports is one piece of evidence.
    meta = entry.meta or {}
    serial = meta.get("serial")
    return (entry.date, meta.get("time"), str(_cash(entry, account)),
            entry.payee, entry.narration, serial) if serial else (id(entry),)


def _attach(bank, wallet, account, status):
    meta = dict(bank.meta or {})
    meta.setdefault(PAYEE_RAW_META, bank.payee or "")
    meta.update(alipayhk_status=status,
                alipayhk_wallet_amount=str(_cash(wallet, account)),
                alipayhk_event_date=wallet.date,
                alipayhk_source=_source(wallet)["file"],
                alipayhk_source_line=str(_source(wallet)["line"]),
                alipayhk_event_type=wallet.narration or "",
                alipayhk_event_time=str((wallet.meta or {}).get("time", "")))
    if (wallet.meta or {}).get("serial"):
        meta["alipayhk_serial"] = str(wallet.meta["serial"])
    tags = set(bank.tags or ())
    if _refund(wallet):
        tags.add("refund")
    if status == "amount_conflict":
        tags.add("confirmation-needed")
    from core.source_membership import join
    return join(bank._replace(meta=meta, payee=wallet.payee or bank.payee, tags=tags), (wallet,))
