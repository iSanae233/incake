"""Read and validate the on-disk correction plan and execution artifacts."""
from contextlib import contextmanager
import copy
import hashlib
import uuid
from pathlib import Path
import shutil

from core.journal.parser import parser, printer

from core.adapters import publication_records, root_lock
from core.adapters.correction_records import event, load, save
from core.adapters.json_files import atomic_json, read_json, stamp
from core.contracts.admission import current_target_permit
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import correction_digest as digest
from core.contracts.operation_paths import CORRECTION_PUBLISHING, PUBLICATION_EPOCH


def safe_path(root,rel):
    path=Path(root)/rel
    if Path(rel).is_absolute() or not path.resolve().is_relative_to(Path(root).resolve()):
        raise CorrectionError('执行计划包含不属于此账本的路径',code='plan_invalid',status=409)
    return path



def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()



def save_execution(root,draft,execution):
    draft['_execution']=execution;save(root,draft)



def save_plan(work, plan):
    """Persist the exact preview and its execution token together."""
    token = digest(plan)
    plan['preview']['preview_token'] = token
    plan['preview_token'] = token
    atomic_json(Path(work)/'plan.json',plan)
    return plan['preview']


def save_refund_context(work, live_months):
    atomic_json(Path(work)/'refund-context.json',dict(live_months=sorted(live_months)))


def refund_context(work):
    return read_json(Path(work)/'refund-context.json',{})



def validate_plan(root,draft,*,ledger_key):
    pv=draft.get('_preview') or {}
    plan=read_json(Path(root)/'corrections/previews'/str(pv.get('preview_id',''))/'plan.json')
    if not plan or plan.get('root')!=ledger_key or plan.get('preview')!=pv:
        raise CorrectionError('执行票据与已确认预览不一致',code='preview_stale',status=409)
    bound=copy.deepcopy(plan);bound.pop('preview_token',None)
    bound['preview'].pop('preview_token',None)
    expected=digest(bound)
    if expected!=pv.get('preview_token') or expected!=plan.get('preview_token'):
        raise CorrectionError('执行计划内容已变化，请重新预览',code='preview_stale',status=409)
    return plan



def _require_publishing_owner(root):
    scope = publication_records.bind(root).identity
    if not publication_records.owns_correction(scope):
        raise CorrectionError('更正收尾缺少当前已持锁的发布资格。',code='execution_ticket_lost',status=409)


class _CommitLog:
    """The receipt, draft and events for one already checked locked execution."""
    def __init__(self, root, cid, committed, draft, plan):
        self._root = root
        self._cid = cid
        self.active = True
        self.committed = committed
        self.draft = draft
        self.plan = plan

    def _require_active(self):
        if not self.active:
            raise CorrectionError('更正收尾资格已结束。',code='execution_ticket_lost',status=409)
        _require_publishing_owner(self._root)

    def save(self, execution):
        self._require_active()
        self.draft['updated_at'] = stamp()
        save_execution(self._root,self.draft,execution)

    def event(self, kind, detail, **fields):
        self._require_active()
        event(self._root,self._cid,kind,detail,**fields)


@contextmanager
def checked_commit(root, cid, execution_id):
    """Finish the verified publication only after its consumer records every event."""
    _require_publishing_owner(root)
    directory=Path(root)/'corrections/executions'/execution_id
    committed=read_json(directory/'commit.json')
    if not committed:raise CorrectionError('此执行尚未成立，不能按成功收尾',code='commit_missing',status=409)
    draft=load(root,cid);pv=draft['_preview']
    plan=read_json(Path(root)/'corrections/previews'/pv['preview_id']/'plan.json')
    if not plan:raise CorrectionError('执行计划缺失，请保留现有记录',code='recovery_plan_missing',status=409)
    if (any(not safe_path(root,p).exists() or file_hash(safe_path(root,p))!=v for p,v in plan['changes'].items())
            or any(safe_path(root,p).exists() for p in plan.get('deletions', ()))):
        raise CorrectionError('已提交文件出现外部改动，收尾暂停以保护现有账本。',code='recovery_conflict',status=409)
    execution=draft['_execution']
    marker=read_json(Path(root)/CORRECTION_PUBLISHING)
    if (execution.get('execution_id') != execution_id
            or marker is not None and (marker.get('correction_id'), marker.get('execution_id')) != (cid, execution_id)):
        raise CorrectionError('当前发布记录与已提交执行不一致，未完成收尾。',code='execution_ticket_lost',status=409)
    log = _CommitLog(root,cid,committed,draft,plan)
    try:
        yield log
    finally:
        log.active = False
    _require_publishing_owner(root)
    root = Path(root)
    if not plan.get('annotation_only'):
        atomic_json(root/PUBLICATION_EPOCH,dict(epoch=uuid.uuid4().hex,phase='complete'))
    (root/CORRECTION_PUBLISHING).unlink(missing_ok=True)



@contextmanager
def committed_retention(root, cid, execution_id):
    ""
    with root_lock.locked_workspace(root) as root:
        draft = load(root,cid)
        execution = draft['_execution']
        if execution.get('execution_id') != execution_id or not execution.get('committed'):
            raise CorrectionError('当前记录与已提交执行不一致，未进行版本保留。',
                                  code='execution_ticket_lost',status=409)
        work = root/'corrections/previews'/draft['_preview']['preview_id']
        plan = read_json(work/'plan.json',{})
        yield draft, plan
        save_execution(root,draft,execution)
        candidate = work/'candidate'
        if candidate.exists() and candidate.resolve().is_relative_to((root/'corrections/previews').resolve()):
            shutil.rmtree(candidate)
        walpath = root/'corrections/executions'/execution_id/'wal.json'
        wal = read_json(walpath)
        if wal:
            wal.pop('before',None)
            wal.update(phase='complete')
            atomic_json(walpath,wal)


def rewrite_transactions(root, path, changes):
    """Replace selected posted ranges under the permit for this physical book."""
    if not changes:
        return
    root = Path(root).resolve()
    path = safe_path(root, Path(path).relative_to(root))
    with root_lock.locked_workspace(root):
        current_target_permit(root)
        raw = path.read_bytes()
        newline = '\r\n' if b'\r\n' in raw else '\n'
        lines = raw.decode('utf-8').splitlines(keepends=True)
        parsed, errors, _ = parser.parse_file(str(path))
        if errors:
            raise CorrectionError('原月账文件无法解析，未执行更正', code='posting_invalid', status=409)
        starts = sorted({entry.meta['lineno'] for entry in parsed if entry.meta and entry.meta.get('lineno')})
        for line, entry in sorted(changes.items(), reverse=True):
            end = next((number - 1 for number in starts if number > line), len(lines))
            # Trailing blank/comment lines belong to the surrounding document.
            while end > line and (not lines[end - 1].strip() or lines[end - 1].lstrip().startswith(';')):
                end -= 1
            replacement = printer.format_entry(entry).rstrip('\n') + '\n'
            lines[line - 1:end] = [replacement.replace('\n', newline)]
        path.write_bytes(''.join(lines).encode('utf-8'))
