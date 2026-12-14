"""Admission for an issued report that lacked required market evidence."""
from core.contracts.errors import CorrectionError
from core.contracts.period import correction_month, month_last_day
from core.currency_coverage import missing_market_quotes


MARKET_REVIEW = "market_review"


def missing_basis(root, month, *, queries):
    month = correction_month(month)
    archive = queries.month_reads.formal_archive(root, month)
    if not archive:
        raise CorrectionError("只有已正式发行的月份可以重核月末行情。", "month", "market_review_unissued", 409)
    frozen, _issued = queries.report_files.issued_source(root, month, archive)
    entries = queries.load(frozen).entries
    pairs = missing_market_quotes(frozen, entries, month_last_day(month),
                                  policy_files=queries.report_files.policy_files)
    if not pairs:
        raise CorrectionError("该版报表所需的月末市场行情已有依据。", "month", "market_review_not_required", 409)
    return dict(archive=archive, pairs=[list(pair) for pair in sorted(pairs)])


def requested_month(draft):
    operations = draft.get("operations") or []
    if not draft.get("_legacy") and len(operations) == 1 and operations[0]["type"] == MARKET_REVIEW:
        return operations[0]["month"]
    return None


def added_evidence(before_entries, after_entries):
    """Expose newly staged quote facts using the exact Decimal plan inputs."""
    from core.journal.core.data import Price

    def observations(entries):
        return {(entry.date.isoformat(), entry.currency, entry.amount.currency, entry.amount.number)
                for entry in entries if isinstance(entry, Price)}

    added = observations(after_entries) - observations(before_entries)
    return [dict(date=day, symbol=symbol, quote=quote, rate=format(rate, "f"))
            for day, symbol, quote, rate in sorted(added)]
