"""Assemble month navigation and workflow state from the selected read inputs."""
from pathlib import Path

from core import month_facts, periods
from core.month_facts import _ledger_first_month, _next_month


def is_closed(root, month, *, queries):
    return queries.month_reads.is_closed(root, month, periods.date.today())


def last_closed_month(root, *, queries):
    candidates = (month for month in queries.month_reads.known_months(root) if is_closed(root, month, queries=queries))
    return max(candidates, default=None)


def visible_months(root, *, queries):
    from datetime import timedelta
    from core import month_activity
    from core.application import managed_accounts
    from core.contracts.period import month_seq

    today = periods.date.today()
    through = today.replace(day=1) - timedelta(days=1)
    floor = reporting_floor(root, queries=queries)
    months = set(queries.month_reads.known_months(root)) | month_activity.prepaid_months(root, through, queries=queries)
    if not queries.observes_apply_status(root):
        # Managed accounts may have no upload, monthly journal or review yet.
        # Preserve the closure month, but never require a future month.
        current = today.strftime("%Y-%m")
        for account in managed_accounts.records(root):
            end = min(current, (account.get("closed_date") or current)[:7])
            months.update(month for month in month_seq(account["start_date"][:7], end)
                          if managed_accounts.period_bounds(account, month))
    return sorted(month for month in months if not floor or month >= floor)


def reporting_floor(root, *, queries):
    return (_ledger_first_month(root, policy_files=queries.report_files.policy_files)
            or queries.month_reads.first_reporting_month(root))


def current_month(root, *, state_for=None, queries):
    ""






    current, _ = month_index(root, state_for=state_for, queries=queries)
    return current


def month_index(root, *, queries, state_for=None):
    """Share the workbench destination between the full and compact lists.

    An interrupted first posting can precede the month's first ledger file.
    Include its marker even if ordinary month discovery cannot see it yet.
    """
    root = Path(root)
    months = visible_months(root, queries=queries)
    pending = queries.pending_apply_months(root)
    if pending:
        months = sorted(set(months).union(pending))
        current = pending[0]
    elif months:
        current = _first_open(months, lambda m: state_for(m)["state"] == "closed"
                              if state_for is not None else is_closed(root, m, queries=queries))
    else:
        current = reporting_floor(root, queries=queries)
    if current and current not in months:
        months.append(current)
    return current, months


def _first_open(months, closed):
    return next((month for month in months if not closed(month)), None) or _next_month(months[-1])


def navigation(root, *, queries, pending_funding=None):
    """Reuse the issued report destination without reconstructing closed months' write eligibility."""
    from urllib.parse import urlencode

    current, months = month_index(root, queries=queries)
    today = periods.date.today()
    rows = []
    for month in months:
        issuance = queries.month_reads.issuance_status(root, month, today)
        if issuance.closed:
            state = "closed"
            archive = issuance.formal
            issued = True
        else:
            detail = month_state(root, month, queries=queries, pending_funding=pending_funding)
            workflow = detail["workflow"]
            state, label = detail["state"], workflow["label"]
            issued = workflow["financial"]["has_issued"]
            archive = workflow["financial"].get("issued_archive")
            step = next((s for s in workflow["steps"] if s["step"] == workflow["recommended_step"] and s["viewable"]), None)
            href = step["href"] if step else f"/app/month/{month}"
        if issued:
            selection = {"month": month, "closing": "1"}
            if archive:
                selection["asof"] = archive
            href = "/app/statements?" + urlencode(selection)
            label = "已结账"
        rows.append(dict(month=month, state=state, label=label, href=href, issued_archive=archive))
    return dict(current_month=current, current=next((r for r in rows if r["month"] == current), None), months=rows)


def month_state(root, month, *, queries, pending_funding=None):
    facts = month_facts.collect(root, month, periods.date.today(), queries=queries)
    result = facts.inputs
    result["period"] = periods.period_eligibility(root, month, inputs=periods.eligibility_inputs(facts),
                                                  _files=facts.files, queries=queries)
    root_issue = queries.publication_write_issue(root)
    blocker = None
    # Status is readable during recovery. Funding and presentation require a
    # settled live ledger, even when this is another month's navigation row.
    if (not root_issue and not facts.files.issued and (facts.has_posted or result["source_completeness"].get("manual_only"))
            and not facts.posting_issue and result["period"]["can_close"]):
        from core.application.month_qualification import close_review_blocker

        blocker = close_review_blocker(root, month, queries=queries, pending_funding=pending_funding)
        if blocker:
            result["period"].update(can_close=False, reason=blocker["detail"])
    from core import month_workflow
    result["workflow"] = month_workflow.project(result, facts.sources.directory, facts=dict(
        has_posted=facts.has_posted, has_issued=facts.files.issued, issued_archive=facts.files.formal,
        extracted=facts.files.extracted, queue_exists=facts.files.queue_exists,
        unconfirmed_balances=facts.unconfirmed_balances, requires_preview=facts.requires_preview,
        identity_rechecks=facts.identity_rechecks, close_review_blocker=blocker,
        posting_issue=facts.posting_issue, root_issue=root_issue,
        active_run=queries.month_reads.active_run(root)))
    result["next_action"] = month_workflow.next_action(result["workflow"])
    return result
