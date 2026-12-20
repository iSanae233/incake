"""Fresh, uncached observations of the workspace publication protocol."""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import os
from pathlib import Path
import re

from core.adapters import correction_leases, correction_records, initialization_state, policy_publication_state, root_lock, run_records
from core.adapters.month_apply_owner import current_apply_owner
from core.adapters.root_binding import FileRootBinding
from core.adapters.root_lock import locked_workspace
from core.contracts.errors import CorrectionError, WalletError
from core.contracts.operation_paths import (
    APPLY_EPOCH, CORRECTION_ACTIVE, CORRECTION_PUBLISHING, MANUAL_MOVE_PUBLICATION, POLICY_PUBLICATION, PUBLICATION_EPOCH, SOURCE_PUBLISHING,
)


_APPLY_MARKER = re.compile(r'\.apply-pending-((?!0000)[0-9]{4}-(?:0[1-9]|1[0-2]))')
_roots = FileRootBinding()
_owner = ContextVar('correction_root_owner', default=None)
_APPLY_STAGES = ('apply', 'book', 'all')


def workspace_for(location):
    """Map an issued inputs tree to the workspace publishing that version."""
    if (location.name == 'inputs' and location.parent.parent.parent.name == 'archives'
            and location.parent.name.startswith('v')):
        return location.parents[3]
    return location


def bind(root):
    return _roots.fresh_root(root)


def _read_marker(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None
    except (ValueError, OSError):
        return {'corrupt':True}


def pending_apply_months(root):
    """Include legacy, malformed and committed apply pointers."""
    try:
        with os.scandir(Path(root)/'ledger') as items:
            return tuple(sorted(match[1] for item in items
                                if (match := _APPLY_MARKER.fullmatch(item.name))))
    except FileNotFoundError:
        return ()


def manual_move(root):
    root = Path(root).resolve()
    pending = correction_marker(root)
    if isinstance(pending,dict) and pending.get('kind')=='manual_voucher_move':
        return pending
    path = root/MANUAL_MOVE_PUBLICATION
    if path.is_symlink() or (path.exists() and (not path.is_file() or path.resolve() != path)):
        return {'corrupt': True}
    return _read_marker(path)


def require_manual_move_clear(root, *, write=False):
    value = manual_move(root)
    if value is not None and (not isinstance(value,dict) or value.get('phase') != 'complete'):
        raise CorrectionError('手工凭证尚未完成跨月移动，请重新提交同一次修改。',
                              code='manual_voucher_recovery_required',status=409 if write else 503)


def require_clear_live_documents(root, *, protect_policy, protect_manual, write):
    """Pending live policy and manual publications have their own retry owners."""
    from core.adapters import registration_store
    journal = Path(root) / registration_store.JOURNAL
    if journal.exists() or journal.is_symlink():
        try:
            with locked_workspace(root):
                registration_store.recover(root)
        except (OSError, ValueError, WalletError):
            raise CorrectionError('无法核实中断的账户添加操作，请保留原件并检查账本。',
                                  code='registration_recovery_required', status=409 if write else 503) from None
    if protect_policy:
        policy_publication_state.require_clear(root,write=write)
    if protect_manual:
        require_manual_move_clear(root,write=write)


def require_initialized(root, *, write):
    initialization_state.require(root,write=write)


def owned_apply_month(scope):
    admission = current_apply_owner(scope)
    return admission['month'] if admission is not None else None


def source_pending(root):
    return (root/SOURCE_PUBLISHING).exists()


def correction_marker(root):
    return _read_marker(root/CORRECTION_PUBLISHING)


def correction_lease(root):
    return _read_marker(root/CORRECTION_ACTIVE)


def unfinished_execution(root, identity):
    directory = root/'corrections/executions'/str(identity)
    wal = _read_marker(directory/'wal.json')
    return bool(wal and wal.get('phase') != 'rolled_back' and not (directory/'commit.json').exists())


def correction_needs_recovery(root, lease):
    return (lease.get('kind') in ('execute','recover')
            and unfinished_execution(root,lease.get('identity',''))
            and not correction_records.lease_alive(root,lease))


def settle_correction_if_abandoned(root, lease):
    if correction_records.lease_alive(root,lease):
        return lease
    correction_leases.settle_abandoned(root,lease)
    return correction_lease(root)


def correction_epoch(root):
    return _read_marker(root/PUBLICATION_EPOCH)


def _epoch_bytes(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def correction_generation(root):
    return _epoch_bytes(root/PUBLICATION_EPOCH)


def generation(root, *, parent=True):
    """Observe the generation appropriate to live versus issued inputs."""
    supplied = Path(root)
    location = bind(supplied).path if parent else supplied
    base = workspace_for(location) if parent else location
    correction = correction_generation(base)
    apply = _epoch_bytes(base/APPLY_EPOCH) if not parent or location == base else None
    if apply is None:
        result = '' if correction is None else hashlib.sha256(correction).hexdigest()
    else:
        values = (b'' if correction is None else hashlib.sha256(correction).digest(),
                  hashlib.sha256(apply).digest())
        result = hashlib.sha256(b'apply-v1\0' + b'\0'.join(values)).hexdigest()
    policy = _epoch_bytes(base/POLICY_PUBLICATION) if not parent or location == base else None
    if policy is not None:
        result = hashlib.sha256(b'policy-v1\0'+result.encode()+hashlib.sha256(policy).digest()).hexdigest()
    if not parent or location == base:
        manual = manual_move(base)
        if manual is not None:
            observed = (manual.get('phase'),manual.get('generation')) if isinstance(manual,dict) else None
            result = hashlib.sha256(b'manual-voucher-v1\0'+result.encode()+repr(observed).encode()).hexdigest()
    return result

@contextmanager
def owner(root):
    scope = bind(root).identity
    if not root_lock.is_held(scope):
        raise CorrectionError('更正操作缺少当前账本的写锁。',code='invalid_execution_ticket',status=409)
    token=_owner.set(scope)
    try:yield
    finally:_owner.reset(token)



def owns_correction(scope):
    return _owner.get() == scope and root_lock.is_held(scope)


def monthly_writer(root, pending, *, owned_apply):
    """Observe the real process lease and the current process's ownership."""
    held = run_records.read_lock(root)
    if not isinstance(held,dict) or held.get('stage') not in (*_APPLY_STAGES,'close'):
        return None
    applying = held['stage']=='apply' or (held['stage'] in _APPLY_STAGES and held.get('month') in
                                         (pending_apply_months(root) if pending is None else pending))
    if not run_records.lease_is_live(root,held):
        return None
    return applying, owned_apply or run_records.owns_lease(root,held)
