"""Hold unusual market observations for an explicit, root-bound review."""
from datetime import date
from decimal import Decimal

from core import prices_refresh
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import correction_digest

_APPROVAL = " approved-review:"
_STALE = "这笔行情或旧价格已有变化，请重新刷新行情。"


def _pair(row):
    return row["symbol"], row["quote"]


def _history_revision(history):
    return correction_digest([(day, str(price)) for day, price in history])


def update_offers(document, plan, quotes, history, day, *, ledger, latest_issued):
    offers = {**document}
    providers = getattr(quotes, "providers", {})
    warnings = []
    for warning in plan["warnings"]:
        pair = _pair(warning)
        if pair not in providers:
            warnings.append(warning)
            continue
        observed, value = quotes[pair]
        row = {**warning, "date": observed, "new_price": str(value), "provider": providers[pair],
               "ledger": ledger, "price_revision": _history_revision(history.get(pair, ()))}
        if observed <= warning["old_date"]:
            warnings.append(warning)
            continue
        key = "/".join(pair)
        identity = correction_digest(row)
        old = offers.get(key, {})
        row.update(review_id=identity, collected_on=day,
                   decision=old.get("decision") if old.get("review_id") == identity else None)
        offers[key] = row
        warning.update(date=observed, provider=row["provider"])
        if row["decision"] != "keep":
            warnings.append({**warning, **_public(row, latest_issued)})
    plan["warnings"] = warnings
    return offers


def _public(row, latest_issued):
    fields = ("review_id", "symbol", "quote", "date", "new_price", "old_date", "old_price", "provider", "deviation")
    return {**{name: row[name] for name in fields},
            "can_accept": row["date"][:7] > (latest_issued or ""),
            "issued": row["date"][:7] <= (latest_issued or "")}


def _approvals(text):
    return {line.split(_APPROVAL, 1)[1] for line in text.splitlines()
            if line.partition(";")[2].startswith(" auto" + _APPROVAL)}


def _current(row, ledger, history, day):
    return (row["ledger"] == ledger and row["collected_on"] == day
            and _history_revision(history.get(_pair(row), ())) == row["price_revision"]
            and row["old_date"] < row["date"] <= day
            and Decimal(row["new_price"]).is_finite() and Decimal(row["new_price"]) > 0)


def outstanding(document, text, *, ledger, day, latest_issued):
    existing = prices_refresh.parse_existing(text)
    approved = _approvals(text)
    return [_public(row, latest_issued) for _, row in sorted(document.items())
            if not row.get("decision") and row["review_id"] not in approved and _current(row, ledger, existing, day)]


def decide(document, text, identity, decision, *, ledger, day, latest_issued, provider_for):
    """Return an idempotent receipt and at most one new byte stream to publish."""
    selected = next(((key, row) for key, row in document.items() if row["review_id"] == identity), None)
    if selected is None:
        raise CorrectionError(_STALE, code="market_quote_stale", status=409)
    key, row = selected
    if row["ledger"] != ledger:
        raise CorrectionError(_STALE, code="market_quote_stale", status=409)
    if identity in _approvals(text):
        if decision == "accept":
            return None, None
        raise CorrectionError("这笔行情已采用。", code="market_quote_already_reviewed", status=409)
    if row["decision"] == "keep":
        if decision == "keep":
            return None, None
        raise CorrectionError("已保留原价，请重新刷新后核对新观察。", code="market_quote_already_reviewed", status=409)
    existing = prices_refresh.parse_existing(text)
    if (not _current(row, ledger, existing, day)
            or provider_for(_pair(row)) != row["provider"]):
        raise CorrectionError(_STALE, code="market_quote_stale", status=409)
    if decision == "keep":
        return {**document, key: {**row, "decision": "keep"}}, None
    if not _public(row, latest_issued)["can_accept"]:
        raise CorrectionError("该报价属于已发行期间，请先预览行情更正。", code="issued_period", status=409)
    new_day = date.fromisoformat(row["date"]).isoformat()
    line = prices_refresh.format_line(new_day, row["symbol"], row["new_price"], row["quote"])
    return None, line + _APPROVAL + identity
