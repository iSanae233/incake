"""Ordinary correction draft files, with no lease, WAL, or worker operations."""
from pathlib import Path
import re

from core.adapters.json_files import atomic_json, read_json
from core.adapters.legacy_read_identity import root_key
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import correction_digest as digest


ID = re.compile(r'cor-[0-9a-f]{32}')


def _draft_path(root, cid):
    if not isinstance(cid,str) or not ID.fullmatch(cid):
        raise CorrectionError('找不到这个更正批次','id','not_found',404)
    return Path(root)/'corrections/drafts'/(cid+'.json')



def read_draft(root, cid):
    """Read the persisted draft without resolving a run or publication."""
    value = read_json(_draft_path(root, cid))
    if value is None:
        raise CorrectionError('找不到这个更正批次','id','not_found',404)
    if value.get('_root') != root_key(root):
        raise CorrectionError('这个更正草稿不属于当前账本','id','workspace_mismatch',409)
    return value


def draft_revision(record):
    return digest({key:record.get(key) for key in ('id','reason','operations','legacy_pending')})


def _save(root, cid, record):
    record['revision'] = draft_revision(record)
    atomic_json(_draft_path(root,cid),record)
    return record


def create_draft(root, cid, *, created_at, reason, operations, months, summary, root_key,
                 create_key, create_fingerprint, legacy=None):
    if _draft_path(root,cid).exists():
        raise CorrectionError('不能重复建立同一更正草稿', 'id', 'conflict', 409)
    record = dict(id=cid, state='draft', created_at=created_at, updated_at=created_at, reason=reason,
                  operations=operations, months=months, summary=summary, error=None,
                  _root=root_key, _create_key=create_key, _create_fingerprint=create_fingerprint)
    if legacy:
        record['legacy_pending'] = {k:legacy[k] for k in ('months','changes')}
        record['_legacy'] = legacy
    return _save(root,cid,record)


def update_draft(root, cid, *, revision, updated_at, reason, operations, months, summary, receipts=None):
    record = read_json(_draft_path(root,cid))
    if record is None or record.get('id') != cid or record.get('revision') != revision:
        raise CorrectionError('更正草稿已有变化，请重新读取','revision','conflict',409)
    record.update(state='draft', error=None, updated_at=updated_at, reason=reason,
                  operations=operations, months=months, summary=summary, _task_pending=False)
    record.pop('_preview',None)
    record.pop('_preview_request',None)
    if receipts is not None:
        record['_voucher_adjust_receipts'] = receipts
    return _save(root,cid,record)
