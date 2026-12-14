"""Formal local rate lookup for an independently authored prepayment."""
from core.domain.market_prices import latest_cached_rate


def local_quote(root, request, *, queries):
    quotes = queries.refund_files.acquisition_quotes(root)
    observation = latest_cached_rate(quotes, request.currency, request.base, request.requested_on)
    return observation if observation and observation[0] == request.requested_on.isoformat() else None


def preview(root, payload, *, queries):
    """Validate the manual expense locally without saving, fetching or opening accounts."""
    from core import entry_records
    from core.domain import prepayments

    fields = {"date", "amount", "currency", "account_id", "sub_account", "prepaid", "kind"}
    if (not isinstance(payload, dict) or set(payload) - fields or payload.get("kind") != "expense"
            or not isinstance(payload.get("prepaid"), dict)):
        raise entry_records.EntryError("请提供单笔支出和分摊计划。", field="prepaid")
    item = entry_records.normalize_manual(
        root, payload, policy_files=queries.report_files.policy_files,
        quote_lookup=lambda book, request: local_quote(book, request, queries=queries))
    summary = prepayments.preview({"cost": item["prepaid_cost"], "currency": item["prepaid_currency"]},
                                  item["prepaid"])
    return prepayments.plan(summary, item["date"][:7])
