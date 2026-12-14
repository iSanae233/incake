"""Persist correction task admission, exact run identity and state transitions."""
import os
import re
import shutil
from pathlib import Path
import sys

from core.adapters import correction_artifacts, correction_leases, correction_records
from core.adapters import json_files, root_lock, run_queries, run_records
from core.adapters.legacy_read_identity import root_key
from core.contracts.errors import CorrectionError
from core.contracts.operation_paths import CORRECTION_ACTIVE


lock = root_lock.locked_workspace
load = correction_records.load
timestamp = json_files.stamp
read_run = run_queries.read_meta
running = run_queries.active


def _verify_locked(root):
    root = Path(root).resolve()
    if not root_lock.is_held(os.path.normcase(str(root))):
        raise CorrectionError('更正任务缺少当前账本的写锁。',code='invalid_execution_ticket',status=409)
    return root


def save(root, draft):
    root = _verify_locked(root)
    if draft.get('_root')!=root_key(root):
        raise CorrectionError('更正任务不属于当前账本。',code='workspace_mismatch',status=409)
    correction_records.save(root,draft)


def append_event(root, cid, kind, detail, **fields):
    correction_records.event(_verify_locked(root),cid,kind,detail,**fields)


def validated_plan(root, draft):
    return correction_artifacts.validate_plan(root,draft,ledger_key=root_key(root))


def started_execution(root, cid, execution_id, preferred=None):
    ""
    paths=([Path(root)/'runs'/(preferred+'.json')] if preferred else [])
    paths.extend(p for p in (Path(root)/'runs').glob('*correction_execute*.json') if p not in paths)
    for path in paths:
        meta=run_records.read_meta(root,path.stem)
        if (isinstance(meta,dict) and meta.get('run_id')==path.stem and isinstance(meta.get('pid'),int) and meta['pid']>0
                and list(meta.get('cmd') or ())[-3:]==['execute',cid,execution_id]):
            return run_queries.read_meta(root,path.stem)
    return None


def mark_starting(draft):
    draft['_starting_owner'] = dict(worker_pid=os.getpid(),worker_started=run_records.process_birth(os.getpid()))


def prepare_recovery(root, cid):
    root = _verify_locked(root)
    active = json_files.read_json(root/CORRECTION_ACTIVE)
    if active and active.get('correction_id')==cid and not correction_records.lease_alive(root,active):
        correction_leases.settle_abandoned(root,active)


def clear_recovery_lease(root):
    root = _verify_locked(root)
    (root/CORRECTION_ACTIVE).unlink(missing_ok=True)


def start_worker(root, draft, kind, identity, month, *, run_actions, code_root, publication_scope):
    root = _verify_locked(root)
    if draft.get('_root')!=root_key(root) or kind not in ('preview','execute','recover'):
        raise CorrectionError('更正启动不属于当前账本或阶段。',code='invalid_execution_ticket',status=409)
    stage='correction_'+kind
    cmd=[sys.executable,'-B','-X','utf8',str(code_root/'scripts/correction_worker.py'),kind,draft['id'],identity]
    lease=dict(correction_id=draft['id'],kind=kind,identity=identity,draft_revision=draft['revision'],
               owner_pid=os.getpid(),owner_started=run_records.process_birth(os.getpid()),admission_phase='pending')
    path = root/CORRECTION_ACTIVE
    json_files.atomic_json(path,lease)
    try:
        with publication_scope(root):
            run=run_actions.start(root,month,stage,scripts_root=code_root,
                                  cmd=cmd,after_finished=correction_leases.job_finished)
            lease.update(run_id=run['run_id'],admission_phase='ready',**run_actions.child_identity(run['run_id']))
            json_files.atomic_json(path,lease)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return run


def discard_preview(root,draft):
    root = _verify_locked(root)
    identity=(draft.get('_preview') or {}).get('preview_id') or draft.get('_preview_identity')
    if not identity:return
    if not re.fullmatch(r'pv-[0-9a-f]{32}',identity):raise CorrectionError('预览标识异常，未清理任何资料',code='preview_invalid',status=409)
    base=root/'corrections/previews'
    if base.resolve()!=base:
        raise CorrectionError('预览目录存在异常链接，未清理任何资料',code='preview_invalid',status=409)
    candidate=base/identity/'candidate'
    if candidate.exists():
        if candidate.is_symlink() or (hasattr(candidate,'is_junction') and candidate.is_junction()) or not candidate.resolve().is_relative_to(base):
            raise CorrectionError('预览目录存在异常链接，未清理任何资料',code='preview_invalid',status=409)
        try:shutil.rmtree(candidate)
        except OSError as exc:
            raise CorrectionError('旧预览文件暂时无法清理，请关闭占用后重试，本次未开始新计算。',code='preview_cleanup_pending',status=409) from exc
