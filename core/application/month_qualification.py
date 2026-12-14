"""Read one review snapshot per phase. Never carry permission across a write."""
from dataclasses import dataclass

from core.contracts.month_admission import (
    account_blocker, posting_blocker, required_accounts, review_blocker, review_blockers, valuation_at_close,
)
from core.contracts.errors import CloseError


def account_status(root, month, *, queries):
    ""
    from core.application import account_reconciliation
    if queries.observes_apply_status(root):
        # The interrupted posting owns the ledger. Its separate recovery gate
        # remains authoritative until a fresh post-recovery observation.
        return {}
    return account_reconciliation.status(root, month, queries=queries)


def require_account_review(root, month, *, queries, publication=False):
    """Reread on the selected physical root, including a correction candidate."""
    from core.contracts import request_memo
    with request_memo.fresh():
        current = account_status(root, month, queries=queries)
        if issue := account_blocker(current):
            raise CloseError(issue["detail"])
        if publication and required_accounts(current):
            from core import source_status
            scope = source_status.completeness(root, month, queries=queries, for_admission=True,
                                               reconciliation=current)
            if not scope["can_close"]:
                issue = next(row for row in scope["blockers"] if "close" in row["stages"])
                raise CloseError(issue["detail"])
            if issue := queries.month_reads.posting_issue(root, month):
                raise CloseError(issue["detail"])
            if issue := _manual_link_issue(root, month, queries=queries):
                raise CloseError(issue["detail"])
        return current


def _manual_link_issue(root, month, *, queries):
    from core.source_review import notices
    return next(iter(notices(root, month, queries=queries)), None)


@dataclass(frozen=True)
class Review:
    unresolved: int
    pending: list
    rechecks: list
    decision_kinds: dict[str, str | None]

    def counts(self):
        prepaid = sum(bool((item.get("decision") or {}).get("prepaid")) for item in self.pending)
        return dict(unresolved=self.unresolved, pending_valuation=len(self.pending),
                    **({"prepaid_valuation": prepaid} if prepaid else {}))

    def blocker(self):
        return next(review_blockers(self.unresolved, self.rechecks), None)

    def require_confirmed(self):
        from core.review_query import require_review_targets
        require_review_targets(self.rechecks)
        if issue := self.blocker():
            raise CloseError(issue["detail"])


def check_review(document, *, root=None, refund_files=None, rows=None, txns=None, identify=True):
    """Use existing projections when posting, or resolve the saved queue once."""
    from core.review_query import unresolved_items

    pending, targets, decision_kinds = [], [], {}
    items = unresolved_items(document, root=root, rows=rows, txns=txns, refund_files=refund_files,
                             pending_valuation=pending, identity_rechecks=targets if identify else None,
                             decision_kinds=decision_kinds)
    return Review(len(items), pending, targets, decision_kinds)


def pricing_due(root, month, document, review, issue, *, queries):
    """Evaluate the sole ordinary close-time posting exception against current inputs."""
    from core.application import durable_pricing

    due = durable_pricing.posting_due(root, month, document, queries=queries, exclude_prepaid=True)
    if not review.pending and not due:
        return False
    files = queries.month_reads.read_files(root, month)
    return valuation_at_close(
        {**review.counts(), "valuation_posting_due": due},
        extracted=files.extracted, issued=files.issued, blocked_manual=files.blocked_manual,
        stale_extract=False, posting_issue=issue)


def close_review_blocker(root, month, *, queries, pending_funding=None, strict=False):
    """Return one actionable result. A funding gap takes priority over presentation."""
    from core.application.month_review_issues import pending_presentation

    funding = pending_funding(root, month) if pending_funding is not None else []
    presentation = [] if funding else pending_presentation(root, month, queries=queries, strict=strict)
    return review_blocker(funding, presentation)


def command_blocker(root, month, stage, *, queries, pending_funding):
    """Reject known blockers at startup. Workers requalify after acquiring ownership."""
    from core.application.saved_review import saved_queue

    document = saved_queue(root, month)
    review = check_review(document, root=root, refund_files=queries.refund_files)
    if stage != "close" or review.unresolved:
        return review.blocker()
    issue = queries.month_reads.posting_issue(root, month)
    pricing = pricing_due(root, month, document, review, issue, queries=queries)
    if blocker := posting_blocker(issue, pricing=pricing):
        if blocker["code"] == "investment_funding_posting_required":
            return {**blocker, "target": "apply_investment_funding"}
        return blocker
    current = account_status(root, month, queries=queries)
    if blocker := account_blocker(current):
        return blocker
    if required_accounts(current) and (link := _manual_link_issue(root, month, queries=queries)):
        return link
    if not pricing and not queries.month_reads.has_issued(root, month):
        return close_review_blocker(root, month, queries=queries, pending_funding=pending_funding)
    return None
