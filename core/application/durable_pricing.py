"""Complete saved acquisition intents with observed rates outside write locks."""
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from core.application import saved_review, write_admission
from core.contracts import queue_identity, request_memo
from core.contracts.operation_paths import queue_path
from core.contracts.source_errors import SourceError
from core.domain import decision_rules, durable_fx, market_prices, prepayments, review_decisions
from core.review_catalog import decision_catalog


def _bound_quotes(document, *, exclude_prepaid=False):
    confirmed = {}
    for item in document.get("items", ()):
        decision = item.get("decision") or {}
        intent = review_decisions.acquisition_intent(decision)
        if intent and not (exclude_prepaid and intent == "prepaid"):
            for currency, quote in durable_fx.recorded_quotes(decision).items():
                confirmed[item["id"], currency] = (quote.get("basis"), quote.get("observed_on"), quote["rate"])
    return confirmed


def posting_due(root, month, document, *, queries, exclude_prepaid=False):
    """A successful quote phase can be resumed without re-fetching or re-review."""
    confirmed = _bound_quotes(document, exclude_prepaid=exclude_prepaid)
    if not confirmed:
        return False
    if month in queries.pending_apply_months(root) or not queries.month_reads.block_filled(root, month):
        return True
    registered = {}
    if not exclude_prepaid and any((item.get("decision") or {}).get("prepaid") for item in document.get("items", ())):
        from core.journal.core.data import Transaction

        for txn in queries.load(root).entries:
            record = prepayments.registration(txn) if isinstance(txn, Transaction) else None
            if record and record["source_month"] == month:
                for currency, quote in record["quotes"].items():
                    registered[record["source_item"], currency] = (quote.get("basis"), quote.get("observed_on"), quote["rate"])
    for row in queries.report_files.ledger_assets(root):
        if row.get("source_month") != month or not row.get("source_item"):
            continue
        if row.get("fx_components"):
            for component in row["fx_components"]:
                registered[row["source_item"], component["currency"]] = (
                    component.get("fx_basis"), component.get("fx_date"), component.get("rate"))
        else:
            registered[row["source_item"], row.get("original_ccy")] = (
                row.get("fx_basis"), row.get("fx_date"), row.get("fx_rate"))
    return any(registered.get(identity) != observation for identity, observation in confirmed.items())


def permits_apply_retry(root, month, stage, *, queries):
    """Reuse the normal same-month journal recovery for an interrupted close posting."""
    return (stage == "apply" or (stage in ("book", "close") and month in queries.pending_apply_months(root)
                                and bool(_bound_quotes(saved_review.saved_queue(root, month)))))


def _requests(root, month, document, *, queries, only_prepaid=False, only_items=None):
    from core.queue_projection import project

    projected = project(root, month, document, policy_files=queries.report_files.policy_files,
                        source_files=queries.correction_facts)
    current = projected["doc"]
    if current.get("_source_issues"):
        return {}, {}
    txns = dict(zip(queue_identity.txn_ids(projected["txns"]), projected["txns"]))
    rows = decision_catalog(root, month=month, doc=current, refund_files=queries.refund_files)
    pending, available, ambiguous = {}, {}, set()
    for item in current.get("items", ()):
        identity = item["id"]
        decision = item.get("decision") or {}
        txn = txns.get(identity)
        intent = review_decisions.acquisition_intent(decision)
        if (not intent or (only_prepaid and intent != "prepaid")
                or (only_items is not None and identity not in only_items)
                or item.get("covered_by") or identity in rows.approved_records):
            continue
        try:
            decision_rules.guard_description_group(item, txn)
            facts = (decision_rules.prepaid_eligibility(item, rows, txn) if intent == "prepaid"
                     else decision_rules.durable_eligibility(item, rows, txn))
            if intent == "prepaid":
                decision_rules.prepaid_terms(item, rows, txn, facts)
        except decision_rules.DecisionError:
            continue
        needed = []
        for request in durable_fx.quote_requests(facts, decision, txn.date):
            observed = durable_fx.recorded_observation(request, decision)
            if observed:
                origin = durable_fx.recorded_quotes(decision)[request.currency].get("provider") or "saved_quote"
            else:
                observed = rows.durable_rate(item, facts, txn, request)
                origin = "ledger_prices"
            if observed:
                existing = available.get(request)
                if existing and existing[:2] != observed:
                    ambiguous.add(request)
                available[request] = (*observed, origin)
            else:
                needed.append(request)
        if needed:
            pending[identity] = tuple(needed)
    return ({key: value for key, value in pending.items() if ambiguous.isdisjoint(value)},
            {key: value for key, value in available.items() if key not in ambiguous})


def _historic_observations(requests, fetch):
    by_day = defaultdict(list)
    for request in requests:
        if request.requested_on <= date.today() and all(
            len(ccy) == 3 and ccy.isascii() and ccy.isalpha() and ccy.isupper()
            for ccy in (request.currency, request.base)
        ):
            by_day[request.requested_on].append(request)
    observations = {}
    for day, wanted in sorted(by_day.items()):
        symbols = sorted({ccy for row in wanted for ccy in (row.currency, row.base)} - {market_prices.REFERENCE_CURRENCY})
        try:
            on, values = fetch(day.isoformat(), currencies=symbols)
        except (SourceError, OSError, ValueError):
            continue
        if not durable_fx.is_observation(day, on):
            continue
        for request in wanted:
            try:
                numerator = Decimal(str(values[request.currency]))
                denominator = Decimal(str(values[request.base]))
                if not all(value.is_finite() and value > 0 for value in (numerator, denominator)):
                    continue
                rate = (numerator / denominator).quantize(Decimal("0.00000001"))
            except (InvalidOperation, KeyError, TypeError, ValueError):
                continue
            if rate > 0:
                observations[request] = (on, rate, "frankfurter")
    return observations


def pending_requests(root, month, document, *, queries, item_ids):
    """Describe the missing observations for the pending saved decisions."""
    pending, _ = _requests(root, month, document, queries=queries, only_items=item_ids)
    return {(request.requested_on.isoformat(), request.currency, request.base, request.basis)
            for values in pending.values() for request in values}


def complete(root, month, *, files, queries, fetch, only_prepaid=False, candidate_permit=None, only_items=None):
    """Persist observed rates for exactly the current saved intent and source."""
    from core.application.corrections import guard_closed
    from core.refund_scope import read_scope

    root = Path(root).resolve(strict=True)
    path = queue_path(root, month)
    if candidate_permit is not None:
        if write_admission.current_permit(root) is not candidate_permit:
            raise ValueError("acquisition pricing requires the current candidate permit")
    elif write_admission.controlled(root):
        return False
    if not files.exists(path):
        return False
    # Do not take a write scope for months without acquisitions.
    if not any(review_decisions.acquisition_intent(item.get("decision"))
               for item in saved_review.saved_queue(root, month).get("items", ())):
        return False
    with files.write_scope(root), request_memo.fresh(), read_scope():
        guard_closed(root, [month], queries=queries)
        rev = saved_review.revision_for(root, month)
        pending, observations = _requests(root, month, files.read_fresh(path), queries=queries, only_prepaid=only_prepaid, only_items=only_items)
    if not pending:
        return False
    missing = {request for requests in pending.values() for request in requests} - observations.keys()
    if missing and fetch is not None:
        observations.update(_historic_observations(missing, fetch))
    if not observations:
        return False

    with files.write_scope(root), request_memo.fresh(), read_scope():
        guard_closed(root, [month], queries=queries)
        if saved_review.revision_for(root, month) != rev:
            return False
        document = files.read_fresh(path)
        checked, local = _requests(root, month, document, queries=queries, only_prepaid=only_prepaid, only_items=only_items)
        changed = False
        for item in document.get("items", ()):
            identity = item["id"]
            needed = pending.get(identity)
            if needed is None or checked.get(identity) != needed:
                continue
            obtained = {request: local.get(request) or observations.get(request) for request in needed}
            if not all(obtained.values()):
                continue
            decision = item['decision']
            saved = durable_fx.recorded_quotes(decision)
            updated = {request.currency: durable_fx.quote_record(request, *observation)
                       for request, observation in obtained.items()}
            quotes = {**saved, **updated}
            decision[durable_fx.FIELD] = (next(iter(quotes.values())) if len(quotes) == 1
                                         else {'basis': needed[0].basis, 'quotes': quotes})
            changed = True
        if changed:
            files.write(path, document)
    return changed
