"""Assemble one checked physical root and month for ordinary and candidate posting."""
from contextlib import contextmanager
from datetime import datetime
import os

from config import rules
from core.contracts import request_memo
from core.composition.publication import guard as correction_guard
from core.composition.refund_queries import files as refund_files
from core.adapters import root_lock, run_records, valuation_account_files
from core.adapters.account_declaration_file import ManualCounterWriter
from core.adapters.month_apply_owner import _admitted_apply
from core.adapters.root_lock import locked_workspace
from core.adapters.month_apply_journal import FileApplyJournal
from core.adapters.month_console import debug, say
from core.adapters.month_posting_files import FileMonthPostingFiles
from core.adapters.root_binding import FileRootBinding
from core.application import post_decisions, write_admission
from core.application.ports.root_binding import RootBinding
from core.contracts.errors import ApplyRecoveryError, CorrectionError
from core.refund_scope import invalidate_read_scope, read_scope

@contextmanager
def apply_owner(root, month, *, roots=None, valuation_close=False):
    """Scope a verified ordinary apply to its physical lock and month."""
    location = (roots if roots is not None else FileRootBinding()).fresh_root(root)
    root, scope = location.path, location.identity
    if root != correction_guard.workspace(root) or not root_lock.is_held(scope):
        raise CorrectionError('入账缺少当前账本的写锁。', code='invalid_execution_ticket', status=409)

    private_lease = None
    if write_admission.controlled(root):
        # This is a checked candidate/professional permit, independent of its origin's lease.
        correction_guard.require(root, write=True)
    else:
        held = run_records.read_lock(root)
        if run_records.owns_lease(root, held):
            stage = held.get('stage')
            close_apply = valuation_close and stage == 'close'
            if (stage not in ('apply', 'book', 'all') and not close_apply) or held.get('month') != month:
                raise CorrectionError('当前任务的入账月份或阶段不匹配。', code='invalid_execution_ticket', status=409)
            correction_guard.require_monthly(root, month, 'apply' if close_apply or stage == 'book' else stage)
        elif os.environ.get('LEDGER_RUN_ID'):
            raise CorrectionError('当前账本缺少有效的入账任务票据。', code='invalid_execution_ticket', status=409)
        else:
            # Trusted programmatic entry: we already hold the real write lock.
            correction_guard.require_monthly(root, month, 'apply')
            private_lease = run_records.acquire(root, dict(owner='cli', month=month, stage='apply'))

    try:
        with _admitted_apply(scope, month):
            yield
    finally:
        if private_lease is not None and run_records.read_lock(root) == private_lease:
            run_records.release(root)



class FileMonthPosting(FileMonthPostingFiles):
    say = staticmethod(say)
    legacy_account_writer = staticmethod(ManualCounterWriter)

    def __init__(self, root, month, *, roots: RootBinding, valuation_close=False):
        super().__init__(root, month, rules=rules, debug=debug)
        self.roots = roots
        self.valuation_close = valuation_close

    @contextmanager
    def admit(self, context):
        if context.root != self.root or context.month != self.month:
            raise CorrectionError('入账环境与指定账本或月份不一致。', code='invalid_execution_ticket', status=409)
        if self.roots.fresh_root(self.root).path != self.root:
            raise ApplyRecoveryError('root must be canonical absolute physical root')
        with locked_workspace(self.root), request_memo.fresh():
            with apply_owner(self.root, self.month, roots=self.roots, valuation_close=self.valuation_close):
                correction_guard.require(self.root, write=True)
                yield

    def restore_valuation(self, *, policy_files, writer):
        restored = valuation_account_files.posting_recovery(self.root, self.month,
                                                           policy_files.optional_projection(self.root) or {})
        if restored:
            account_writer = writer if writer is not None else self.legacy_account_writer(self.root)
            valuation_account_files.restore_for_posting(self.root, restored, account_writer)

    def open_journal(self):
        return FileApplyJournal(self.root, self.month)

    def apply_decisions(self, txns, *, writer, now=datetime.now):
        with read_scope():
            try:
                return post_decisions.apply_decisions(
                    self.root, self.month, txns, files=self, writer=writer,
                    say=say, debug=debug, now=now, refund_files=refund_files,
                )
            finally:
                invalidate_read_scope()
