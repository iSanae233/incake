"""Shared ordinary period check; execution-time guards never use read snapshots."""
from core.contracts import request_memo
from core.contracts.errors import CloseError, CorrectionError, PeriodError


@request_memo.fresh()
def require_period(context, *, queries):
    from core import periods
    periods.require_stage(context.root, context.month, context.stage, queries=queries)


def require_stage_period(context, *, queries):
    try:
        require_period(context, queries=queries)
    except (PeriodError, CorrectionError) as exc:
        raise CloseError(exc.detail) from exc
