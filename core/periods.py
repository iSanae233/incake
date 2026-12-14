""





from datetime import date
from pathlib import Path

from core import month_activity
from core.contracts import month_admission
from core.application import write_admission

from core.contracts.errors import PeriodError
from core.contracts.period import MONTH, calendar_at


def calendar_period(month, as_of=None):
    return calendar_at(month, date.today() if as_of is None else as_of)


def eligibility_inputs(facts):
    return {**facts.inputs, "_posting_issue": facts.posting_issue,
            "_requires_preview": facts.requires_preview, "_unconfirmed_balances": facts.unconfirmed_balances}


def period_eligibility(root, month, as_of=None, *, inputs=None, _files=None, queries):
    """Read explicit month facts; never call the full monthly-state adapter."""
    from core import month_facts
    root = Path(root)
    calendar = calendar_period(month, as_of)
    if inputs is None:
        facts = month_facts.collect(root, month, date.today(), queries=queries)
        _files = facts.files
        inputs = eligibility_inputs(facts)
    if _files is not None and (_files.root != root.resolve() or _files.month != month
                               or _files.today != date.today().isoformat()):
        raise ValueError("MonthFileFacts identity does not match this period read")
    files = _files if _files is not None else queries.month_reads.read_files(root, month, date.today())
    blocked = _blocked(inputs)
    # Preserve short-circuiting: activity may load authored facts and is not
    # needed when a physical monthly/extracted file already proves presence.
    activity = (month_activity.effective_activity(root, month, queries=queries)
                if calendar['phase'] == 'ended' and not blocked and not inputs.get('_unconfirmed_balances')
                and not (files.extracted or files.month_file_exists)
                and not queries.pending_apply_months(root) else False)
    return _project_period(inputs, calendar, files,
        controlled=write_admission.can_write(root),
        effective_activity=activity)


def _blocked(inputs):
    counts = inputs.get("counts") or {}
    stale = inputs.get("stale") or {}
    return bool((stale.get("extract") or {}).get("flag") or counts.get("unresolved", 0)
                or inputs.get("correction_notices") or inputs.get("_requires_preview"))


def _project_period(inputs, value, files, *, controlled, effective_activity):
    """Pure eligibility projection. The caller supplies every observation."""
    flags=inputs.get('flags') or {}
    blocked=_blocked(inputs)
    counts = inputs.get('counts') or {}
    issue = inputs.get('_posting_issue')
    valuation_at_close = month_admission.valuation_at_close(
        counts, extracted=files.extracted, issued=files.issued, blocked_manual=flags.get('blocked_manual'),
        stale_extract=((inputs.get('stale') or {}).get('extract') or {}).get('flag'), posting_issue=issue)
    close_blocker = month_admission.posting_blocker(issue, pricing=valuation_at_close)
    can_apply=(value['phase'] != 'future' and files.extracted and not blocked
               and not valuation_at_close and not flags.get('blocked_manual'))
    source_state = inputs.get('source_completeness') or {}
    account_issue = month_admission.account_blocker(inputs.get("account_reconciliation") or {})
    can_close=(value['phase']=='ended' and not blocked and not inputs.get('_unconfirmed_balances')
               and not account_issue and not close_blocker and (files.extracted or files.month_file_exists
                                                              or effective_activity or source_state.get('manual_only')))
    can_apply = can_apply and source_state.get('can_apply', True)
    can_close = can_close and source_state.get('can_close', True)
    if files.issued and not controlled:
        can_apply = can_close = False
    reason=None
    if value['phase']=='future':reason='尚未进入所选月份，可以准备资料，暂不能确认入账或正式月结。'
    elif files.issued and not controlled:reason='本期已出具报表，可查看定稿。'
    elif blocked:reason='请先完成来源识别和逐笔核对，再确认入账。'
    elif valuation_at_close:reason='固定资产已确认，待结账时正式计价和入账。'
    elif value['phase']!='ended':reason=f"本期进行中，可确认入账；正式月结最早为 {value['earliest_close_on']}。"
    elif close_blocker:reason=close_blocker["detail"]
    elif account_issue:reason=account_issue["detail"]
    elif not can_close:reason='请先补齐本期入账和期末核对资料。'
    return dict(**value,can_apply=bool(can_apply),can_close=bool(can_close),reason=reason,early_issue=files.early_issue)


def is_ended(month,as_of=None):return calendar_period(month,as_of)['phase']=='ended'


def formal_archive(root, month, *, queries):
    return queries.month_reads.formal_archive(root, month, date.today())


def require_ended(root, month):
    return month_admission.require_ended(month, today=date.today())


def require_apply_period(root, month, *, queries):
    return month_admission.require_apply_period(
        root, month, today=date.today(), has_issued=queries.month_reads.has_issued, controlled=write_admission.controlled)


def require_unissued(root, month, *, queries):
    return month_admission.require_unissued(root, month, has_issued=queries.month_reads.has_issued, controlled=write_admission.controlled)


def require_record_dates(root,transactions):
    today=date.today()
    if any(txn.date>today for txn in transactions):
        raise PeriodError('识别结果含尚未发生的交易日期，请先核对或纠正来源日期。')


def usable_observation(entry):
    """Keep source proof, but do not publish a future balance/price as fact."""
    return entry.date<=date.today()


def require_stage(root, month, stage, *, queries):
    return month_admission.require_stage(
        root, month, stage, today=date.today(), has_issued=queries.month_reads.has_issued, controlled=write_admission.controlled)
