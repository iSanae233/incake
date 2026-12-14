"""Explicit, month-scoped choice between already booked N26 transfer candidates."""
from collections import Counter
from decimal import Decimal
from pathlib import Path

from core.adapters.json_files import read_json
from core.contracts import queue_identity
from core.contracts.errors import CorrectionError
from core.contracts.period import correction_month
from core.contracts.source_bindings import transaction_revision
from core.contracts.source_evidence import digest
from core.domain.review_decisions import has_decision, overrides
from core.domain import transfer_bridges as bridge
from core.matching_facts import cash_leg


def path_for(root, month):
    correction_month(month)
    path = Path(root) / "evidence" / "n26-transfer-links" / f"{month}.json"
    if path.resolve() != Path(root).resolve() / path.relative_to(root):
        raise CorrectionError("N26 关联记录不属于当前账本。", code="n26_link_path", status=409)
    return path


def document(root, month):
    data = read_json(path_for(root, month), {"version": 1, "choices": {}})
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("choices"), dict):
        raise CorrectionError("N26 关联记录格式无法核实。", code="n26_link_state", status=409)
    return data


def row_keys(rows):
    """Receipt-relative occurrences stay stable when a different source is updated."""
    from core.source_membership import without_members
    counts, result = Counter(), []
    for row in rows:
        key = transaction_revision(without_members(row))
        counts[key] += 1
        result.append(digest([key, counts[key]]))
    return result


def statement_revision(statement):
    return digest([transaction_revision(statement.opening), transaction_revision(statement.closing),
                   row_keys(statement.rows)])


def group_keys(pairs):
    """Identify one exact native source occurrence, independent of other source ordering."""
    from core.source_membership import without_members
    out = []
    counts = Counter()
    for source, txn in pairs:
        key = digest([source, transaction_revision(without_members(txn))])
        counts[key] += 1
        out.append(digest([key, counts[key]]))
    return out


def saved_links(root, month, statement):
    current = dict(zip(row_keys(statement.rows), statement.rows))
    links = []
    for key, choice in document(root, month)["choices"].items():
        row = current.get(key)
        links.append(dict(bank_row_id=key, previous_peer=digest(choice), amount=choice["amount"],
                     date=str(row.date) if row is not None else choice.get("bank_date"),
                     payee=row.payee if row is not None else choice.get("bank_payee")))
    return links


def conflict(detail="账单行或对侧凭证已有变化，请重新核对 N26 关联。"):
    return CorrectionError(detail, field="voucher_ref", code="n26_transfer_link_conflict", status=409)


def managed_hops(review, pairs, locators, *, for_reservation=False):
    candidates = bridge.captured_pairs(review, pairs, locators, for_reservation=for_reservation)
    if not candidates:
        return {}
    choices = {item['id']: item for item in review.get('items', ())}
    live = {}
    for tid, (intent, leg, txn) in candidates.items():
        locator = leg['locator']
        item = choices.get(locator) or {}
        if (not item.get('identity_recheck')
                and bridge.same_decision(item.get('decision') or {}, intent['bridge']['account'])
                and not bridge.independent_override(overrides(review).get(locator))):
            live[tid] = (intent, leg, txn)
    return live


def _bridge_row(hop, row, days):
    from core import n26_reconciliation as n26
    from core.domain.decision_rules import context, item_of
    intent, _, other = hop
    bank, peer = cash_leg(row), cash_leg(other)
    return (n26.unclassified_bank_transfer(row) and bank.account == intent['bridge']['account']
            and (row.meta or {}).get('source_account_id') == intent['bridge']['account_id']
            and context(item_of(row), row)['safe_counter']
            and bank.units.currency == peer.units.currency == 'EUR'
            and bank.units.number == peer.units.number.copy_negate()
            and row.date.replace(day=1) == other.date.replace(day=1)
            and abs((row.date - other.date).days) <= days and n26.compatible_receipts(row, other))


def fold(root, month, pairs, decisions, *, path, reads, cash, days, review):
    from core import n26_binding, n26_reconciliation as n26
    bank = [t for _, t in pairs if n26.bank_row(t)]
    if not bank and not review.get('transfer_bridges'):
        return pairs, [], [], set()
    all_ids = queue_identity.txn_ids([t for _, t in pairs])
    managed = managed_hops(review, pairs, all_ids, for_reservation=True)
    # Protect the entire competition set from amount-based matching, not just
    # the selected row. This protection does not itself assert a single match.
    bank_reserved = {id(row) for row in bank if any(_bridge_row(hop, row, days) for hop in managed.values())}
    reserved = {id(value[2]) for value in managed.values()} | bank_reserved
    # Even a recycled legacy locator must not feed its old bridge decision
    # into the generic matcher before the review reconciliation has run.
    bound = bridge.live_legs(review)
    if bound:
        reserved.update(id(t) for (_, t), tid in zip(pairs, all_ids, strict=True) if tid in bound
                        and (decisions.get(tid) or {}).get('transfer_account') == bound[tid][0]['bridge']['account'])
    if not bank:
        return pairs, [], [], reserved
    choices = document(root, month)["choices"]
    if not choices:
        return pairs, [], [], reserved
    statement = n26.read_statement(path, month)
    revision = statement_revision(statement)
    choices = {key: row for key, row in choices.items() if row["statement_revision"] == revision}
    owned = n26.other_owned_accounts(root, cash, reads)
    rows = dict(zip(row_keys(bank), bank))
    bank_sources = {id(t): source for source, t in pairs if n26.bank_row(t)}
    remap = dict(zip(group_keys(pairs), pairs))
    locators = {id(t): tid for (_, t), tid in zip(pairs, all_ids, strict=True)}
    authored, errors = reads.authored_month(root, month)
    if errors:
        raise conflict()
    manual = {transaction_revision(t): t for t in authored}
    edits, merges, deferred, omitted, used = {}, [], [], set(), set()
    for key, proof in choices.items():
        row = rows.get(key)
        if row is None or not n26.unclassified_bank_transfer(row) or has_decision(decisions.get(locators[id(row)]) or {}):
            raise conflict()
        account = cash_leg(row).account
        if (proof["account"] != account or proof["currency"] != "EUR" or proof["peer"] in used
                or proof["counter"] not in owned or n26.amount_on(row, account, "EUR") != Decimal(proof["amount"])):
            raise conflict()
        used.add(proof["peer"])
        if proof["kind"] == "manual":
            if id(row) in bank_reserved:
                raise conflict('此行也可能是已保存的中转划转，请重新核对对侧凭证。')
            other = manual.get(proof["peer"])
            if other is None or not n26.transfer_candidates([row], [other], account, owned, days).get(0):
                raise conflict()
            omitted.add(id(row))
            continue
        paired = remap.get(proof["peer"])
        if not paired:
            raise conflict()
        source, other = paired
        hop = managed.get(locators[id(other)])
        if proof['kind'] == 'bridge_bill':
            target = hop[0]['bridge'] if hop else {}
            binding = n26_binding.get_binding(root) or {}
            if (not hop or hop[0]['token'] != proof.get('bridge_intent')
                    or proof.get('account_id') != target.get('account_id')
                    or binding.get('account_id') != target.get('account_id') or binding.get('account') != account
                    or binding.get('start_month', month) > month
                    or not binding.get('iban_digest') or binding['iban_digest'] != statement.opening.meta.get('n26_iban_digest')
                    or statement.opening.meta.get('source_account_id') != binding['account_id']
                    or cash_leg(other).account != proof['counter'] or not _bridge_row(hop, row, days)):
                raise conflict()
            deferred.append(dict(intent=proof['bridge_intent'], primary=other, duplicate=row,
                                 sources=sorted([source, bank_sources[id(row)]])))
            continue
        if hop or id(row) in bank_reserved:
            raise conflict('此行也可能是已保存的中转划转，请重新核对对侧凭证。')
        leg = cash_leg(other)
        if (not leg or leg.account != proof["counter"] or len(other.postings) != 2 or n26.bank_row(other)
                or abs((other.date - row.date).days) > days or not n26.compatible_receipts(row, other)
                or leg.units.currency != "EUR" or leg.units.number != -Decimal(proof["amount"])):
            raise conflict()
        other_leg, = [p for p in other.postings if p is not leg]
        decision = decisions.get(locators[id(other)]) or {}
        if (other_leg.account not in {account, *n26.UNCATEGORIZED}
                or decision.get("transfer_account") not in (None, "", account)
                or any(decision.get(k) for k in ("account", "repayment", "external_purpose", "borrowing", "prepaid", "refund", "durable"))):
            raise conflict()
        secured = other._replace(postings=[p if p is leg else p._replace(account=account) for p in other.postings],
                  tags=frozenset((set(other.tags or ()) - {"confirmation-needed"}) | {"transfer"}))
        edits[id(other)] = secured
        merges.append(dict(primary=secured, duplicates=[row], sources=sorted([source, bank_sources[id(row)]])))
    kept = [(s, edits.get(id(t), t)) for s, t in pairs if id(t) not in omitted]
    return kept, merges, deferred, reserved
