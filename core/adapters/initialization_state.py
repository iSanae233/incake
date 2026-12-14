"""Fresh initialization marker and its physical-root publication scope."""
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from core.adapters import json_files
from core.adapters.legacy_read_identity import root_key as workspace_key
from core.contracts.errors import InitializationError


ACTIVE = 'onboarding/active.json'
COMPLETE = 'config/initialization.json'
_owner = ContextVar('initialization_owner', default=None)


def record_path(root,relative):
    root=Path(root).resolve();path=root/relative
    if Path(relative).is_absolute() or not path.resolve().is_relative_to(root):
        raise InitializationError('建账目标超出当前账本范围，未写入。',code='initialization_path_invalid',status=409)
    return path


def read_record(root,path,default=None):
    try:return json_files.read_json(record_path(root,path),default)
    except (ValueError,OSError) as error:
        raise InitializationError('建账状态无法完整读取，请保留现有资料后核查。',code='initialization_state_invalid',status=409) from error


def require(root,write=False):
    if _owner.get()==Path(root).resolve():return
    active=read_record(root,ACTIVE)
    if active:raise InitializationError('首次建账尚未完整结束，请先恢复建账记录。',code='initialization_recovery_required',status=409 if write else 503)


@contextmanager
def owner(root):
    token=_owner.set(Path(root).resolve())
    try:yield
    finally:_owner.reset(token)


def first_month(root):
    record=read_record(root,COMPLETE,{})
    return record.get('start_month') if record else None
