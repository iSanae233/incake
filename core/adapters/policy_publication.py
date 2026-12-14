"""Durable two-target application of an already approved policy revision."""
from pathlib import Path
import base64
import hashlib
import json
import sys
import uuid

from core.adapters import policy_publication_state as state, publication_storage, root_lock, storage_atomic
from core.adapters.policy_documents import FilePolicyInputs, read_revision_documents
from core.adapters.root_binding import FileRootBinding
from core.contracts.errors import CorrectionError
from core.contracts.operation_paths import POLICY_PUBLICATION


class PolicyDirectoryError(OSError):
    def __init__(self,path,stage,entry_changed,cause):
        super().__init__(cause.errno, f'policy publication failed at {stage}: {cause}', str(path))
        self.entry_changed = entry_changed


def _replace(path, data):
    darwin = sys.platform=='darwin'
    storage_atomic.replace_bytes(path,data,sharing_attempts=5,
                                 mode_policy='preserve-posix' if darwin else 'legacy-temp',
                                 sync_directory=darwin)


def _record_bytes(record):
    return (json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()


def _save(root, record):
    _replace(root / POLICY_PUBLICATION, _record_bytes(record))


def reissued_receipt_state(root, changes):
    """Advance the verified head for earlier policy receipts within the correction WAL."""
    _require_lock(root)
    stored = state.read(root, write=True)
    if stored["pending"] is not None:
        raise state.interrupted(write=True)
    if not stored["receipts"]:
        return None
    head = {name: publication_storage.hash_bytes(content) for name, content in documents(root).items()}
    # An external edit already broke the old receipts' chain of custody.
    if stored.get("head") != head:
        return None
    next_head = {name: changes.get(name, digest) for name, digest in head.items()}
    return _record_bytes({**stored, "epoch": uuid.uuid4().hex, "head": next_head})


def _target(root,name):
    if name not in state.TARGETS:
        raise ValueError('unapproved policy revision target')
    path = root/name
    if path.resolve()!=path or path.is_symlink() or (path.exists() and not path.is_file()):
        raise state.interrupted(write=True,detail='会计政策目标不是本账本内的常规文件，未写入。')
    return path


def revision(documents):
    digest = hashlib.sha256()
    for name in reversed(state.TARGETS):
        digest.update(documents[name] or b'')
    return digest.hexdigest()[:16]


def documents(root):
    """Read the exact existing bytes, including the absence of an old timeline."""
    physical = FileRootBinding().fresh_root(root).path
    result = {}
    for name in state.TARGETS:
        path = _target(physical,name)
        try:
            result[name]=path.read_bytes()
        except FileNotFoundError:
            result[name]=None
    return result


def _require_lock(root):
    if not root_lock.is_held(_physical_scope(root)):
        raise CorrectionError('保存政策修订缺少当前物理账本的写锁。',code='invalid_execution_ticket',status=409)


def _physical_scope(root):
    return FileRootBinding().fresh_root(root).identity


def _conflict():
    return CorrectionError('政策修订期间发现外部修改，请保留现有文件后核对。',
                           code='policy_recovery_conflict',status=409)


def _hash_file(path):
    return publication_storage.hash_bytes(path.read_bytes())


def _finish(root, stored, *, replay=False):
    pending = stored['pending']
    try:
        if pending['root']!=_physical_scope(root) or set(pending['files'])!=set(state.TARGETS):
            raise ValueError('invalid policy journal scope')
        files = {name:pending['files'][name] for name in state.TARGETS}
        receipt = pending['receipt']
        if (not isinstance(receipt,dict) or not isinstance(receipt.get('id'),str)
                or not isinstance(receipt.get('affected_months'),list)
                or type(receipt.get('restated')) is not bool
                or not isinstance(receipt.get('record_hash'),str)
                or not isinstance(pending['intent'],str)):
            raise ValueError('invalid policy recovery receipt')
        planned = publication_storage.checked_replacements(
            files,target_of=lambda name:_target(root,name),read_digest=_hash_file,conflict=_conflict)
        if any(data is None for _,data,_ in planned):
            raise ValueError('policy publication may not remove documents')
        after = dict(zip(state.TARGETS,(data for _,data,_ in planned),strict=True))
        if revision(after)!=receipt['rev']:
            raise ValueError('receipt does not bind both policy documents')
        if replay:
            publication_storage.finish_entry(root/POLICY_PUBLICATION,error_type=PolicyDirectoryError)
        for name,(path,data,_) in zip(state.TARGETS,planned,strict=True):
            actual = _hash_file(path) if path.exists() else None
            if actual not in (files[name]['before_hash'],files[name]['after_hash']):
                raise _conflict()
            if actual != files[name]['after_hash']:
                _replace(path,data)
            else:
                publication_storage.finish_entry(path,error_type=PolicyDirectoryError)
        if documents(root)!=after:
            raise _conflict()
        receipt = {**receipt,'token':stored['epoch'],'root':pending['root']}
        _save(root,dict(version=1,epoch=uuid.uuid4().hex,pending=None,
                         head={name:files[name]['after_hash'] for name in state.TARGETS},
                         receipts={**stored['receipts'],pending['intent']:receipt}))
        return receipt
    except CorrectionError:
        raise
    except (KeyError,ValueError,TypeError,OSError) as error:
        raise state.interrupted(write=True) from error


def resume(root, intent):
    """Resume only the original request, or acknowledge its earlier receipt."""
    _require_lock(root)
    stored = state.read(root,write=True)
    pending = stored['pending']
    if pending is not None:
        if pending.get('intent')!=intent:
            raise state.interrupted(write=True)
        return _finish(root,stored,replay=True)
    receipt = stored['receipts'].get(intent)
    if receipt is not None and receipt.get('root')==_physical_scope(root):
        return _acknowledge(root,stored,receipt)
    return None


def recovery_status(root):
    stored = state.read(root)
    pending = stored['pending']
    if pending is None:
        return None
    try:
        if pending['root']!=_physical_scope(root):
            raise ValueError('policy recovery belongs to a different workspace')
        receipt = pending['receipt']
        description = pending['description']
        return dict(token=stored['epoch'],id=receipt['id'],restated=receipt['restated'],
                    affected_months=receipt['affected_months'],effective_from=description['effective_from'],
                    summary=description['summary'])
    except (KeyError,ValueError,TypeError) as error:
        raise state.interrupted(detail='政策发布记录无法核实，请保留账本文件后核对。') from error


def recover(root, token):
    # Complete only the already approved revision shown by recovery status.
    _require_lock(root)
    stored = state.read(root,write=True)
    if stored['pending'] is not None and stored['epoch']==token:
        return _finish(root,stored,replay=True)
    if stored['pending'] is None:
        scope = _physical_scope(root)
        receipt = next((item for item in stored['receipts'].values()
                        if item.get('token')==token and item.get('root')==scope),None)
        if receipt is not None:
            return _acknowledge(root,stored,receipt)
    raise CorrectionError('待完成的政策修订已有变化，请重新读取。',code='policy_recovery_stale',status=409)


def _acknowledge(root, stored, receipt):
    try:
        head = {name:publication_storage.hash_bytes(raw) for name,raw in documents(root).items()}
        if head != stored['head']:
            raise _conflict()
        publication_storage.finish_entry(root/POLICY_PUBLICATION,error_type=PolicyDirectoryError)
    except (KeyError,OSError) as error:
        raise state.interrupted(write=True) from error
    return receipt


def publish(root, *, before, after, intent, receipt, description):
    """Persist the approved intent and both target revisions before any update."""
    _require_lock(root)
    stored = state.read(root,write=True)
    if stored['pending'] is not None:
        raise state.interrupted(write=True)
    for name in state.TARGETS:
        _target(root,name)
    if documents(root)!=before:
        raise _conflict()
    files = {
        name:dict(before_hash=publication_storage.hash_bytes(before[name]),
                  after_hash=publication_storage.hash_bytes(after[name]),
                  after=base64.b64encode(after[name]).decode('ascii'))
        for name in state.TARGETS
    }
    # Only module bootstrap reads the original approved policy while recovery
    # is pending. Ordinary queries stay guarded and cannot see either half.
    pending = dict(root=_physical_scope(root),intent=intent,files=files,receipt=receipt,description=description,
                   bootstrap=base64.b64encode(before['config/policy.yaml']).decode('ascii'))
    prepared = dict(version=1,epoch=uuid.uuid4().hex,pending=pending,receipts=stored['receipts'])
    try:
        _save(root,prepared)
    except OSError as error:
        raise state.interrupted(write=True) from error
    return _finish(root,prepared)


def freeze_genesis_timeline(root, *, before, timeline):
    """Publish the inaugural timeline under the same ownership as revision writes."""
    _require_lock(root)
    state.require_clear(root,write=True)
    target = _target(root,'config/policy-changes.yaml')
    _target(root,'config/policy.yaml')
    if documents(root)!=before:
        raise _conflict()
    _replace(target,timeline)


class FilePolicyPublication:
    """Tie protected policy observations and revisions to their publisher."""
    policy_files = FilePolicyInputs()
    reading = staticmethod(state.reading)
    locked = staticmethod(root_lock.locked_workspace)
    documents = staticmethod(documents)
    revision_documents = staticmethod(read_revision_documents)
    revision = staticmethod(revision)
    publish = staticmethod(publish)
    freeze_genesis_timeline = staticmethod(freeze_genesis_timeline)
    resume = staticmethod(resume)
    recover = staticmethod(recover)
    recovery_status = staticmethod(recovery_status)
