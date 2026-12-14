"""Publish an exact manual voucher move to its two months and required include."""
import base64
import json
from pathlib import Path
import sys
import uuid

from core import blocks
from core.adapters import publication_records, publication_storage, root_lock, storage_atomic
from core.adapters.month_block_read import _chunk_id, _marks, _parse_chunk, manual_chunks
from core.contracts.errors import CorrectionError
from core.contracts.identity import MANUAL_VOUCHER_ID
from core.contracts.operation_paths import CORRECTION_PUBLISHING, MANUAL_MOVE_PUBLICATION, month_file
from core.contracts.period import correction_month


def _error(code='manual_voucher_recovery_required'):
    detail = ('发现移动之外的文件改动，手工凭证保持待恢复。' if code=='manual_voucher_recovery_conflict'
              else '手工凭证尚未完成跨月移动，请重新提交同一次修改。')
    return CorrectionError(detail,code=code,status=409)


def _replace(path, data):
    darwin = sys.platform=='darwin'
    storage_atomic.replace_bytes(path,data,sharing_attempts=5,
                                 mode_policy='preserve-posix' if darwin else 'legacy-temp',
                                 sync_directory=darwin)


def _save(root, state, *, pending=False):
    name = CORRECTION_PUBLISHING if pending else MANUAL_MOVE_PUBLICATION
    _replace(_safe(root/name),
             (json.dumps(state,ensure_ascii=False,sort_keys=True,indent=2)+'\n').encode('utf-8'))


def _safe(path):
    if path.resolve()!=path or path.is_symlink() or (path.exists() and not path.is_file()):
        raise _error('manual_voucher_recovery_conflict')
    return path


def _require_lock(root):
    location = publication_records.bind(root)
    if not root_lock.is_held(location.identity):
        raise CorrectionError('手工凭证移动缺少当前账本的写锁。',code='invalid_execution_ticket',status=409)
    return location


def _is_digest(value):
    return isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


def _create_path(root, key):
    # Only the digest goes into the path. Receipts belong to this physical
    # ledger, not the browser session or the latest move publication.
    location = _require_lock(root)
    if not _is_digest(key):
        raise ValueError('invalid manual create digest')
    return _safe(location.path / 'ledger' / '.manual-creates' / (key + '.json'))


def read_create(root, key):
    raw = _raw(_create_path(root, key))
    if raw is None:
        return None
    try:
        record = json.loads(raw)
        if (isinstance(record, dict) and record.get('key') == key
                and MANUAL_VOUCHER_ID.fullmatch(record['entry_id'])
                and isinstance(record['complete'], bool)
                and _is_digest(record['request']) and _is_digest(record['voucher_hash'])):
            return record
    except (ValueError, KeyError, TypeError):
        pass
    raise CorrectionError('无法核实这次记账回执，请先核对账本。', 'idempotency_key', 'entry_receipt_invalid', 409)


def save_create(root, record):
    _replace(_create_path(root, record['key']), json.dumps(record, sort_keys=True).encode('utf-8'))


def month_included(root, month):
    main = _safe(_require_lock(root).path / 'main.bean')
    return main.is_file() and blocks.render_month_include(_text(_raw(main)), month) is None


def finish_include(root, month):
    blocks.ensure_month_include(_require_lock(root).path, month)
    if not month_included(root, month):
        raise CorrectionError('无法确认原凭证已纳入账本。', 'idempotency_key', 'entry_receipt_stale', 409)


def _raw(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _text(raw):
    return (raw or b'').decode('utf-8').replace('\r\n','\n').replace('\r','\n')


def _digest(path):
    return publication_storage.hash_bytes(_raw(path))


def _format_month(path, month, old, chunks):
    header = f'; {month} 序时账（自动块由 close_month.py 维护）'
    current = _text(old)
    if not current.strip():
        current = ('\n\n'.join((header,blocks.AUTO_MARK_IN.format(month=month),
                                 blocks.AUTO_MARK_OUT.format(month=month)))+'\n')
    body = '\n\n'.join(chunks).splitlines()
    return blocks.render_appended_block(path,current,*_marks(month),body)[0].encode('utf-8')


def _targets(root, old_month, new_month, *, prepaid=False, opening=False):
    correction_month(old_month)
    correction_month(new_month)
    if old_month == new_month and not prepaid:
        raise ValueError('manual publication needs two different months')
    paths = ([] if not opening else [root/'accounts.bean']) + [month_file(root,old_month)]
    if old_month != new_month:
        paths.append(month_file(root,new_month))
    paths.append(root/'main.bean')
    return {p.relative_to(root).as_posix():_safe(p) for p in paths}


def _finish(root, state, *, retry=False):
    try:
        if (state['root']!=publication_records.bind(root).identity
                or not MANUAL_VOUCHER_ID.fullmatch(state['entry_id'])):
            raise ValueError('unbound manual voucher move')
        targets = _targets(root,state['old_month'],state['new_month'],
                           prepaid=state.get('prepaid') is True, opening=state.get('opening') is True)
        names = tuple(targets)
        files = state['files']
        if set(files) not in (set(names[:-1]),set(names)):
            raise ValueError('invalid manual voucher targets')
        planned = publication_storage.checked_replacements(
            {name:files[name] for name in names if name in files},target_of=targets.__getitem__,
            read_digest=_digest,conflict=lambda:_error('manual_voucher_recovery_conflict'))
        if any(data is None for _,data,_ in planned):
            raise ValueError('manual voucher move cannot remove a ledger file')
        marker = _safe(root/CORRECTION_PUBLISHING)
        if retry:
            publication_storage.finish_entry(marker,error_type=publication_storage.DirectoryEntryError)
        for row,(path,data,_) in zip((files[name] for name in names if name in files),planned,strict=True):
            current = _digest(path)
            if current not in (row['before_hash'],row['after_hash']):
                raise _error('manual_voucher_recovery_conflict')
            if current!=row['after_hash']:
                _replace(path,data)
            else:
                publication_storage.finish_entry(path,error_type=publication_storage.DirectoryEntryError)
        if any(_digest(targets[name])!=row['after_hash'] for name,row in files.items()):
            raise _error('manual_voucher_recovery_conflict')
        completed = {name:state[name] for name in ('root','intent','entry_id','old_month','new_month','voucher_hash')}
        completed.update(version=1,phase='complete',generation=uuid.uuid4().hex)
        _save(root,completed)
        publication_storage.finish_entry(marker,remove=True,error_type=publication_storage.DirectoryEntryError)
        return completed
    except CorrectionError:
        raise
    except (KeyError,TypeError,ValueError,OSError) as error:
        raise _error() from error


def resume(root, intent):
    """Retry exactly the prior request from the same locked workspace."""
    location = _require_lock(root)
    state = publication_records.manual_move(location.path)
    if state is None:
        return None
    if not isinstance(state,dict) or state.get('version')!=1:
        raise _error()
    same = state.get('intent')==intent and state.get('root')==location.identity
    if state.get('phase')=='complete':
        if same:
            try:
                publication_storage.finish_entry(location.path/CORRECTION_PUBLISHING,
                                                 error_type=publication_storage.DirectoryEntryError)
            except OSError as error:
                raise _error() from error
            return state
        return None
    if state.get('phase')!='prepared' or not same:
        raise _error()
    return _finish(location.path,state,retry=True)


def pending_new_prepaid(root, intent):
    """Recognize the original prepared purchase without running its recovery."""
    location = _require_lock(root)
    marker = publication_records.correction_marker(location.path)
    return (isinstance(marker, dict) and marker.get('kind') == 'manual_voucher_move'
            and marker.get('phase') == 'prepared' and marker.get('prepaid') is True
            and marker.get('root') == location.identity and marker.get('intent') == intent)


def resume_new_prepaid(root, intent):
    # Equal previously completed purchases are distinct payments. Only an
    # outstanding publication indicator identifies a retry of this creation.
    if publication_records.correction_marker(root) is None:
        return None
    return resume(root, intent)


def publish(root, entry_id, old_month, new_month, original, replacement, intent):
    """Install only this identified voucher's old month, destination and main include."""
    location = _require_lock(root)
    root = location.path
    publication_records.require_manual_move_clear(root,write=True)
    if publication_records.correction_marker(root) is not None or not MANUAL_VOUCHER_ID.fullmatch(entry_id):
        raise _error('manual_voucher_recovery_conflict')
    paths = _targets(root,old_month,new_month)
    names = tuple(paths)
    old, new, main = (_raw(path) for path in paths.values())
    old_chunks = manual_chunks(_text(old),old_month)
    new_chunks = manual_chunks(_text(new),new_month)
    matches = [chunk for chunk in old_chunks if _chunk_id(chunk)==entry_id]
    txn = _parse_chunk(replacement)
    if (matches!=[original] or any(_chunk_id(chunk)==entry_id for chunk in new_chunks)
            or txn is None or (txn.meta or {}).get('manual_id')!=entry_id
            or str(txn.date)[:7]!=new_month):
        raise _error('manual_voucher_recovery_conflict')
    old_chunks.remove(original)
    new_chunks.append(replacement)
    after = [_format_month(paths[names[0]],old_month,old,old_chunks),
             _format_month(paths[names[1]],new_month,new,new_chunks)]
    if main is not None:
        existing = _text(main)
        with_old = blocks.render_month_include(existing,old_month)
        with_new = blocks.render_month_include(with_old or existing,new_month)
        updated = with_new or with_old
        after.append(updated.encode('utf-8') if updated is not None else main)
    files = {
        name:dict(before_hash=publication_storage.hash_bytes(before),
                  after_hash=publication_storage.hash_bytes(data),
                  after=base64.b64encode(data).decode('ascii'))
        for name,before,data in zip(names,(old,new,main),after)
    }
    if any(_digest(paths[name])!=row['before_hash'] for name,row in files.items()):
        raise _error('manual_voucher_recovery_conflict')
    state = dict(version=1,kind='manual_voucher_move',phase='prepared',generation=uuid.uuid4().hex,root=location.identity,
                 entry_id=entry_id,old_month=old_month,new_month=new_month,intent=intent,files=files,
                 voucher_hash=publication_storage.hash_bytes(replacement.encode('utf-8')))
    try:
        _save(root,state,pending=True)
    except OSError as error:
        raise _error() from error
    return _finish(root,state)


def publish_prepaid(root, entry_id, old_month, new_month, original, replacement, intent, opening):
    """Publish the authorized manual voucher and any first asset declaration together."""
    from core.domain.prepayments import registration

    location = _require_lock(root)
    root = location.path
    publication_records.require_manual_move_clear(root, write=True)
    if publication_records.correction_marker(root) is not None or not MANUAL_VOUCHER_ID.fullmatch(entry_id):
        raise _error('manual_voucher_recovery_conflict')
    txn = _parse_chunk(replacement)
    if (txn is None or (txn.meta or {}).get('manual_id') != entry_id or str(txn.date)[:7] != new_month
            or registration(txn) is None):
        raise _error('manual_voucher_recovery_conflict')
    targets = _targets(root, old_month, new_month, prepaid=True, opening=opening is not None)
    data = {name:_raw(path) for name,path in targets.items()}
    agenda = {}
    if opening is not None:
        path, before, updated = opening
        if path != targets['accounts.bean'] or before != data['accounts.bean']:
            raise _error('manual_voucher_recovery_conflict')
        agenda['accounts.bean'] = updated

    old_path = month_file(root, old_month)
    old_name = old_path.relative_to(root).as_posix()
    old_chunks = manual_chunks(_text(data[old_name]), old_month)
    hits = [index for index, chunk in enumerate(old_chunks) if _chunk_id(chunk) == entry_id]
    if (original is None and (hits or old_month != new_month) or original is not None and
            (len(hits) != 1 or old_chunks[hits[0]] != original)):
        raise _error('manual_voucher_recovery_conflict')
    if old_month == new_month:
        if hits:
            old_chunks[hits[0]] = replacement
        else:
            old_chunks.append(replacement)
    else:
        old_chunks.pop(hits[0])
        new_path = month_file(root, new_month)
        new_name = new_path.relative_to(root).as_posix()
        new_chunks = manual_chunks(_text(data[new_name]), new_month)
        if any(_chunk_id(chunk) == entry_id for chunk in new_chunks):
            raise _error('manual_voucher_recovery_conflict')
        new_chunks.append(replacement)
        agenda[new_name] = _format_month(new_path, new_month, data[new_name], new_chunks)
    agenda[old_name] = _format_month(old_path, old_month, data[old_name], old_chunks)
    if data['main.bean'] is None:
        raise _error('manual_voucher_recovery_conflict')
    main = _text(data['main.bean'])
    with_old = blocks.render_month_include(main, old_month) or main
    agenda['main.bean'] = (blocks.render_month_include(with_old, new_month) or with_old).encode('utf-8')

    files = {name:{'before_hash':publication_storage.hash_bytes(data[name]),
                   'after_hash':publication_storage.hash_bytes(value),
                   'after':base64.b64encode(value).decode('ascii')} for name,value in agenda.items()}
    if any(_digest(targets[name]) != row['before_hash'] for name,row in files.items()):
        raise _error('manual_voucher_recovery_conflict')
    state = dict(version=1,kind='manual_voucher_move',phase='prepared',generation=uuid.uuid4().hex,
                 root=location.identity,entry_id=entry_id,old_month=old_month,new_month=new_month,
                 intent=intent,files=files,prepaid=True,opening=opening is not None,
                 voucher_hash=publication_storage.hash_bytes(replacement.encode('utf-8')))
    try:
        _save(root,state,pending=True)
    except OSError as error:
        raise _error() from error
    return _finish(root,state)
