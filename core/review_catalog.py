"""Assemble the complete, physical-root decision evidence used by reads and writes."""
from datetime import date
from functools import lru_cache

from core.domain.decision_rules import DecisionError
from core.domain import accounting_policy, durable_fx, market_prices
from core.application.refund_queries import RefundLinkError, resolve_original
from core.review_inputs import account_catalog
from core.approved_financial_facts import records_for


def decision_catalog(root, *, month=None, doc=None, memoize_refunds=False, refund_files):
    """Provide a fresh physical-root refund lookup only to full decision validation."""

    def find_original(item, original, txn):
        source_month = month or str(item.get("date") or getattr(txn, "date", ""))[:7]
        try:
            return resolve_original(root, source_month, item.get("id"), original, txn=txn, doc=doc, files=refund_files)
        except RefundLinkError as exc:
            code = {"stale": "refund_source_stale",
                    "refund_exceeds_original": "refund_capacity_conflict"}.get(exc.code, exc.code)
            raise DecisionError(str(exc), exc.field, code) from None

    rows = account_catalog(root,month=month,find_original=find_original,memoize_refunds=memoize_refunds,
                           policy_files=refund_files.policy_files,
                           approved_records=records_for(root,month,read_approved=refund_files.approved_document))

    @lru_cache(maxsize=None)
    def durable_policy(purchase_month):
        document, changes = refund_files.policy_files.pair(root, missing_projection=True)
        return accounting_policy.effective(purchase_month, document, changes)

    @lru_cache(maxsize=1)
    def durable_quotes():
        return refund_files.acquisition_quotes(root)

    @lru_cache(maxsize=None)
    def durable_rate(request):
        if request.basis == durable_fx.MONTH_END:
            return market_prices.observed_month_end_rate(
                durable_quotes(), request.currency, request.base, request.requested_on)
        return None

    @lru_cache(maxsize=None)
    def durable_estimate(original, base):
        return market_prices.latest_cached_rate(durable_quotes(), original, base, date.today())

    @lru_cache(maxsize=1)
    def posted_assets():
        by_source = {}
        for row in refund_files.ledger_assets(root):
            identity = (row.get("source_month"), row.get("source_item"))
            if all(identity):
                by_source.setdefault(identity, []).append(row)
        return by_source

    def purchase_rate(item, facts, txn, request):
        recorded = posted_assets().get((month or str(txn.date)[:7], item.get("id")), ())
        if len(recorded) == 1 and isinstance(recorded[0].get("source_registration"), dict):
            observation = durable_fx.posted_observation(request, facts, recorded[0]["source_registration"], txn.date)
            if observation is not None:
                return observation
        return durable_rate(request)

    rows.durable_policy = durable_policy
    rows.durable_rate = purchase_rate
    rows.durable_estimate = durable_estimate
    rows.durable_start = refund_files.first_reporting_month(root)
    return rows
