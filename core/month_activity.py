"""Financial activity across handwritten sections and approved source changes."""


def effective_activity(root, month, *, queries):
    return queries.month_reads.observed_activity(
        root, month, "month-effective-activity",
        lambda selected: has_effective_activity(selected, month, queries=queries),
    )


def manual_activity(root, month, *, queries):
    return queries.month_reads.manual_activity(root, month)


def effective_source_activity(root, month, *, queries):
    return queries.month_reads.observed_activity(
        root, month, "month-effective-source-activity",
        lambda selected: has_source_activity(selected, month, queries=queries),
    )


def has_source_activity(root, month, *, queries):
    """Accounting-month presence may live in another source-month auto block."""
    owned = queries.month_reads.source_activity_owners(root, month)
    if not owned:
        return False
    from core.journal.core import data
    return any(isinstance(t, data.Transaction) and str(t.date)[:7] == month
               and ((t.meta or {}).get("source_entry_id"), (t.meta or {}).get("source_correction_revision")) in owned
               for t in queries.load(root).entries)


def _prepayment_entries(root, *, queries):
    from core.journal.core.data import Transaction
    from core.account_declarations import list_accounts
    from core.domain import prepayments

    if queries.pending_apply_months(root):
        return ()
    if not any(row["account"] == prepayments.ACCOUNT for row in list_accounts(root)):
        return ()
    return tuple(txn for txn in queries.load(root).entries
                 if isinstance(txn, Transaction) and (txn.meta or {}).get(prepayments.META))


def prepaid_activity(root, month, *, queries):
    from core.domain.prepayments import due_in

    return queries.month_reads.observed_activity(
        root, month, "month-prepaid-activity",
        lambda selected: any(due_in(txn, month) for txn in _prepayment_entries(selected, queries=queries)),
    )


def prepaid_months(root, through, *, queries):
    from core.domain.prepayments import releases

    return queries.month_reads.observed_activity(root, through.isoformat(), "months-prepaid-scheduled",
        lambda selected: {day.strftime("%Y-%m") for txn in _prepayment_entries(selected, queries=queries)
                          for day, _, _, _ in releases(txn, through)})


def has_open_valuation_position(root, month, *, queries):
    """A held investment may require month-end measurement even with no new cash flow."""
    from core.account_declarations import list_accounts
    from core.contracts.period import month_window
    from core.domain import accounting_policy, report_totals

    if queries.pending_apply_months(root):
        return False
    policy = queries.report_files.policy_files.optional_projection(root) or {}
    measured = set(accounting_policy.unit_cost(policy)) | set(accounting_policy.snapshot(policy))
    if not measured or not any(row["account"] in measured for row in list_accounts(root)):
        return False
    _, cutoff = month_window(month)
    balances = report_totals.account_balances(queries.load(root).entries, cutoff, accounting_policy.currencies(policy))
    return any(any(balances.get(account, {}).values()) for account in measured)


def has_effective_activity(root, month, *, queries):
    return (has_source_activity(root, month, queries=queries) or prepaid_activity(root, month, queries=queries)
            or has_open_valuation_position(root, month, queries=queries))
