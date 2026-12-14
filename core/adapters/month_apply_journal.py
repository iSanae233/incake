"""Select and drive the supported on-disk apply transaction for one physical month."""
from contextlib import contextmanager
from contextvars import ContextVar

from core.adapters.apply_recovery import ApplyRecovery
from core.adapters.month_apply_owner import require_apply_owner
from core.contracts.errors import CorrectionError
from core import file_transaction as legacy_files


_active_writer = ContextVar('monthly_apply_transaction', default=None)


def require_writer(root, month, writer):
    ""
    require_apply_owner(root, month)
    active = _active_writer.get()
    if active is None or active[:2] != (root, month) or active[2] is not writer:
        raise CorrectionError('月账写入需要当前入账事务。', code='invalid_execution_ticket', status=409)


class FileApplyJournal:
    def __init__(self, root, month):
        require_apply_owner(root, month)
        self._recovery = ApplyRecovery(root, month, publication_epoch=True)
        self._durable = legacy_files.native_apply_platform()
        self._rebuild = False

    def recover(self):
        require_apply_owner(self._recovery.root, self._recovery.month)
        if self._durable:
            self._recovery.recover()
            self._rebuild = self._recovery.status().state == 'legacy_pending'
        else:
            # The legacy writer must never overwrite an unsupported journal.
            self._recovery.check_legacy_marker()

    @contextmanager
    def transaction(self, facts):
        recovery = self._recovery
        require_apply_owner(recovery.root, recovery.month)
        if self._durable:
            files = recovery.transaction(facts, legacy=self._rebuild)
        else:
            files = legacy_files.file_transaction([recovery.root / name for name in recovery.targets],
                               recovery.pending, publication_epoch=recovery.legacy_epoch)
        with files as writer:
            token = _active_writer.set((recovery.root, recovery.month, writer))
            try:
                yield writer
            finally:
                _active_writer.reset(token)
