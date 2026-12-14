"""Project Wise statement cash. Activities can explain it, never replace it."""

from collections import defaultdict
import base64
from binascii import Error as DecodeError
from decimal import Decimal
import json
import re

from core.journal.core import amount, data

from core.contracts.source_errors import SourceError
from core.domain import wise_funding_facts
from core.domain.account_vocabulary import CARD_AUTHORIZATIONS
from importers.rules import classify


REF_TYPES = {
    "CARD_TRANSACTION": "CARD", "TRANSFER": "TRANSFER", "BALANCE_TRANSACTION": "BALANCE",
    "BALANCE_MOVEMENT": "BALANCE", "BALANCE_DEPOSIT": "BALANCE",
}
CONVERSIONS = {"CONVERSION", "INCOMING_CROSS_BALANCE", "OUTGOING_CROSS_BALANCE"}


def activity_reference(activity):
    resource = activity.get("resource") or {}
    if isinstance(resource, dict):
        kind, identity = REF_TYPES.get(resource.get("type")), resource.get("id")
        if kind and isinstance(identity, (str, int)) and not isinstance(identity, bool) and str(identity):
            return f"{kind}-{identity}"
    return ""


def _prior_activity(txn):
    meta = txn.meta or {}
    identity, rid = meta.get("wise_activity_id"), meta.get("wise_resource_id")
    if not isinstance(identity, str) or not rid:
        return None
    try:
        fields = base64.b64decode(identity + "=" * (-len(identity) % 4), validate=True).decode().split("::")
    except (DecodeError, UnicodeError):
        return None
    if (len(fields) != 4 or fields[0] != "MONETARY_ACTIVITY"
            or fields[2] not in REF_TYPES or fields[3] != str(rid)):
        return None
    merchant_money = ""
    try:
        saved = json.loads(meta.get("wise_merchant_money") or "{}")
        if saved.get("amount") and saved.get("currency"):
            merchant_money = f"{saved['amount']} {saved['currency']}"
    except (TypeError, ValueError, AttributeError):
        pass
    return {"id": identity, "resource": {"type": fields[2], "id": rid},
            "title": txn.payee, "description": txn.narration, "primaryAmount": merchant_money}


def _posting(account, number, currency, *, price=None):
    return data.Posting(account, amount.Amount(number, currency), None, price, None, None)


def _vector(rows):
    result = defaultdict(Decimal)
    for row in rows:
        result[row.currency] += row.cash
    return {currency: number for currency, number in result.items() if number}


def _funds(rows):
    """Exact cash, principal, and expense. FLAT fee rows take precedence."""
    result = []
    by_currency = defaultdict(list)
    for row in rows:
        by_currency[row.currency].append(row)
    for currency, parts in sorted(by_currency.items()):
        cash = sum((row.cash for row in parts), Decimal(0))
        separate = [row for row in parts if row.reference.startswith("FEE-")]
        fee = (-sum((row.cash for row in separate), Decimal(0)) if separate
               else sum((row.fee for row in parts), Decimal(0)))
        result.append((currency, cash, cash + fee, fee))
    return result


def _purpose(rows, by_reference, parse_amount, clean):
    ref = rows[0].group
    activities = by_reference[ref]
    api_facts = {(clean(a.get("title")), money[:2] if money else None)
                 for a in activities for money in (parse_amount(a.get("primaryAmount") or ""),)}
    principals = [row for row in rows if not row.reference.startswith("FEE-")]
    statement_facts = {(row.merchant_amount, row.merchant_currency) for row in principals if row.merchant_amount}
    api_display = next(iter(api_facts)) if len(api_facts) == 1 else ("", None)
    names = {row.merchant for row in principals if row.merchant}
    contact = next(iter(names)) if len(names) == 1 else api_display[0]
    money = next(iter(statement_facts)) if len(statement_facts) == 1 else None
    if not statement_facts:
        money = api_display[1]
    narrations = {clean(a.get("description")) for a in activities if a.get("description")}
    narration = next(iter(narrations)) if len(narrations) == 1 else next(
        (row.description for row in principals if row.description), "")
    activity = sorted(activities, key=lambda a: (a.get("createdOn", ""), str(a.get("id", ""))))[-1] if len(api_facts) == 1 else {}
    return contact, money, narration, activity


def _entry(rows, filepath, postings, payee, narration, *, event, activity=None, tags=(), extra=None):
    meta = data.new_metadata(filepath, 0, {
        "payment_method": "Wise",
        "time": min(row.instant for row in rows).strftime("%H:%M:%S"),
        "wise_statement_ref": rows[0].group,
        "wise_statement_event": event,
        "wise_statement_rows": json.dumps(sorted(row.row_id for row in rows), separators=(",", ":")),
        **(extra or {}),
    })
    native_type, separator, native_id = rows[0].group.partition("-")
    if separator and native_id and native_type in {"CARD", "BALANCE", "TRANSFER"}:
        meta["wise_resource_id"] = native_id
    if (len(rows) == 1 and rows[0].cash > 0 and not rows[0].fee
            and ((rows[0].kind == "MONEY_ADDED" and rows[0].reference.startswith("TRANSFER-"))
                 or (activity or {}).get("type") == "BALANCE_DEPOSIT")):
        meta["wise_funding_event"] = "topup"
    if activity and activity.get("id") is not None:
        meta["wise_activity_id"] = str(activity["id"])
        meta["wise_resource_id"] = str(activity["resource"]["id"])
    return data.Transaction(meta, rows[0].day, "*", payee or None, narration, set(tags), data.EMPTY_SET, postings)


def _authorization_pairs(groups, purposes, sequence):
    paired = {}
    positives = [key for key, rows in groups.items() if key[2] > 0 and key[1].startswith("CARD-")]
    for credit in positives:
        day, ref, _direction = credit
        payee, money, _, _ = purposes[credit]
        if not payee or not money:
            continue
        vector = _vector(groups[credit])
        debits = [key for key, rows in groups.items()
                  if key[1] == ref and key[2] < 0 and key[0] <= day
                  and purposes[key][:2] == (payee, money)
                  and _vector(rows) == {currency: -value for currency, value in vector.items()}
                  and _precede(rows, groups[credit], sequence)]
        settlements = [key for key in groups if key[1] == ref and key[2] < 0 and key[0] > day
                       and purposes[key][:2] == (payee, money)]
        if len(debits) == 1 and len(settlements) <= 1 and debits[0] not in paired:
            paired[debits[0]], paired[credit] = credit, debits[0]
    return paired


def _precede(debits, credits, sequence):
    first = {currency: min(sequence[row.row_id] for row in credits if row.currency == currency)
             for currency in _vector(credits)}
    return all(row.currency in first and sequence[row.row_id] < first[row.currency] for row in debits)


def _with_fees(wallet, counter, fee_account, parts):
    postings = [_posting(wallet, cash, currency) for currency, cash, _principal, _fee in parts if cash]
    for currency, _cash, principal, fee in parts:
        if principal:
            postings.append(_posting(counter, -principal, currency))
        if fee:
            postings.append(_posting(fee_account, fee, currency))
    return postings


def _convert(rows, wallet, fee_account):
    parts = _funds(rows)
    if len(parts) != 2:
        return None
    paid, received = sorted(parts, key=lambda part: part[2])
    sell, _, out, fee = paid
    buy, _, incoming, other_fee = received
    if out >= 0 or incoming <= 0 or other_fee:
        return None

    out = out.quantize(Decimal("0.01")) if out.as_tuple().exponent > -2 else out
    incoming = incoming.quantize(Decimal("0.01")) if incoming.as_tuple().exponent > -2 else incoming
    result = [_posting(wallet, out, sell),
              _posting(wallet, incoming, buy, price=amount.Amount(-out / incoming, sell))]
    if fee:
        result.extend((_posting(wallet, -fee, sell), _posting(fee_account, fee, sell)))
    return result


def project(statements, activities, *, config, filepath, reads, parse_amount, clean, previous=()):
    wallet = config["importers"]["wise"]["account"]
    fee_account = config["importers"]["wise"].get("fee_account", "Expenses:Invest:Fees")
    groups, by_reference, old_by_reference = defaultdict(list), defaultdict(list), defaultdict(list)
    for activity in activities:
        if ref := activity_reference(activity):
            by_reference[ref].append(activity)
    for txn in previous:
        if isinstance(txn, data.Transaction) and (activity := _prior_activity(txn)):
            ref = activity_reference(activity)
            if ref:
                old_by_reference[ref].append((txn, activity))
    for ref, old in old_by_reference.items():
        if not by_reference[ref] and len(old) == 1:
            by_reference[ref].append(old[0][1])
    sequence = {}
    for statement in statements.values():
        for index, row in enumerate(statement.rows):
            sequence[row.row_id] = index
            if row.cash:
                groups[row.day, row.group, 1 if row.cash > 0 else -1].append(row)
    purposes = {key: _purpose(rows, by_reference, parse_amount, clean) for key, rows in groups.items()}
    pairs = _authorization_pairs(groups, purposes, sequence)
    entries, purchases, used = [], [], set()
    for key, rows in sorted(groups.items()):
        day, ref, sign = key
        if key in used:
            continue
        other = day, ref, -sign
        payee, money, narration, activity = purposes[key]
        narration = narration or "Wise 余额结单"
        if key in pairs:
            hold = min(key, pairs[key])
            principal = {currency: part for currency, _cash, part, _fee in _funds(groups[hold])}
            parts = _funds(rows)
            if sign > 0:
                parts = [(currency, cash, -principal[currency], -principal[currency] - cash)
                         for currency, cash, _principal, _fee in parts]
            event = "authorization_hold" if sign < 0 else "authorization_release"
            label = "银行卡暂扣" if sign < 0 else "银行卡暂扣撤回"
            pair = sorted(row.row_id for marker in (key, pairs[key]) for row in groups[marker])
            entries.append(_entry(rows, filepath, _with_fees(wallet, CARD_AUTHORIZATIONS, fee_account, parts),
                                  payee, label, event=event, extra={"wise_authorization_pair": ":".join(pair)}))
            continue
        if other in groups and (activity.get("type") == "INTERBALANCE"
                                or any(row.kind in CONVERSIONS for row in (*rows, *groups[other]))):
            all_rows = [*rows, *groups[other]]
            postings = _convert(all_rows, wallet, fee_account)
            if postings:
                sell, buy = (posting.units.currency for posting in postings[:2])
                entries.append(_entry(all_rows, filepath, postings, None, f"换汇 {sell} → {buy}", event="conversion"))
                used.add(other)
                continue
        card = ref.startswith("CARD-")
        parts = _funds(rows)
        if ref.startswith("TRANSFER-") or (card and (not money or any("ATM" in row.kind.upper()
                                                                     or "CASH" in row.kind.upper() for row in rows))):
            retained = _retained_simple(old_by_reference[ref], _vector(rows), wallet)
            if retained:
                old, source = retained
                peer = old.postings[1].account
                entries.append(_entry(rows, filepath, _with_fees(wallet, peer, fee_account, parts),
                                      old.payee, old.narration, event="cash", activity=source,
                                      tags=old.tags))
                continue
        if card and sign < 0 and all(principal <= 0 and fee >= 0 for _, _, principal, fee in parts):
            compiled = _purchase(rows, parts, payee, money, narration, activity, config, reads, filepath)
            if compiled is not None:
                txn, category = compiled
                if txn is not None:
                    entries.append(txn)
                purchases.append((key, payee, money, parts, category))
                continue
        if card and sign > 0:
            reversal = [purchase for purchase in purchases if purchase[0][0] <= day and payee and money
                        and purchase[1:3] == (payee, money)
                        and _vector(rows) == {ccy: -cash for ccy, cash, _, _ in purchase[3]}]
            if len(reversal) == 1 and reversal[0][4] and _mirrored_fees(parts, reversal[0][3]):
                old_key, _, _, original_parts, category = reversal[0]
                matched = [(ccy, -cash, -principal, -fee) for ccy, cash, principal, fee in original_parts]
                entries.append(_entry(rows, filepath, _with_fees(wallet, category, fee_account, matched),
                                      payee, narration, event="full_refund", activity=activity,
                                      tags={"refund"}, extra={"wise_refund_of": old_key[1],
                                                              "wise_refund_category": category}))
                purchases.remove(reversal[0])
                continue
        # Keep uncertain receipts separately actionable in their true currency.
        # A transaction with several cash and counterpart legs cannot use the
        # ordinary single-receipt category/refund flow.
        for row in rows:
            label = "待核对 Wise 退款" if card and sign > 0 else "待核对 Wise 资金用途"
            category = "Income:Uncategorized" if row.cash > 0 else "Expenses:Uncategorized"
            tags = {"confirmation-needed"}
            if card and sign > 0:
                tags.add("refund")
            if row.reference.startswith("FEE-"):
                category = fee_account
                tags.clear()
                label = "Wise 费用"
            entries.append(_entry([row], filepath, [_posting(wallet, row.cash, row.currency),
                                  _posting(category, -row.cash, row.currency)], payee,
                                  f"{label} · {narration}" if tags else narration,
                                  event="unclassified" if tags else "cash", activity=activity, tags=tags,
                                  extra={"wise_statement_review": label} if tags else None))
    return entries


def _mirrored_fees(credit, original):
    original_fees = {ccy: fee for ccy, _, _, fee in original}
    return all(not fee or fee == -original_fees[ccy] for ccy, _, _, fee in credit)


def _purchase(rows, parts, payee, money, narration, activity, config, reads, filepath):
    if not money or not all(re.fullmatch("[A-Z]{3}", ccy) and cash < 0 for ccy, cash, _, _ in parts):
        return None
    day = rows[0].day
    wallet = config["importers"]["wise"]["account"]
    root = config.get("_ledger_root")
    fee_account = config["importers"]["wise"].get("fee_account", "Expenses:Invest:Fees")
    # Match refunds on statement descriptors, then use the associated activity's
    # established merchant label for categorization and the review screen.
    payee = re.sub(r"<[^>]+>", "", activity.get("title") or "").strip() or payee
    category = classify(config, narration, payee or None, "Expenses:Uncategorized",
                        month=day.strftime("%Y-%m"), direction="out")
    if not category.startswith("Expenses:") or fee_account == category:
        category = "Expenses:Uncategorized"
    group = rows[0].group
    created = activity.get("createdOn") or rows[0].instant.isoformat()
    source = {
        "account": wallet, "resource_id": group.removeprefix("CARD-"),
        "activity_id": str(activity.get("id") or group), "created_at": created, "date": str(day),
        "merchant": payee, "narration": narration,
        "merchant_money": {"amount": wise_funding_facts.money(money[0]), "currency": money[1]},
        "funding_currencies": [currency for currency, _, _, _ in parts],
    }
    value = wise_funding_facts.record(source,
        [{"currency": ccy, "total_debited": -cash, "included_fee": fee} for ccy, cash, _, fee in parts],
        {"kind": "period_statement", "reference": group, "rows": sorted(row.row_id for row in rows)})
    if reads.funding.already_booked(root, source, value):
        return None, None
    prior = reads.funding.confirmed_category(root, source)
    if prior and prior != fee_account:
        category = prior
    meta = wise_funding_facts.encoded_metadata(value, wallet, category, fee_account)
    tags = {"confirmation-needed"} if category == "Expenses:Uncategorized" else set()
    txn = _entry(rows, filepath, _with_fees(wallet, category, fee_account, parts), payee, narration,
                 event="purchase", activity=activity, tags=tags, extra=meta)
    return txn, category if category != "Expenses:Uncategorized" else None
def _retained_simple(candidates, cash, wallet):
    exact = []
    for txn, source in candidates:
        if len(txn.postings) != 2:
            continue
        funding, peer = txn.postings
        units = funding.units
        if (funding.account == wallet and peer.account != wallet and units
                and cash == {units.currency: units.number}
                and all(p.cost is None and p.price is None for p in txn.postings)):
            exact.append((txn, source))
    return exact[0] if len(exact) == 1 else None


