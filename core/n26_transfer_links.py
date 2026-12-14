"""Show current eligible vouchers and record an explicit bank-row selection."""
from pathlib import Path
from uuid import uuid4

from core import n26_reconciliation as n26
from core.adapters.json_files import atomic_json
from core.contracts import queue_identity
from core.contracts.source_bindings import transaction_revision
from core.contracts.source_evidence import digest
from core.domain.review_decisions import has_decision
from core.account_declarations import cash_of
from core.matching_facts import cash_leg, TRANSFER_WINDOW_DAYS
from core.n26_link_records import (
    _bridge_row, conflict, document, group_keys, managed_hops, path_for, row_keys, saved_links, statement_revision,
)


def available(root, month, statement, posted, refs, own, *, queries, active_bridges=None):
    from core.application.month_inputs import parse_extracted
    from core.contracts.source_formats import with_sources

    candidates = n26.transfer_candidates(statement.rows, posted, statement.account, own, TRANSFER_WINDOW_DAYS)
    chosen = document(root, month)["choices"]
    revision = statement_revision(statement)
    raw_path = Path(root) / "ledger" / f"extracted-{month}.bean"
    from core.application.saved_review import queue_decisions, saved_queue
    review = saved_queue(root, month)
    txns = parse_extracted(raw_path)
    if review.get('transfer_bridges'):
        from core.source_identity_index import published_memberships
        from core.source_membership import attach
        membership = published_memberships(root, month, raw_path, txns, source_reads=queries.source_reads)
        if membership is not None:
            txns = [attach(t, records) for t, records in zip(txns, membership, strict=True)]
    raw = queue_identity.order_collisions(with_sources(txns, queries.month_reads.extracted_sections(raw_path)))
    raw_keys = group_keys(raw)
    raw_ids = queue_identity.txn_ids([t for _, t in raw])
    ids = row_keys(statement.rows)
    managed = managed_hops(review, raw, raw_ids, for_reservation=True)
    voucher_hops = {hop[1]['locator']: hop for hop in managed.values()}
    managed_vouchers = {k for k, ref in enumerate(refs) if ref['source'] == 'bill' and ref['entry_id'] in voucher_hops}
    if managed_vouchers and active_bridges is None:
        from core.queue_projection import project
        active_bridges = project(root, month, policy_files=queries.report_files.policy_files,
                                 source_files=queries.correction_facts).get('active_bridges', {})
    active_bridges = active_bridges or {}
    reserved_rows = {i for i, row in enumerate(statement.rows)
                     if any(_bridge_row(hop, row, TRANSFER_WINDOW_DAYS) for hop in managed.values())}
    authored_decisions = queue_decisions(root, month)
    bank_decisions = {key: authored_decisions.get(tid) or {} for key, tid in zip(
        row_keys([t for _, t in raw if n26.bank_row(t)]), [tid for (_, t), tid in zip(raw, raw_ids) if n26.bank_row(t)])}
    proofs = {}
    for i, indices in candidates.items():
        for k in indices:
            if has_decision(bank_decisions.get(ids[i]) or {}):
                continue
            ref, booked = refs[k], posted[k]
            if ref["month"] != month or ref.get("source_month", month) != month:
                continue
            counter = n26.transfer_counter(booked, statement.account, "EUR", own)
            hop = voucher_hops.get(ref['entry_id']) if k in managed_vouchers else None
            if (i in reserved_rows and hop is None) or (hop and (
                    (active_bridges.get(ref['entry_id']) or {}).get('token') != hop[0]['token']
                    or not _bridge_row(hop, statement.rows[i], TRANSFER_WINDOW_DAYS))):
                continue
            if ref["source"] == "bill":
                matches = [n for n, (source, txn) in enumerate(raw)
                           if not n26.bank_row(txn) and (txn is hop[2] if hop else raw_ids[n] == ref['entry_id']) and cash_leg(txn)
                           and cash_leg(txn).account == counter
                           and cash_leg(booked) and cash_leg(booked).account == counter
                           and cash_leg(txn).units == cash_leg(booked).units
                           and (not booked.meta.get("source_file") or source == booked.meta["source_file"])]
                if len(matches) != 1:
                    continue
                peer = raw_keys[matches[0]]
            else:
                authored, errors = queries.source_reads.authored_month(root, month)
                if errors:
                    continue
                records = [t for t in authored if t.date == booked.date and t.payee == booked.payee
                           and t.narration == booked.narration and n26.transfer_counter(
                               t, statement.account, "EUR", own) == counter
                           and n26.amount_on(t, statement.account, "EUR") == n26.amount_on(booked, statement.account, "EUR")
                           and (t.meta or {}).get("manual_id") == (booked.meta or {}).get("manual_id")]
                if len(records) != 1:
                    continue
                peer = transaction_revision(records[0])
            proofs[(ids[i], ref["locator"])] = dict(
                kind='bridge_bill' if hop else 'bill' if ref['source'] == 'bill' else 'manual', peer=peer, counter=counter,
                amount=str(n26.amount_on(booked, statement.account, "EUR")), currency="EUR",
                voucher_ref=ref, statement_revision=revision, account=statement.account,
                bank_date=str(statement.rows[i].date), bank_payee=statement.rows[i].payee,
                **(dict(bridge_intent=hop[0]['token'], account_id=hop[0]['bridge']['account_id']) if hop else {}))
    return ids, revision, chosen, proofs, managed_vouchers, reserved_rows


def select(root, month, body, *, queries):
    from core import n26_binding
    from core.application.saved_review import saved_queue
    from core.voucher_resolution import refs_for_month

    withdrawal = isinstance(body, dict) and body.get("voucher_ref") is None
    keys = {"statement_revision", "bank_row_id", "voucher_ref"}
    if withdrawal:
        keys.add("previous_peer")
    if (not isinstance(body, dict) or set(body) != keys or not isinstance(body["bank_row_id"], str)
            or not isinstance(body["statement_revision"], str)
            or (withdrawal and not isinstance(body["previous_peer"], str))
            or (not withdrawal and not isinstance(body["voucher_ref"], dict))):
        raise conflict("请选择该行当前列出的 N26 对侧凭证。")
    if queries.month_reads.has_issued(root, month):
        raise conflict("已发行月份须通过更正草稿处理。")
    if not saved_queue(root, month).get("n26_statement_present"):
        raise conflict()
    statement = n26.read_statement(Path(root) / "ledger" / f"extracted-{month}.bean", month)
    binding = n26_binding.get_binding(root)
    if (not binding or binding.get("iban_digest") != statement.opening.meta.get("n26_iban_digest")
            or binding.get("account_id") != statement.opening.meta.get("source_account_id")
            or binding.get("account") != statement.account or binding.get("start_month", month) > month):
        raise conflict("请先核对本户 N26 账户。")
    if withdrawal:
        # The old peer can be gone entirely. Compare the full choice actually seen
        # by this reader without re-resolving a vanished or rebooked voucher.
        key = body["bank_row_id"]
        choices = document(root, month)["choices"]
        choice = choices.get(key)
        if (not choice or choice.get("account") != statement.account
                or body["statement_revision"] != statement_revision(statement)
                or body["previous_peer"] != digest(choice)):
            raise conflict("这条 N26 关联或已采用的结单已更新，请刷新后再撤销。")
        remaining = {k: value for k, value in choices.items() if k != key}
        atomic_json(path_for(root, month), {"version": 1, "choices": remaining})
        return {"ok": True, "reextract": True}
    attached = refs_for_month(root, month, queries=queries)
    refs = [ref for ref, _ in attached]
    posted = [txn for _, txn in attached]
    own = n26.other_owned_accounts(root, cash_of(root), queries.source_reads)
    ids, rev, choices, proofs, _, _ = available(root, month, statement, posted, refs, own, queries=queries)
    key = body["bank_row_id"]
    if rev != body["statement_revision"] or key not in ids:
        raise conflict()
    ref = body["voucher_ref"]
    proof = proofs.get((key, str(ref.get("locator", ""))))
    if not proof or proof["voucher_ref"] != ref:
        raise conflict()
    saved = choices.get(key)
    if saved and all(saved.get(k) == v for k, v in proof.items()):
        return {"ok": True, "reextract": True}
    candidates = n26.transfer_candidates(statement.rows, posted, statement.account, own, TRANSFER_WINDOW_DAYS)
    if proof['kind'] != 'bridge_bill' and ids.index(key) in n26.unique_transfers(candidates) and key not in choices:
        raise conflict("该双边划转已有唯一匹配，请重新读取。")
    if any(k != key and item["peer"] == proof["peer"] and item["statement_revision"] == rev for k, item in choices.items()):
        raise conflict("该对侧凭证已用于另一笔 N26 交易，请重新选择。")
    # A withdrawn choice followed by a fresh, identical selection is a new intent.
    # Its token must reject a delayed withdrawal submitted by an older reader.
    atomic_json(path_for(root, month), {"version": 1, "choices": {**choices, key: {**proof, "choice_id": uuid4().hex}}})
    return {"ok": True, "reextract": True}


def review_statement(root, month, statement, entries, *, queries, projection):
    view = n26.statement_view(root, month, statement, entries, queries=queries, projection=projection)
    view["saved_links"] = saved_links(root, month, statement)
    if projection is None:
        # No reliable projected postings until the stale selection is removed.
        view.update(book_closing=None, closing_difference=None, movements_agree=False, matched_count=0,
                    matches=[], conflicts=[], statement_revision=statement_revision(statement))
        return view
    own = n26.other_owned_accounts(root, cash_of(root), queries.source_reads)
    from core.voucher_resolution import refs_for_month
    vouchers = refs_for_month(root, month, queries=queries) if statement.rows else []
    posted = [t for _, t in vouchers]
    candidates = n26.transfer_candidates(statement.rows, posted, statement.account, own, TRANSFER_WINDOW_DAYS)
    refs = [ref for ref, _ in vouchers]
    ids, revision, choices, proofs, managed_vouchers, reserved_rows = available(
        root, month, statement, posted, refs, own, queries=queries,
        active_bridges=projection.get('active_bridges', {}))
    from core.application.saved_review import saved_queue
    consumed = bool(choices) and saved_queue(root, month).get("n26_transfer_links_revision") == digest(choices)
    reserved = {}
    for i, key in enumerate(ids):
        chosen = choices.get(key) or {}
        hits = [k for k in candidates.get(i, ()) if chosen.get("statement_revision") == revision and
                (proof := proofs.get((key, vouchers[k][0]["locator"]))) and proof["peer"] == chosen.get("peer")]
        if consumed and len(hits) == 1:
            reserved[i] = hits[0]
    remaining = {i: [k for k in picks if k not in reserved.values() and k not in managed_vouchers]
                 for i, picks in candidates.items() if i not in reserved and i not in reserved_rows}
    matched = {**reserved, **n26.unique_transfers(remaining)}
    view["statement_revision"] = revision
    view["conflicts"] = [
        dict(date=str(statement.rows[i].date), payee=statement.rows[i].payee or "",
             amount=str(n26.amount_on(statement.rows[i], statement.account, "EUR")),
             bank_row_id=ids[i], selected_voucher_ref=(choices.get(ids[i]) or {}).get('voucher_ref'),
             **({'explicit_required': True} if i in reserved_rows else {}),
             candidates=[dict(date=str(posted[k].date), counterpart_account=n26.transfer_counter(
                posted[k], statement.account, 'EUR', own), voucher_ref=vouchers[k][0]) for k in picks
                         if (proof := proofs.get((ids[i], vouchers[k][0]['locator']))) and not (
                             proof['kind'] == 'bridge_bill' and any(other != ids[i] and saved.get('peer') == proof['peer']
                                 and saved.get('statement_revision') == revision for other, saved in choices.items()))])
        for i, picks in candidates.items() if picks and (i not in matched or (not consumed and ids[i] in choices))]
    view["matches"] = [
        dict(date=str(statement.rows[i].date), payee=statement.rows[i].payee or "",
             amount=str(n26.amount_on(statement.rows[i], statement.account, "EUR")),
             counterpart_account=n26.transfer_counter(posted[k], statement.account, "EUR", own),
             voucher_ref=vouchers[k][0])
        for i, k in matched.items()]
    view["matched_count"] = len(matched)
    return view
