"""Guarded WAL and file replacement for the correction publication transaction."""
import base64
import copy
import hashlib
import os
from pathlib import Path
import shutil
import uuid

from core.adapters import archive_index, policy_publication, root_lock
from core.adapters.correction_artifacts import file_hash, safe_path, validate_plan
from core.adapters.correction_records import load
from core.adapters.correction_ticket import CorrectionTicket
from core.adapters.json_files import atomic_bytes, atomic_json, read_json, stamp
from core.adapters.legacy_read_identity import root_key
from core.adapters.root_binding import FileRootBinding
from core.contracts.archive_paths import archive_dir
from core.contracts.errors import CorrectionError
from core.contracts.operation_paths import CORRECTION_PUBLISHING as PUBLISHING, POLICY_PUBLICATION, PUBLICATION_EPOCH as EPOCH


lock_workspace = root_lock.locked_workspace


def verify_worker(ticket, root, cid, kind, execution_id):
    if not isinstance(ticket, CorrectionTicket):
        raise CorrectionError('正式更正须由已验证的任务票据执行。', code='invalid_execution_ticket', status=409)
    ticket.verify(root, cid, kind, execution_id)


def plan_inputs(root, cid):
    draft = load(root, cid)
    return draft, validate_plan(root, draft, ledger_key=root_key(root))


def publication_started(root, cid, execution_id):
    directory = Path(root)/'corrections/executions'/execution_id
    return (directory/'wal.json').exists() or (directory/'commit.json').exists()


def candidate_matches(root, draft, plan):
    candidate = Path(root)/'corrections/previews'/draft['_preview']['preview_id']/'candidate'
    return all(file_hash(safe_path(candidate,p))==value for p,value in plan['changes'].items())


def _verify_locked(ticket, root, cid, kind, execution_id):
    verify_worker(ticket, root, cid, kind, execution_id)
    if not root_lock.is_held(FileRootBinding().fresh_root(root).identity):
        raise CorrectionError('正式更正缺少当前账本的写锁。',code='invalid_execution_ticket',status=409)


def install(root, cid, execution_id, draft, plan, *, ticket):
    _verify_locked(ticket, root, cid, 'execute', execution_id)
    saved, checked = plan_inputs(root,cid)
    if (checked != plan or saved['_preview'] != draft['_preview']
            or publication_started(root,cid,execution_id) or not candidate_matches(root,saved,checked)):
        raise CorrectionError('当前执行计划或预览产物已变化，未执行更正。',code='preview_stale',status=409)
    candidate = Path(root)/'corrections/previews'/draft['_preview']['preview_id']/'candidate'
    directory = Path(root)/'corrections/executions'/execution_id
    _publish_locked(root,cid,execution_id,plan,candidate,directory)


def restore(root, cid, execution_id, *, ticket):
    _verify_locked(ticket, root, cid, 'recover', execution_id)
    return _restore_locked(root,cid,execution_id)


def _publish_locked(root, cid, execution_id, plan, candidate, directory):
    hashes = dict(plan['changes'])
    receipt_state = None
    if plan['preview'].get('policy_restatement'):
        receipt_state = policy_publication.reissued_receipt_state(root, hashes)
        if receipt_state is not None:
            hashes[POLICY_PUBLICATION] = hashlib.sha256(receipt_state).hexdigest()
    for archive in plan['archives']:
        archive_index.reserve_exact(root,archive['month'],archive['archive'])
    directory.mkdir(parents=True,exist_ok=True)
    before={}
    for rel in set(hashes)|set(plan['deletions']):
        path=safe_path(root,rel)
        before[rel]=dict(content=base64.b64encode(path.read_bytes()).decode(),mtime=path.stat().st_mtime_ns) if path.exists() else None
    wal=dict(correction_id=cid,execution_id=execution_id,phase='prepared',before=before,
             after=hashes,deletions=plan['deletions'],archives=plan['archives'],months=plan['months'],annotation_only=plan.get('annotation_only',False))
    atomic_json(directory/'wal.json',wal)
    if not plan.get('annotation_only'):atomic_json(Path(root)/EPOCH,dict(epoch=uuid.uuid4().hex,phase='publishing'))
    atomic_json(Path(root)/PUBLISHING,dict(correction_id=cid,execution_id=execution_id))
    try:
        wal['phase']='publishing';atomic_json(directory/'wal.json',wal)
        for rel in sorted(hashes):
            content = receipt_state if rel == POLICY_PUBLICATION else safe_path(candidate,rel).read_bytes()
            atomic_bytes(safe_path(root,rel), content)
        for rel in plan['deletions']:safe_path(root,rel).unlink(missing_ok=True)
        if any(file_hash(safe_path(root,p))!=v for p,v in hashes.items()):
            raise CorrectionError('发布文件校验未通过',code='publication_mismatch',status=409)
        result=dict(months=plan['months'],archives=plan['archives'],retention_pending=True,retention={})
        atomic_json(directory/'commit.json',dict(result=result,at=stamp(),accounting_effect=copy.deepcopy(plan['preview']['accounting_effect'])))
    except BaseException:
        _restore_locked(root,cid,execution_id)
        raise


def _restore_locked(root, cid, execution_id):
    directory=Path(root)/'corrections/executions'/execution_id
    wal=read_json(directory/'wal.json')
    if not wal:raise CorrectionError('没有可用于恢复的执行记录',code='recovery_unavailable',status=409)
    marker = read_json(Path(root)/PUBLISHING)
    expected = (cid, execution_id)
    if ((wal.get('correction_id'), wal.get('execution_id')) != expected
            or marker is not None and (marker.get('correction_id'), marker.get('execution_id')) != expected):
        raise CorrectionError('恢复记录与当前执行不一致，未改动账本。',code='execution_ticket_lost',status=409)
    if (directory/'commit.json').exists():return False
    if wal.get('phase')=='rolled_back':
        # A completed rollback retains hashes, not another permanent copy
        # of the old ledger. Retrying verifies the same restored state.
        for rel,old in wal['before'].items():
            path=safe_path(root,rel);actual=file_hash(path) if path.exists() else None
            expected=(old.get('sha256') or hashlib.sha256(base64.b64decode(old['content'])).hexdigest()) if old else None
            if actual!=expected:raise CorrectionError('恢复后记录已有新改动，未再次覆盖。',code='recovery_conflict',status=409)
        return True
    # Verify each affected file is either before or the planned after, never
    # overwrite an unrelated external edit during recovery.
    for rel,old in wal['before'].items():
        path=safe_path(root,rel);current=file_hash(path) if path.exists() else None
        prior=hashlib.sha256(base64.b64decode(old['content'])).hexdigest() if old else None
        if current not in (prior,wal['after'].get(rel)):
            raise CorrectionError('发现执行之外的新改动，恢复已暂停以保护现有记录。',code='recovery_conflict',status=409)
    for rel,old in wal['before'].items():
        path=safe_path(root,rel)
        if old:
            atomic_bytes(path,base64.b64decode(old['content']));os.utime(path,ns=(old['mtime'],old['mtime']))
        else:path.unlink(missing_ok=True)
    # A newly published vN must not remain as an empty manifest directory.
    for item in wal['archives']:
        path=archive_dir(root,item['month'],item['archive'])
        if path.exists() and not any(p.is_file() for p in path.rglob('*')):
            if path.resolve().is_relative_to((Path(root)/'archives').resolve()):shutil.rmtree(path)
    wal['phase']='rolled_back'
    wal['before']={rel:dict(sha256=hashlib.sha256(base64.b64decode(old['content'])).hexdigest(),mtime=old['mtime']) if old else None
                   for rel,old in wal['before'].items()}
    atomic_json(directory/'wal.json',wal)
    if not wal.get('annotation_only'):atomic_json(Path(root)/EPOCH,dict(epoch=uuid.uuid4().hex,phase='rolled_back'))
    (Path(root)/PUBLISHING).unlink(missing_ok=True)

    return True
