"""The current voucher notes, their events and idempotent receipts share one file."""
from pathlib import Path
import json

from core.adapters.json_files import atomic_json, read_json
from core.adapters.legacy_read_identity import root_key
from core.adapters.root_binding import FileRootBinding
from core.adapters.root_lock import is_held
from core.contracts.errors import CorrectionError
from core.contracts.operation_paths import VOUCHER_ANNOTATIONS as PATH


def read_notes(root):
    from core import read_context
    from core.contracts.storage_values import ReadChangedError

    path = Path(root) / PATH
    try:
        value = None if read_context.path_kind(path) == 'missing' else json.loads(read_context.file_text(path))
    except ReadChangedError:
        raise
    except (ValueError, OSError):
        raise CorrectionError('备注记录无法读取，请保留现有文件后核查。',code='annotation_corrupt',status=409) from None
    if value is None:return dict(version=1,records={},requests={})
    if (not isinstance(value,dict) or value.get('version')!=1
            or not isinstance(value.get('records'),dict) or not isinstance(value.get('requests',{}),dict)):
        raise CorrectionError('备注记录无法读取，请保留现有文件后核查。',code='annotation_corrupt',status=409)
    for row in value['records'].values():
        if (not isinstance(row,dict) or not isinstance(row.get('note'),str)
                or not isinstance(row.get('revision'),str) or not isinstance(row.get('history'),list)
                or not isinstance(row.get('origin'),dict) or not isinstance(row['origin'].get('source'),str)
                or not isinstance(row['origin'].get('entry_id'),str)):
            raise CorrectionError('备注记录无法读取，请保留现有文件后核查。',code='annotation_corrupt',status=409)
        if any(not isinstance(event,dict) or any(not isinstance(event.get(k),str) for k in ('id','recorded_at','before','after')) for event in row['history']):
            raise CorrectionError('备注历史无法读取，请保留现有文件后核查。',code='annotation_corrupt',status=409)
    return value


def save_notes(root, document):
    atomic_json(Path(root) / PATH, document)


def save_current_notes(root, document):
    physical = FileRootBinding().fresh_root(root)
    if not is_held(physical.identity):
        raise CorrectionError('凭证备注保存缺少当前账本的写锁。',code='invalid_execution_ticket',status=409)
    save_notes(physical.path,document)


class VoucherAdjustmentRequests:
    """The independent acknowledgement journal for this physical ledger."""
    def __init__(self, data_home):
        self._data_home = data_home

    def _path(self, root):
        return self._data_home()/'operations/voucher-adjust'/(root_key(root)+'.json')

    def read(self, root):
        return read_json(self._path(root),{})

    def save(self, root, records):
        physical = FileRootBinding().fresh_root(root)
        if not is_held(physical.identity):
            raise CorrectionError('凭证调整回执缺少当前账本的写锁。',code='invalid_execution_ticket',status=409)
        atomic_json(self._path(physical.path),records)
