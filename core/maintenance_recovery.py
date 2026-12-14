"""Verify professional approval, lease ownership and exact checkpoint for replay."""
from contextlib import contextmanager
from pathlib import Path

from core.contracts.admission import _issued_scope
from core.contracts.errors import CorrectionError, RestatementError


class MaintenanceRecovery:
    def __init__(self, *, roots, checkpoints, lock_workspace, holds_lock, require_write):
        self._roots = roots
        self._checkpoints = checkpoints
        self._lock_workspace = lock_workspace
        self._holds_lock = holds_lock
        self._require_write = require_write
        self.snapshot = checkpoints.snapshot

    def bind_for_execution(self,root, backup_parent, *, root_binding=None):
        """Bind independent workspace and backup locations before copying facts."""
        roots = self._roots if root_binding is None else root_binding
        ledger = roots.fresh_root(root).path
        parent = roots.fresh_root(backup_parent).path
        if ledger == parent or ledger in parent.parents or parent in ledger.parents:
            raise RestatementError('备份及执行记录必须位于账本目录之外')
        return roots, ledger, parent



    @contextmanager
    def locked_maintenance(self,root):
        """Hold the physical workspace through qualification, publication and recovery."""
        with self._lock_workspace(root):
            self._require_write(root)
            yield


    def rollback(self,root, state_path, *, root_binding=None, allow_running=False):
        """Restore the checkpoint of an existing external maintenance execution."""
        roots = self._roots if root_binding is None else root_binding
        root = roots.fresh_root(root).path
        with self.locked_maintenance(root):
            self.restore_checkpoint(root, state_path, 'checkpoint' if allow_running else None)
        return dict(restored=True)


    def restore_checkpoint(self,root, state_path, interrupted):
        """Restore only the known backup and checkpoint of this locked execution."""
        if not self._holds_lock(self._roots.fresh_root(root).identity):
            raise RestatementError('维护恢复缺少当前账本的写锁')
        state_path = Path(state_path).resolve()
        state = self._checkpoints.read_checkpoint(state_path) or {}
        status = state.get('status')
        by_status = {'complete': 'after', 'running': 'checkpoint', 'rolling_back': 'failed_after'}
        field = by_status.get(status)
        if field is None or field not in ('after', interrupted) or state.get('root') != str(root):
            raise RestatementError('恢复目标或执行状态不匹配')
        if state_path.name != 'execution.json' or not state.get('backup'):
            raise RestatementError('维护恢复记录缺少关联的执行文件或备份')
        backup = Path(state['backup']).resolve()
        expected = state.get(field)
        if (backup != state_path.parent/'before' or not backup.is_dir()
                or root==backup or root in backup.parents or backup in root.parents):
            raise RestatementError('备份目录必须关联账本外的维护执行记录')
        if not expected or self.snapshot(root)!=expected:
            raise RestatementError('账本在更正后已有其他改动，与完整检查点不一致，不能自动回滚，请保留备份与执行记录')
        before = state.get('before')
        if before is not None and self.snapshot(backup)!=before:
            raise RestatementError('维护备份与执行前记录不一致，未回滚')
        self._checkpoints.restore_files(root, backup, expected)
        state['status']='rolled_back'
        self._checkpoints.save_checkpoint(state_path,state)


    @contextmanager
    def checked_maintenance(self,root,plan,backup,before,state_path,state,*,digest_plan,code_check,root_binding=None):
        """Only checked maintenance boundaries call this after backup/state creation.

        The immutable before image is checked in the backup, not against the ledger
        being legitimately changed by this same execution. Live progress must equal
        the caller's persisted expected state; neither replacement nor lost lock is
        accepted as a generic internal=True bypass.
        """
        roots = self._roots if root_binding is None else root_binding
        original = roots.fresh_root(root)
        root = original.path;backup = roots.fresh_root(backup).path;state_path = Path(state_path)
        physical = original.identity;token=digest_plan(plan)
        if self.snapshot(root)!=before or plan.get('expected_files')!=before:
            raise CorrectionError('维护许可缺少已核实的原账基准。',code='invalid_execution_ticket',status=409)
        if root==backup or root in backup.parents or backup in root.parents:
            raise CorrectionError('维护备份不在独立范围。',code='invalid_execution_ticket',status=409)
        def fresh(operation):
            try:
                saved=self._checkpoints.read_checkpoint(state_path)
                valid=(operation=='issued-write' and self._holds_lock(physical)
                       and digest_plan(plan)==token and code_check() is True
                       and self.snapshot(backup)==before and saved==state
                       and saved.get('root')==str(root) and saved.get('backup')==str(backup)
                       and saved.get('status') in ('applying','reporting','running'))
            except (OSError,ValueError,TypeError):valid=False
            if not valid:raise CorrectionError('维护计划、物理根锁、备份或执行记录已变化。',code='execution_ticket_lost',status=409)
        with _issued_scope(physical,'maintenance-replay',('issued-write',),fresh,
                    target_identity_of=lambda requested: roots.fresh_root(requested).identity) as permit:
            yield permit
