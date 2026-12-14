"""Correction lease and worker completion records under the physical lock."""
from pathlib import Path

from core.adapters import root_lock, run_records
from core.adapters.correction_records import lease_alive, load, owned_marker, save
from core.adapters.json_files import read_json, stamp
from core.contracts.operation_paths import CORRECTION_ACTIVE
from core.domain.correction_lifecycle import matches_draft, settled


def job_finished(root, run_id, returncode, cancelled=False):
    """The run watcher may finish only the correction it actually started."""
    with root_lock.locked_workspace(root):
        active = Path(root)/CORRECTION_ACTIVE
        lease = read_json(active)
        if not lease or lease.get('run_id') != run_id:
            return
        _settle(root, active, lease, returncode=returncode, cancelled=cancelled)


def settle_abandoned(root, lease):
    """An explicit writer may settle the same lease only if its owner is gone."""
    with root_lock.locked_workspace(root):
        active = Path(root)/CORRECTION_ACTIVE
        if read_json(active) != lease or lease_alive(root,lease):
            return False
        return _settle(root, active, lease)


def _settle(root, active, lease, *, returncode=None, cancelled=False):
    draft = load(root, lease['correction_id'])
    if not matches_draft(lease, draft):
        return False
    execution_id = (draft.get('_execution') or {}).get('execution_id')
    recovery = draft['state'] == 'recovery_required' or owned_marker(root,draft['id'],execution_id)
    save(root, settled(draft,lease,recovery_required=recovery,cancelled=cancelled,updated_at=stamp()))
    if not recovery:
        active.unlink(missing_ok=True)
    run_records.finish_matching_lock(root,lease.get('run_id'),returncode=returncode)
    return True
