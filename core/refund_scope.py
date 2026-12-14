"""Request-local refund reads and isolated candidate replay inputs."""
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from core.contracts.errors import CorrectionError

_scope = ContextVar('correction_refund_scope', default=None)
_read_cache = ContextVar('refund_link_read_scope', default=None)


@contextmanager
def read_scope():
    """Share immutable source reads in one explicit request/validation phase.

    Always start a NEW scope after saving, or call invalidate_read_scope before
    authoritative rereads. A merged doc is hashed into the projection cache key.
    Nested scopes own separate caches and restore their parent on exit.
    """
    token = _read_cache.set({})
    try:
        yield
    finally:
        _read_cache.reset(token)


def invalidate_read_scope():
    """Discard request-local reads immediately after any write."""
    cache = _read_cache.get()
    if cache is not None:
        cache.clear()


def _cached(key, factory):
    cache = _read_cache.get()
    if cache is None:
        return factory()
    if key not in cache:
        cache[key] = factory()
    return cache[key]


def live_source(root,month):
    state=_scope.get()
    return bool(state and state[0]==str(Path(root).resolve()) and month in state[1])


def document(root,month):
    state=_scope.get()
    return state[2].get(month) if state and state[0]==str(Path(root).resolve()) else None


@contextmanager
def scoped(root,live_months,docs):
    root=Path(root).resolve()
    if live_months and (root.name!='candidate' or root.parent.parent.name!='previews'
                        or root.parent.parent.parent.name!='corrections'):
        raise CorrectionError('候选核对只能用于隔离预览',code='candidate_required',status=409)
    token=_scope.set((str(root),frozenset(live_months),docs))
    try:
        with read_scope():yield
    finally:_scope.reset(token)
