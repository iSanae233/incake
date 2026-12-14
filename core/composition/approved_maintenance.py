"""Assemble the professional maintenance recovery boundary for its CLI owners."""
from functools import partial
from core.adapters import maintenance_checkpoints, root_lock
from core.composition.publication import guard
from core.adapters.root_binding import FileRootBinding
from core.maintenance_recovery import MaintenanceRecovery


recovery = MaintenanceRecovery(
    roots=FileRootBinding(), checkpoints=maintenance_checkpoints,
    lock_workspace=root_lock.locked_workspace, holds_lock=root_lock.is_held, require_write=partial(guard.require,write=True),
)
