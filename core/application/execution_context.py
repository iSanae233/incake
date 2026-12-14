"""In-memory execution scope for explicit pure location values, never permits."""
from contextlib import contextmanager
from contextvars import ContextVar
from core.contracts.execution_context import LedgerContext, ContextRequired
from core.application.ports.root_binding import RootBinding

_current=ContextVar('ledger_execution_context',default=None)


def current():return _current.get()


@contextmanager
def using(context):
    if not isinstance(context,LedgerContext):raise TypeError('LedgerContext required')
    token=_current.set(context)
    try:yield context
    finally:_current.reset(token)


def bind_execution(root,code_root,month=None,stage=None,run_id=None,origin=None,*,roots: RootBinding):
    if root is None or code_root is None:raise ContextRequired('Explicit data root and code_root required')
    return LedgerContext(roots.fresh_root(root).path,roots.fresh_root(code_root).path,
                         month,stage,run_id,None if origin is None else roots.fresh_root(origin).path)
