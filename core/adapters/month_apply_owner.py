"""Physical month ownership shared by run admission and the apply journal."""
from contextlib import contextmanager
from contextvars import ContextVar
import os
from pathlib import Path

from core.adapters import root_lock
from core.contracts.errors import CorrectionError


_owner = ContextVar('ordinary_apply_owner', default=None)


@contextmanager
def _admitted_apply(scope, month):
    ownership = {'scope': scope, 'month': month, 'active': True}
    token = _owner.set(ownership)
    try:
        yield
    finally:
        ownership['active'] = False
        _owner.reset(token)


def current_apply_owner(scope):
    owner = _owner.get()
    if owner and owner['active'] and owner['scope'] == scope and root_lock.is_held(scope):
        return owner
    return None


def require_apply_owner(root, month):
    scope = os.path.normcase(str(Path(root).resolve()))
    owner = current_apply_owner(scope)
    if owner is None or owner['month'] != month:
        raise CorrectionError('入账缺少当前账本与月份的发布资格。', code='invalid_execution_ticket', status=409)
