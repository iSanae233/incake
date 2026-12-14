"""Bind monthly command scheduling, runtime lease and source recovery."""
import os
from functools import partial

from core import command_execution, runs
from core.adapters.root_lock import locked_workspace
from core.composition.ledger_queries import queries as bound_queries
from core.application.execution_context import using
from core.command_checks import require_stage_period
from core.contracts import request_memo
from core.contracts.errors import CloseError, SourceRecoveryStartupError


def start_workspace_month(root, code_root, month, stage, scope=None, *, queries):
    from core.composition.execution_context import workspace_context
    return start_monthly(workspace_context(root, code_root, month, stage), scope, queries=queries)


def start_monthly(context, scope=None, *, queries, lock=locked_workspace):
    from core.composition.investment_reward_review import pending_funding

    return command_execution.start_monthly(
        context, scope, queries=queries, lock=lock, require_idle=runs.require_idle,
        start_run=runs.start, source_finished=_finish_source_publication,
        pending_funding=partial(pending_funding, queries=queries),
    )


def _finish_source_publication(root):
    """Resolve the source journal before the ordinary run is publicly settled."""
    from core import source_publication
    from core.contracts.operation_paths import SOURCE_PUBLISHING

    if (root / SOURCE_PUBLISHING).is_file():
        try:
            source_publication.recover(root)
        except (OSError, ValueError):
            # The existing journal continues to fence the workspace.
            pass


def run_cli(context, dispatch, *, lock=locked_workspace, queries=bound_queries):
    """CLI lease lifetime, preserving its startup-only error/exit boundaries."""
    from core import source_extract
    from core.application import durable_pricing
    from core.composition.publication import guard as correction_guard
    from core.contracts.errors import CorrectionError
    root, month, stage = context.root, context.month, context.stage
    require_stage_period(context, queries=queries)
    with using(context):
        if os.environ.get('LEDGER_RUN_ID'):
            with lock(root), request_memo.fresh():
                held = runs.read_lock(root)
                if (not runs.owns_lease(root, held)
                        or (held.get('month'), held.get('stage')) != (month, stage)):
                    raise CloseError('当前账本缺少匹配月份与阶段的任务票据。')
                try:
                    retry = durable_pricing.permits_apply_retry(root, month, stage, queries=queries)
                    correction_guard.require_monthly(root, month, 'apply' if retry else stage)
                except CorrectionError as exc:
                    raise CloseError(exc.detail) from exc
            return dispatch()
        with lock(root), request_memo.fresh():
            try:
                retry = durable_pricing.permits_apply_retry(root, month, stage, queries=queries)
                correction_guard.require_apply_clear(root,
                    retry_month=month if retry else None, write=True)
            except CorrectionError as exc:
                raise CloseError(exc.detail) from exc
            if stage in ('extract', 'all'):
                try:
                    source_extract.recover_idle(root)
                except CorrectionError as exc:
                    raise SourceRecoveryStartupError(exc.detail) from exc
            try:
                held = runs.acquire(root, {'owner': 'cli', 'month': month, 'stage': stage})
            except CorrectionError as exc:
                raise CloseError(exc.detail) from exc
        try:
            previous = os.environ.get('LEDGER_WRITE_LEASE')
            os.environ['LEDGER_WRITE_LEASE'] = held['nonce']
            return dispatch()
        finally:
            if previous is None:
                os.environ.pop('LEDGER_WRITE_LEASE', None)
            else:
                os.environ['LEDGER_WRITE_LEASE'] = previous
            runs.release(context.root)
