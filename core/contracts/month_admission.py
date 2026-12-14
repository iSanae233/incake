"""Apply the normal period guard to current issued evidence."""
from core.contracts.errors import CorrectionError, PeriodError
from core.contracts.period import calendar_at
from core.contracts.request_memo import fresh


def required_accounts(reconciliation):
    return [row for row in reconciliation.get("accounts", ()) if row.get("required") is True]


def account_blocker(reconciliation):
    if reconciliation.get('manual_csv_pending'):
        return {**reconciliation['manual_csv_pending'], 'target':'balances'}
    if not required_accounts(reconciliation):
        return None
    blockers = reconciliation.get("blockers") or []
    if blockers:
        return {**blockers[0], "target": "balances"}
    if reconciliation.get("complete") is not True:
        return dict(code="account_reconciliation_required", detail="请先完成本期账户核对。", target="balances")
    return None


def identity_recheck_message(targets):
    return f"识别后有 {len(targets)} 笔记录需要重新核对用途，请在核对清单确认。"


def unresolved_message(count):
    return f"还有 {count} 笔记录需要核对。"


def review_blockers(unresolved, identity_rechecks):
    """Expose the same reason codes to workflow actions and command admission."""
    if identity_rechecks:
        yield dict(code="source_identity_recheck",
                   detail=identity_recheck_message(identity_rechecks),
                   review_targets=identity_rechecks)
    remaining = unresolved - len(identity_rechecks)
    if remaining > 0:
        yield dict(code="entries_unconfirmed", detail=unresolved_message(remaining))


def valuation_at_close(counts, *, extracted, issued, blocked_manual, stale_extract, posting_issue):
    """Only confirmed durable pricing can authorize posting during ordinary close."""
    return bool((counts.get("pending_valuation", 0) > counts.get("prepaid_valuation", 0)
                 or counts.get("valuation_posting_due"))
                and extracted and not issued and not blocked_manual and not stale_extract
                and (posting_issue or {}).get("code") != "investment_funding_posting_required")


def posting_blocker(issue, *, pricing=False, extracted=False, posted=True):
    """Only the pricing phase may defer missing or superseded posting evidence."""
    if pricing and (issue or {}).get("code") in {"posting_required", "posting_outdated"}:
        return None
    if not issue and extracted and not posted and not pricing:
        return dict(code="posting_required", detail="识别结果尚未入账，请先核对并确认入账。")
    return issue


def review_blocker(funding_issues, presentation_issues):
    """First-issue report classification and funding remedies, in priority order."""
    if funding_issues:
        candidates = any(item["candidate_ids"] for item in funding_issues)
        return dict(code="investment_funding_required",
                    detail="还有购股记录需要确认实际出资。" if candidates else "投资账户现金仍有缺口，请核对现金流水、交收和期末余额。",
                    target="investment_funding" if candidates else "balances")
    if presentation_issues:
        return dict(code="presentation_review_required", detail="还有项目需要确认列报依据。", target="presentation_review")
    return None


@fresh()
def require_ended(month, *, today):
    value = calendar_at(month, today)
    if value['phase'] != 'ended':
        raise PeriodError(f"本期尚未结束，请先确认入账；正式月结最早为 {value['earliest_close_on']}。")


@fresh()
def require_apply_period(root, month, *, today, has_issued, controlled):
    allowed = controlled(root)
    require_unissued(root, month, has_issued=has_issued, controlled=controlled)
    if calendar_at(month, today)['phase'] == 'future' and not allowed:
        raise PeriodError('尚未进入所选月份，暂不能提前确认入账。')


@fresh()
def require_unissued(root, month, *, has_issued, controlled):
    if not controlled(root) and has_issued(root, month):
        raise CorrectionError(
            '本期已出具报表。请查看本期结果。',
            field='month', code='correction_required', status=409,
            closed_months=[month], href=f'/app/statements?month={month}',
            adopt_legacy={'months': [month]})


@fresh()
def require_stage(root, month, stage, *, today, has_issued, controlled):
    if stage in ('close', 'book', 'all'):
        require_unissued(root, month, has_issued=has_issued, controlled=controlled)
        require_ended(month, today=today)
    elif stage == 'apply':
        require_apply_period(root, month, today=today, has_issued=has_issued, controlled=controlled)
