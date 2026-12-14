"""Monthly command admission and stage order over bound execution capabilities.

No imports of scripts/close_month. Context conveys locations, not authority.
The real stage backend retains its own current period/source/nonce checks.
"""
from core.contracts import request_memo
from core import command_checks
from core.command_checks import require_stage_period


from core.contracts.errors import CloseError, CorrectionError


from core.contracts.errors import SourceRecoveryStartupError


@request_memo.fresh()
def start_monthly(context, scope=None, *, queries, lock, require_idle, start_run, source_finished, pending_funding=None):
    """Ordinary HTTP admission and real process start under the same root lock."""
    from core import source_extract
    from core.application import durable_pricing, extraction_versions as extract_versions
    from core.composition.publication import guard as correction_guard
    root, month, stage = context.root, context.month, context.stage
    with lock(root):
        if stage in ('apply', 'all', 'book', 'close'):
            command_checks.require_period(context, queries=queries)
        options = {}
        can_retry_apply = durable_pricing.permits_apply_retry(root, month, stage, queries=queries)
        retry = correction_guard.require_apply_clear(root, retry_month=month if can_retry_apply else None, write=True)
        if stage in ('extract', 'all'):
            source_extract.recover_idle(root)
        correction_guard.require_monthly(root, month, 'apply' if retry else stage)
        require_idle(root)
        if stage in ('extract', 'all'):
            options['scope'] = source_extract.validate_scope(root, month, scope, identify_workspace=queries.scopes.root_key, reads=queries.source_reads)[0]
            options['before_finished'] = source_finished
        if stage in ('apply', 'book') and not retry:
            extract_versions.require_current(root, month)
            source_extract.require_stage(root, month, 'apply', queries=queries)
        if stage in ('close', 'book'):
            source_extract.require_stage(root, month, 'close', queries=queries)
        if stage in ('apply', 'book', 'close') and not retry:
            from core.application.month_qualification import command_blocker
            from core.workflow_navigation import review_href

            blocker = command_blocker(root, month, stage, queries=queries, pending_funding=pending_funding)
            if blocker:
                targets = blocker.get("review_targets")
                href = targets[0]["href"] if targets else review_href(month, blocker.get("target", "review"))
                raise CorrectionError(blocker["detail"], field="month", status=409, code=blocker["code"],
                                      href=href, **({"review_targets": targets} if targets else {}))
        return start_run(root, month, stage, scripts_root=context.code_root, **options)
