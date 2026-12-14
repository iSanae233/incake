"""Relate a Wise payment decision to its bank-posted counterpart by provider identity."""
import base64
from collections import defaultdict
from dataclasses import replace
from decimal import Decimal

from core.journal.core.data import Transaction
from core.journal.core.number import MISSING
from core.journal.parser import parser

from core.contracts.identity import NativeIdentity
from core.contracts.source_bindings import revision, transaction_revision
from core.domain import review_decisions


_REFERENCE = {"CARD_TRANSACTION": "CARD", "TRANSFER": "TRANSFER", "BALANCE_TRANSACTION": "BALANCE"}
_ROLES = {"purchase": {"CARD"}, "conversion": {"BALANCE"}, "cash": {"TRANSFER", "CARD"}}


def topup_metadata_upgrade(groups, prior):
    """Corroborating a cash row adds one metadata line, preserving the entire prior directive."""
    marker = '  wise_funding_event: "topup"\n'
    upgrades = defaultdict(set)
    observed = set()
    for group in groups:
        if group["channel"] != "wise":
            continue
        for text in group["entries"]:
            current = revision(text)
            observed.add(current)
            if marker in text:
                original = revision(text.replace(marker, "", 1))
                upgrades[original].add(current)
    unique = {old: next(iter(current)) for old,current in upgrades.items() if len(current) == 1 and old not in observed}
    return tuple(replace(row, content_revision=unique[row.content_revision]) if row.content_revision in unique else row
                 for row in prior)


def same_topup_review_basis(old, new, txn):
    if (old is None or old.item_id != new.item_id or old.members != new.members
            or old.merge_version != new.merge_version or (txn.meta or {}).get("wise_funding_event") != "topup"):
        return False
    original = txn._replace(meta={k:v for k,v in txn.meta.items() if k != "wise_funding_event"})
    return transaction_revision(original) == old.content_revision


def economic_reference(txn):
    meta = txn.meta or {}
    ref = meta.get("wise_statement_ref")
    if ref:
        prefix, sep, identifier = ref.partition("-")
        if sep and identifier and prefix in _ROLES.get(meta.get("wise_statement_event"), ()):
            return ref
        return None
    activity = meta.get("wise_activity_id")
    resource = meta.get("wise_resource_id")
    if not isinstance(activity, str) or not resource:
        return None
    try:
        fields = base64.b64decode(activity + "=" * (-len(activity) % 4), validate=True).decode("ascii").split("::")
    except (ValueError, UnicodeDecodeError):
        return None
    if (len(fields) == 4 and fields[0] == "MONETARY_ACTIVITY" and fields[1]
            and fields[2] in _REFERENCE and fields[3] == str(resource)):
        return f"{_REFERENCE[fields[2]]}-{resource}"
    return None


def _facts(group):
    for text in group["entries"]:
        parsed, errors, _ = parser.parse_string(text)
        if errors or len(parsed) != 1:
            raise ValueError("invalid Wise source record")
        txn = parsed[0]
        yield txn if isinstance(txn, Transaction) else None


def _proof(txn, account):
    ref = economic_reference(txn) if txn is not None else None
    return NativeIdentity("wise", account, "monetary_resource", ref) if ref and account else None


def bind_statement_resources(groups, former_groups, prior):
    """Upgrade the in-memory matching view of published activities, leaving old manifests intact."""
    if not any(g["channel"] == "wise" and any("wise_statement_ref:" in t for t in g["entries"]) for g in groups):
        return prior
    for group in groups:
        if group["channel"] == "wise":
            group["native_proofs"] = [
                dict(provider=p.provider, instance=p.instance, event=p.event, native_id=p.native_id) if p else None
                for txn in _facts(group) for p in [_proof(txn, group["account"])]
            ]
    known = {}
    for group in former_groups.values():
        if group["channel"] != "wise":
            continue
        for rid, txn in zip(group["identity_records"], _facts(group), strict=True):
            proof = _proof(txn, group["account"])
            if proof and rid:
                known[rid] = proof.key
    return tuple(replace(row, native_identity=known[row.record_id])
                 if row.native_identity is None and row.record_id in known else row for row in prior)


def _posting_facts(txn, classified=False):
    # A single balancing leg and its explicitly quantified form have the same purpose.
    totals = defaultdict(Decimal)
    legs = defaultdict(Decimal)
    missing = []
    purchase = txn.meta.get("wise_funding_purchase_account") if classified else None
    for p in txn.postings:
        account = "<purchase>" if purchase and p.account == purchase else p.account
        if p.price is not None or p.cost is not None:
            return None
        if p.units is None or p.units is MISSING:
            missing.append(account)
        elif not isinstance(p.units.number, Decimal) or not isinstance(p.units.currency, str):
            return None
        else:
            totals[p.units.currency] += p.units.number
            legs[account, p.units.currency] += p.units.number
    if missing:
        if len(missing) != 1 or len(totals) != 1:
            return None
        currency, net = next(iter(totals.items()))
        legs[missing[0], currency] -= net
    return {key: value for key, value in legs.items() if value}


def _same_expense_with_itemized_fee(old, new, selected):
    # Older ATM activity exposed only the gross debit. A statement can itemize its fee.
    if not selected.startswith("Expenses:") or len(old.postings) != 2:
        return False
    from core.domain.wise_funding_facts import purchase_evidence
    evidence = purchase_evidence(new)
    if not evidence or len(evidence["rows"]) != 1:
        return False
    row = evidence["rows"][0]
    cash, counter = old.postings
    return (cash.account == new.meta["wise_funding_account"] and counter.account.startswith("Expenses:")
            and cash.price is None and cash.cost is None and counter.price is None and counter.cost is None
            and getattr(cash.units, "currency", None) == row["currency"]
            and cash.units.number == -Decimal(row["total_debited"])
            and (counter.units is None or counter.units is MISSING
                 or counter.units.currency == row["currency"] and counter.units.number == -cash.units.number))


def reusable_purposes(previous, current, old_items, new_items, old_aliases, old_queue):
    """Only same-month simple choices on a single retained record carry across settlement dates."""
    if not previous or not any(g["channel"] == "wise" and any("wise_statement_ref:" in t for t in g["entries"])
                               for b in current["sources"].values() for g in b["groups"]):
        return set()
    def rows(doc):
        result = {}
        for b in doc["sources"].values():
            for group in b["groups"]:
                if group["channel"] == "wise":
                    result.update((rid, txn) for rid, txn in zip(group["identity_records"], _facts(group), strict=True) if rid)
        return result
    before, after = rows(previous), rows(current)
    old_by_id = {row.item_id: row for row in old_items}
    by_locator = {row["id"]: row.get("decision") or {} for row in old_queue.get("items", [])}
    overrides = review_decisions.overrides(old_queue)
    eligible = {qid for loc, qid in old_aliases.items()
                if all(key in {"account","transfer_account","add_rule","confirmed","note","decided_on","prev_account"}
                       for d in (by_locator.get(loc, {}), overrides.get(loc, {})) for key, value in d.items() if value)}
    categories = {qid: overrides.get(loc, {}).get("account") or by_locator.get(loc, {}).get("account") or ""
                  for loc, qid in old_aliases.items()}
    result = set()
    for row in new_items:
        old = old_by_id.get(row.item_id)
        if (row.item_id not in eligible or old is None or old.members != row.members or len(row.members) != 1
                or old.merge_version != row.merge_version):
            continue
        rid = row.members[0]
        a, b = before.get(rid), after.get(rid)
        if a is None or b is None or not b.meta.get("wise_statement_event"):
            continue
        ref = economic_reference(a)
        category = categories.get(row.item_id, "")
        facts = _posting_facts(a, bool(category))
        if (ref and ref == economic_reference(b) and a.date.strftime("%Y-%m") == b.date.strftime("%Y-%m")
                and ((facts and facts == _posting_facts(b, bool(category)))
                     or _same_expense_with_itemized_fee(a, b, category))):
            result.add(row.item_id)
    return result
