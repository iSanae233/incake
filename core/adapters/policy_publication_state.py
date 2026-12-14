"""Observe the policy publication generation without repairing any file."""
from contextlib import contextmanager
from pathlib import Path

from core.adapters.json_files import read_json
from core.contracts.errors import CorrectionError
from core.contracts.operation_paths import POLICY_PUBLICATION
from core.contracts.storage_values import ReadChangedError


TARGETS = ('config/policy-changes.yaml', 'config/policy.yaml')


def interrupted(*, write=False, detail=None):
    return CorrectionError(detail or '会计政策尚未完整发布，请重新提交同一次保存以继续。',
                           code='policy_recovery_required',status=409 if write else 503)


def read(root, *, write=False):
    path = Path(root).resolve()/POLICY_PUBLICATION
    try:
        if path.is_symlink() or (path.exists() and (not path.is_file() or path.resolve()!=path.absolute())):
            raise ValueError('policy publication record is not a local regular file')
        value = read_json(path)
        if value is None and not path.exists():
            return dict(version=1,epoch=None,pending=None,receipts={})
        if (not isinstance(value,dict) or value.get('version')!=1
                or not isinstance(value.get('epoch'),str)
                or 'pending' not in value
                or (value['pending'] is not None and not isinstance(value['pending'],dict))
                or not isinstance(value.get('receipts'),dict)):
            raise ValueError('invalid policy publication state')
        return value
    except (ValueError,OSError) as error:
        raise interrupted(write=write,detail='政策发布记录无法核实，请保留账本文件后核对。') from error


def require_clear(root, *, write=False):
    observed = read(root,write=write)
    if observed['pending'] is not None:
        raise interrupted(write=write)
    return observed['epoch']


@contextmanager
def reading(root):
    requested = Path(root)
    physical = requested.resolve()
    generation = require_clear(physical)
    try:
        yield generation
    finally:
        if require_clear(physical)!=generation or requested.resolve()!=physical:
            raise ReadChangedError('Policy publication changed during the read')
