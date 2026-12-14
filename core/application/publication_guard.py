"""Admit publication based on explicit physical records and root ownership."""
from contextlib import contextmanager
from functools import wraps
from pathlib import Path

from core.contracts.errors import CorrectionError, InitializationError
from core.contracts.publication_status import observe_apply_status, observes_status


def _check_apply_pending(pending, retry_month, write):
    if pending:
        if pending == (retry_month,):
            return True
        detail = ('上次入账未完成，请前往待恢复月份重新入账；已保存的确认仍然保留。'
                  if len(pending) == 1 else '多个月份的入账未完成，请保留文件和任务日志，先核对恢复顺序。')
        raise CorrectionError(detail, code='apply_recovery_required',
                              status=409 if write else 503, pending_months=list(pending))
    return False


class PublicationGuard:
    def __init__(self, records):
        self._records = records
        self.epoch = records.generation
        self.owner = records.owner
        self.pending_apply_months = records.pending_apply_months

    def require_visible(self, root):
        self.require(root)

    def workspace(self, root):
        return self._records.workspace_for(self._records.bind(root).path)


    def key(self, root):
        return self._records.bind(root).identity


    def require_apply_clear(self, root, *, retry_month=None, write=False):
        """Check recovery admission without invoking any other workflow or recovery."""
        return _check_apply_pending(self.pending_apply_months(root), retry_month, write)


    def require(self, root, *, write=False, allow_initialization_state=False, settle_stale=True):
        self._require(root, write=write, allow_initialization_state=allow_initialization_state,
                 settle_stale=settle_stale)


    def require_settled_publication(self, root):
        """Check publication barriers and the terminal generation without recovery."""
        self.require(root)
        root = Path(root)
        if self._records.correction_lease(root) is not None:
            raise CorrectionError('账本仍有更正操作。', code='correction_busy', status=409)
        value = self._records.correction_epoch(root)
        if value is not None and (not isinstance(value, dict) or value.get('phase') not in
                                  ('complete', 'rolled_back', 'initialized', 'initialization_rolled_back')):
            raise CorrectionError('账本发布尚未完成。', code='correction_recovery_required', status=409)


    def require_status(self, root, *, frozen=False):
        """Permit the named status/frozen reads while preserving other publication gates."""
        self._require(root, status_only=True, frozen_policy=frozen)


    def observes_apply_status(self, root):
        """Only the verified metadata scope for this physical workspace."""
        return observes_status(self.key(root))


    @contextmanager
    def reading_apply_status(self, root, *, frozen=False):
        """Expose status/frozen facts without adopting the apply worker's write ownership."""
        requested = root
        location = self._records.bind(requested)
        root = location.path
        self.require_status(root,frozen=frozen)
        generation = self._records.correction_generation(root)
        with observe_apply_status(location.identity):
            yield
            self.require_status(root,frozen=frozen)
            if (location != self._records.bind(requested)
                    or generation != self._records.correction_generation(root)):
                raise CorrectionError('读取期间账本已有更新，请重新读取完整结果。', code='ledger_epoch_changed', status=409)


    def require_monthly(self, root, month, stage):
        """Admit an explicit same-month retry before taking its lease."""
        self._require(root, write=True, retry_month=month if stage == 'apply' else None, use_apply_owner=False)


    def require_policy_recovery_status(self, root):
        self._require(root,frozen_policy=True,settle_stale=False)


    def require_policy_mutation(self, root):
        """The policy PUT alone may verify and continue its own prepared revision."""
        self._require(root,write=True,policy_retry=True)



    def _require(self, root, *, write=False, allow_initialization_state=False, settle_stale=True,
                 retry_month=None, status_only=False, use_apply_owner=True, policy_retry=False,
                 frozen_policy=False, manual_retry=False):
        location = self._records.bind(root)
        supplied = location.path
        root = self._records.workspace_for(supplied)
        archive = supplied != root
        if write and archive:
            raise CorrectionError('历史发行输入只供查看，不能直接写入。',code='archive_readonly',status=409)
        self._records.require_clear_live_documents(
            root,protect_policy=not (archive or frozen_policy or policy_retry),
            protect_manual=not (archive or frozen_policy or manual_retry),write=write)
        scope = self.key(root) if archive else location.identity
        pending = () if archive else self.pending_apply_months(root)
        applying_month = self._records.owned_apply_month(scope) if use_apply_owner else None
        owns_apply = applying_month is not None
        if owns_apply:
            retry_month = applying_month
        if self._records.owns_correction(scope):
            if not status_only:
                _check_apply_pending(pending, retry_month, write)
            return
        if not allow_initialization_state:
            self._records.require_initialized(root,write=write)
        if self._records.source_pending(root):
            raise CorrectionError('上次来源识别尚待恢复，请重新启动识别以恢复完整结果。',
                                  code='source_recovery_required',status=409 if write else 503)
        marker=self._records.correction_marker(root)
        manual_marker = isinstance(marker,dict) and marker.get('kind')=='manual_voucher_move'
        if marker is not None and not (manual_marker and (manual_retry or archive or frozen_policy)):
            raise CorrectionError('更正发行尚未完整结束，请先查看更正记录并完成恢复。',
                                  code='correction_recovery_required',status=409 if write else 503,
                                  correction_id=marker.get('correction_id'))
        lease=self._records.correction_lease(root)
        if lease and self._records.correction_needs_recovery(root,lease):
            raise CorrectionError('上次更正执行尚待恢复，请先处理更正记录。',code='correction_recovery_required',
                                  status=409 if write else 503,correction_id=lease.get('correction_id'))
        if write and (lease is None or settle_stale):
            _check_apply_pending(pending, retry_month, True)
        if write and lease is not None and settle_stale:
            lease=self._records.settle_correction_if_abandoned(root,lease)
        if write and lease is not None:
            raise CorrectionError('更正任务尚未结束，请先查看任务结果。',code='correction_busy',status=409,
                                  correction_id=lease.get('correction_id'))



        writer = self._records.monthly_writer(root, None if archive else pending,
                                                    owned_apply=owns_apply)
        if writer is not None:
            applying, owned = writer
            if not (owned or ((archive or status_only) and applying)):
                raise CorrectionError('账务正在更新，请稍后重新读取。',code='ledger_updating',status=409 if write else 503)
        if not (write or status_only):
            _check_apply_pending(pending, retry_month, False)


    def write_issue(self, root):
        """The normal write guard without stale-lease cleanup or any other write."""
        try:
            self.require(root, write=True, settle_stale=False)
        except (CorrectionError, InitializationError) as exc:
            issue = dict(code=exc.code, detail=exc.detail)
            if exc.code == 'apply_recovery_required':
                issue['pending_months'] = exc.extra['pending_months']
            return issue
        return None


    @contextmanager
    def reading(self, root):
        """Reject a read spanning any publish/rollback, including cache hits.

        This guard itself holds no root mutex while a cached factory calculates;
        the HTTP adapter may hold its ordinary read/write barrier. Factories may
        read other frozen roots without holding a process-wide cache compute lock.
        The monotonic epoch changes at both boundaries, closing the marker race.
        """
        self.require(root)
        before=(self._records.bind(root).identity, self.epoch(root))
        try:
            yield before[1]
        finally:
            # An overlapping publication invalidates both a result and a transient
            # error computed from a mixture of generations.
            self.require(root)
            if (self._records.bind(root).identity, self.epoch(root)) != before:
                raise CorrectionError('读取期间账本已有更新，请重新读取完整结果。',code='ledger_epoch_changed',status=409)


    @contextmanager
    def write_scope(self, root):
        """Hold the physical root through the normal write-admission decision."""
        with self._records.locked_workspace(root):
            self.require(root,write=True)
            yield


    @contextmanager
    def manual_update_scope(self, root):
        """Permit the manual PATCH to verify its exact pending request under the root lock."""
        with self._records.locked_workspace(root) as physical:
            self._require(physical,write=True,manual_retry=True)
            yield physical


    def serialized_write(self, fn):
        @wraps(fn)
        def guarded(root,*args,**kwargs):
            with self.write_scope(root):
                return fn(root,*args,**kwargs)
        return guarded


    def snapshot_read(self, fn):
        @wraps(fn)
        def guarded(root,*args,**kwargs):
            with self.reading(root):return fn(root,*args,**kwargs)
        return guarded
