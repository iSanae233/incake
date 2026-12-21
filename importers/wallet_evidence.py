"""Pure matching and presentation helpers for wallet bill evidence.

Wallet order descriptions are separate from cash. Cross-currency rows keep the
bank's cash and identity; proven same-CNY mirrors may retain the existing wallet
primary identity. Distinct platforms and wallet accounts never become one wallet.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import PurePath
import re

from core.journal.core import amount, data

from importers import PAYEE_RAW_META


PAYMENT_WINDOW_DAYS = 3
REFUND_WINDOW_DAYS = 7


@dataclass(frozen=True)
class WalletEvidence:
    source: str
    account: str
    wallet_account: str
    date: date
    amount: Decimal
    currency: str
    payee: str
    narration: str
    serial: str = ""
    time: str = ""
    kind: str = "wechat_bill"
    settlement_state: str = "funded"
    source_line: int | None = None


def evidence_in_window(item, start, end):
    """Filter presentation scope only after all raw overlaps are deduplicated."""
    if not isinstance(item, WalletEvidence):
        return False
    days = (REFUND_WINDOW_DAYS if item.settlement_state == "refund"
            and item.amount > 0 else PAYMENT_WINDOW_DAYS)
    return start - timedelta(days=days) <= item.date < end


def _funding_posting(txn, account=None):
    if not isinstance(txn, data.Transaction):
        return None
    legs = [posting for posting in txn.postings
            if posting.units is not None
            and (account is None or posting.account == account)]
    if len(legs) != 1:
        return None
    posting = legs[0]
    if (not isinstance(posting.units, amount.Amount)
            or not isinstance(posting.units.number, Decimal)
            or not posting.units.number.is_finite()
            or posting.units.number == 0):
        return None
    return posting


def from_transaction(txn, source, wallet_account, *, source_line=None):
    """Build immutable wallet evidence from exactly one populated funding leg."""
    posting = _funding_posting(txn)
    if posting is None:
        raise ValueError("transaction must contain one non-zero wallet funding leg")
    meta = txn.meta or {}
    return WalletEvidence(
        source=str(source), account=posting.account, wallet_account=wallet_account,
        date=txn.date, amount=posting.units.number,
        currency=posting.units.currency, payee=txn.payee or "",
        narration=txn.narration or "", serial=str(meta.get("serial") or ""),
        time=str(meta.get("time") or ""),
        settlement_state=("refund" if posting.units.number > 0
                          and "refund" in (txn.tags or ()) else "funded"),
        source_line=source_line,
    )


def _bank_amount(txn, account):
    """Return a valid signed amount/currency pair, or None for unsafe evidence."""
    posting = _funding_posting(txn, account)
    if posting is None:
        return None
    leg_amount = posting.units.number
    meta = txn.meta or {}
    has_fx_amount = "fx_amount" in meta
    has_fx_ccy = "fx_ccy" in meta
    if not has_fx_amount and not has_fx_ccy:
        return leg_amount, posting.units.currency
    if not (has_fx_amount and has_fx_ccy):
        return None
    try:
        raw_amount = meta["fx_amount"]
        if isinstance(raw_amount, bool):
            return None
        fx_amount = Decimal(str(raw_amount))
    except (InvalidOperation, TypeError, ValueError):
        return None
    fx_ccy = meta["fx_ccy"]
    if (not fx_amount.is_finite() or fx_amount == 0
            or not isinstance(fx_ccy, str) or not fx_ccy.strip()):
        return None
    signed_amount = fx_amount.copy_abs()
    if leg_amount < 0:
        signed_amount = -signed_amount
    return signed_amount, fx_ccy


def _precise_time(value):
    """Accept only a complete, valid 24-hour HH:MM:SS string."""
    return (isinstance(value, str)
            and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]", value)
            is not None)


def _bank_refund_platform(bank):
    """Require a refund in source bank summaries, never a merchant nickname."""
    if not isinstance(bank, data.Transaction):
        return None
    meta = bank.meta or {}
    text = " ".join(value for value in (bank.narration, meta.get("bank_narration"))
                    if isinstance(value, str))
    if not re.search(r"\bREFUND(?:ED)?\b|退款|退货|退貨", text, re.I):
        return None
    # Extended dates need a positive platform identity in the source summary.
    platforms = set()
    if re.search(r"WEIXIN|WECHAT|TENPAY|微信|财付通", text, re.I):
        platforms.add("wechat_bill")
    if re.search(r"ALIPAY|支付宝|TAOBAO|淘宝", text, re.I):
        platforms.add("alipay_bill")
    return next(iter(platforms)) if len(platforms) == 1 else None


def _explicit_bank_refund(bank, wallet):
    platform = _bank_refund_platform(bank)
    return platform is not None and platform == wallet.kind


def bank_history_window_days(bank):
    """Protect missing history without needing an already discovered wallet."""
    posting = _funding_posting(bank)
    if (posting is not None
            and posting.account.startswith(("Assets:", "Liabilities:"))
            and _bank_refund_platform(bank) is not None):
        pair = _bank_amount(bank, posting.account)
        if pair is not None and pair[0] > 0:
            return REFUND_WINDOW_DAYS
    return PAYMENT_WINDOW_DAYS


def is_candidate(bank, wallet, window_days=PAYMENT_WINDOW_DAYS):
    """Pure cash/date/source gate shared by matching and mirror safety checks."""
    if (not isinstance(bank, data.Transaction)
            or not isinstance(wallet, WalletEvidence)
            or not isinstance(bank.date, date)
            or not isinstance(wallet.date, date)):
        return False
    bank_text = f"{bank.narration or ''} {bank.payee or ''}"
    if (re.search(r"WEIXIN|WECHAT|TENPAY|微信|财付通", bank_text, re.I)
            and wallet.kind != "wechat_bill"):
        return False
    if (re.search(r"ALIPAY|支付宝|TAOBAO|淘宝", bank_text, re.I)
            and wallet.kind != "alipay_bill"):
        return False
    days = (bank.date - wallet.date).days
    if days < 0 or days > REFUND_WINDOW_DAYS:
        return False
    pair = _bank_amount(bank, wallet.account)
    if pair is None:
        return False
    number, currency = pair
    if days > min(window_days, PAYMENT_WINDOW_DAYS):
        if not (wallet.settlement_state == "refund"
                and wallet.amount > 0 and number > 0
                and _explicit_bank_refund(bank, wallet)):
            return False
    return number == wallet.amount and currency == wallet.currency


def _confirmed_edges(resolve, edges) -> list[tuple[int, int]]:
    offered = set(edges)
    choices = resolve(edges)
    if not isinstance(choices, Mapping):
        return []
    try:
        pairs = [(wi, bi) for wi, bi in choices.items()]
    except (TypeError, ValueError, LookupError, RuntimeError):
        return []

    wallets, banks = set(), set()
    for wi, bi in pairs:
        if (type(wi) is not int or type(bi) is not int
                or (wi, bi) not in offered or wi in wallets or bi in banks):
            return []
        wallets.add(wi)
        banks.add(bi)
    return pairs


def match(bank_entries, evidence, window_days=PAYMENT_WINDOW_DAYS, *, resolve=None):
    """Match bank cash rows and wallet evidence only on exact, unique facts."""
    banks = list(bank_entries)
    wallets = list(evidence)
    bank_candidates = [[] for _ in banks]
    wallet_candidates = [[] for _ in wallets]
    for bi, bank in enumerate(banks):
        for wi, wallet in enumerate(wallets):
            if is_candidate(bank, wallet, window_days):
                bank_candidates[bi].append(wi)
                wallet_candidates[wi].append(bi)

    # A long refund must be unique in the original full graph. Strong same-day
    # evidence may resolve ordinary payments, but cannot manufacture that proof.
    original_bank_degrees = [len(candidates) for candidates in bank_candidates]
    original_wallet_degrees = [len(candidates) for candidates in wallet_candidates]

    # Strong evidence only refines edges already admitted by every cash filter.
    strong_banks = [[] for _ in banks]
    strong_wallets = [[] for _ in wallets]
    for bi, candidates in enumerate(bank_candidates):
        bank_time = (getattr(banks[bi], "meta", None) or {}).get("time")
        if not _precise_time(bank_time):
            continue
        for wi in candidates:
            wallet = wallets[wi]
            if (banks[bi].date == wallet.date
                    and _precise_time(wallet.time) and bank_time == wallet.time):
                strong_banks[bi].append(wi)
                strong_wallets[wi].append(bi)

    matches = []
    consumed_banks, consumed_wallets = set(), set()
    for bi, candidates in enumerate(strong_banks):
        if len(candidates) == 1 and len(strong_wallets[candidates[0]]) == 1:
            wi = candidates[0]
            matches.append({"bank_index": bi, "wallet_index": wi})
            consumed_banks.add(bi)
            consumed_wallets.add(wi)

    if resolve:
        edges = [(wi, bi) for bi, candidates in enumerate(bank_candidates) if bi not in consumed_banks
                 for wi in candidates if wi not in consumed_wallets]
        for wi, bi in _confirmed_edges(resolve, edges):
            matches.append({"bank_index": bi, "wallet_index": wi})
            consumed_banks.add(bi)
            consumed_wallets.add(wi)

    # Rebuild both sides of the remaining graph before uniqueness/counting.
    bank_candidates = [
        [] if bi in consumed_banks else [wi for wi in candidates
                                         if wi not in consumed_wallets]
        for bi, candidates in enumerate(bank_candidates)]
    wallet_candidates = [
        [] if wi in consumed_wallets else [bi for bi in candidates
                                           if bi not in consumed_banks]
        for wi, candidates in enumerate(wallet_candidates)]
    bank_states = ["matched" if bi in consumed_banks else
                   "unmatched" if not candidates else "ambiguous"
                   for bi, candidates in enumerate(bank_candidates)]
    visited_banks, visited_wallets = set(), set()
    for start in range(len(banks)):
        if start in visited_banks or not bank_candidates[start]:
            continue
        component_banks, component_wallets = set(), set()
        todo = [("bank", start)]
        while todo:
            kind, index = todo.pop()
            if kind == "bank":
                if index in component_banks:
                    continue
                component_banks.add(index)
                todo.extend(("wallet", wi) for wi in bank_candidates[index])
            else:
                if index in component_wallets:
                    continue
                component_wallets.add(index)
                todo.extend(("bank", bi) for bi in wallet_candidates[index])
        visited_banks.update(component_banks)
        visited_wallets.update(component_wallets)
        if (len(component_banks) == len(component_wallets) == 1
                and len(bank_candidates[next(iter(component_banks))]) == 1
                and len(wallet_candidates[next(iter(component_wallets))]) == 1):
            bi, wi = next(iter(component_banks)), next(iter(component_wallets))
            if ((banks[bi].date - wallets[wi].date).days > PAYMENT_WINDOW_DAYS
                    and (original_bank_degrees[bi] != 1
                         or original_wallet_degrees[wi] != 1)):
                continue
            bank_states[bi] = "matched"
            matches.append({"bank_index": bi, "wallet_index": wi})

    unmatched_wallet = [wi for wi, candidates in enumerate(wallet_candidates)
                        if not candidates and wi not in consumed_wallets]
    ambiguous_banks = bank_states.count("ambiguous")
    counts = {
        "matched": len(matches),
        "unmatched": bank_states.count("unmatched"),
        "ambiguous": ambiguous_banks,
        "unmatched_wallet": len(unmatched_wallet),
        "ambiguous_wallet": len(wallets) - len(matches) - len(unmatched_wallet),
    }
    matches.sort(key=lambda pair: pair["bank_index"])
    return {"matches": matches, "bank_states": bank_states,
            "unmatched_wallet": unmatched_wallet, "counts": counts}


def enrich(bank, evidence):
    """Copy a bank transaction and add wallet description evidence only."""
    if not isinstance(bank, data.Transaction):
        raise TypeError("bank must be a Beancount Transaction")
    meta = dict(bank.meta or {})
    meta.setdefault(PAYEE_RAW_META, bank.payee or "")
    original_filename = str(meta.get("filename") or "")
    meta.update(
        display_narration=evidence.narration,
        wallet_payee=evidence.payee,
        wallet_narration=evidence.narration,
        wallet_account=evidence.wallet_account,
        wallet_serial=evidence.serial,
        wallet_time=evidence.time,
        enriched_from=evidence.kind,
        wallet_order_state=evidence.settlement_state,
        cash_primary="bank",
        bank_narration=bank.narration or "",
        enrich_ref=evidence.source,
        description_source_bank=PurePath(original_filename.replace("\\", "/")).name,
        description_source_wallet=evidence.source,
    )
    tags=set(bank.tags or ())
    if evidence.settlement_state=="refund":
        tags.add("refund")
    return bank._replace(payee=evidence.payee, meta=meta,tags=frozenset(tags))
