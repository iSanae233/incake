"""Owned candidate inputs, logs and artifacts for one real preview worker."""
from pathlib import Path

from core import refund_anchors
from core.adapters import adjustment_file, manual_entry_files, manual_link_records, voucher_note_file, voucher_proof_records
from core.adapters.source_correction_files import FileSourceCorrections
from core.adapters.month_block_read import read_adjustments
from core.contracts.admission import current_target_permit
from core.adapters.correction_artifacts import rewrite_transactions, save_plan, save_refund_context
from core.adapters.correction_ticket import CorrectionTicket
from core.candidate_book import copy_inputs
from core.contracts.errors import CorrectionError
from core.contracts.operation_paths import month_file
from core.contracts.period import correction_month


class CandidateWorkspace:
    def __init__(self, root, cid, preview_id, ticket):
        if not isinstance(ticket,CorrectionTicket):
            raise CorrectionError('更正预览必须由已验证票据入口建立。',code='invalid_execution_ticket',status=409)
        self._ticket = ticket
        self._identity = (Path(root),cid,preview_id)
        self.directory = ticket.roots.fresh_root(root).path/'corrections/previews'/preview_id
        self.candidate = self.directory/'candidate'
        self._check()

    def _check(self):
        self._ticket.check_origin(*self._identity)
        ledger = self._ticket.roots.fresh_root(self._identity[0]).path
        if self.directory != self.directory.resolve() or self.candidate != self.candidate.resolve():
            raise CorrectionError('候选目录不能通过链接或别名替换。',code='invalid_execution_ticket',status=409)
        if self.directory != ledger/'corrections/previews'/self._identity[2]:
            raise CorrectionError('候选目录已脱离该账本。',code='invalid_execution_ticket',status=409)

    def prepare(self):
        self._check()
        if self.candidate.exists():
            raise CorrectionError('这份预览已经计算，请重新读取结果',code='preview_exists',status=409)
        self.directory.mkdir(parents=True,exist_ok=True)
        copy_inputs(self._identity[0],self.candidate)

    def scope(self):
        self._check()
        return self._ticket.scope(self.candidate)

    def stage_policy_documents(self, documents):
        self._check()
        current_target_permit(self.candidate)
        from core.adapters.json_files import atomic_bytes
        from core.adapters.policy_publication_state import TARGETS

        paths = [self.candidate / name for name in TARGETS]
        if (set(documents) != set(TARGETS) or any(path.resolve() != path or not path.is_file() for path in paths)
                or any(type(value) is not bytes for value in documents.values())):
            raise CorrectionError('候选政策文件无法核实。', code='policy_candidate_invalid', status=409)
        for name, path in zip(TARGETS, paths, strict=True):
            atomic_bytes(path, documents[name])

    def freeze_material_prior_error(self, record, *, finalize):
        self._check()
        current_target_permit(self.candidate)
        from core.adapters.root_lock import locked_workspace

        if record['id'] != self._identity[1]:
            raise CorrectionError('差错披露记录不属于当前候选任务。',
                                  code='material_prior_error_candidate_invalid', status=409)
        with locked_workspace(self.candidate) as candidate:
            return finalize(candidate, self._identity[0], record)

    def save_refund_context(self, months):
        self._check()
        save_refund_context(self.directory,months)

    def read_adjustments(self, month):
        self._check()
        return read_adjustments(self.candidate,correction_month(month))

    def replace_adjustments(self, month, transactions):
        self._check()
        current_target_permit(self.candidate)
        adjustment_file.replace(self.candidate,month,transactions)

    def write_manual_chunks(self, root, month, chunks):
        self._check()
        if self._ticket.roots.fresh_root(root).path!=self.candidate:
            raise CorrectionError('手工分录区不属于该候选账本。',code='invalid_execution_ticket',status=409)
        current_target_permit(self.candidate)
        manual_entry_files.write_chunks(self.candidate,month,chunks)

    def write_prepaid_account(self, root, planned):
        self._check()
        if self._ticket.roots.fresh_root(root).path != self.candidate:
            raise CorrectionError('预付科目登记不属于该候选账本。',code='invalid_execution_ticket',status=409)
        current_target_permit(self.candidate)
        from core.adapters.account_declaration_file import ManualCounterWriter
        from core.adapters.root_lock import locked_workspace
        path, before, content = planned
        with locked_workspace(self.candidate) as physical:
            writer = ManualCounterWriter(physical)
            if writer.previous != before:
                raise CorrectionError('候选科目登记已有变化，请重新预览。',code='accounts_changed',status=409)
            writer.replace(path, content)

    def save_manual_links(self, root, document):
        self._check()
        if self._ticket.roots.fresh_root(root).path!=self.candidate:
            raise CorrectionError('关联记录不属于该候选账本。',code='invalid_execution_ticket',status=409)
        current_target_permit(self.candidate)
        manual_link_records.replace_links(self.candidate,document)

    def remember_voucher(self, root, owner, proof):
        self._check()
        if self._ticket.roots.fresh_root(root).path!=self.candidate:
            raise CorrectionError('凭证证明不属于该候选账本。',code='invalid_execution_ticket',status=409)
        current_target_permit(self.candidate)
        voucher_proof_records.remember_proof(self.candidate,owner,proof)

    def save_reporting_facts(self, root, document):
        self._check()
        if self._ticket.roots.fresh_root(root).path != self.candidate:
            raise CorrectionError('列报依据不属于该候选账本。', code='invalid_execution_ticket', status=409)
        current_target_permit(self.candidate)
        path = self.candidate / 'config/reporting.yaml'
        if path.resolve() != path:
            raise CorrectionError('候选列报依据不能通过链接或别名替换。', code='invalid_execution_ticket', status=409)
        from core.adapters.report_inputs import save_reporting_facts
        save_reporting_facts(self.candidate, document)

    def save_voucher_notes(self, document):
        self._check()
        current_target_permit(self.candidate)
        voucher_note_file.save_notes(self.candidate,document)

    def source_corrections(self):
        self._check()
        current_target_permit(self.candidate)
        return FileSourceCorrections(self.candidate)

    def save_refund_anchors(self, anchors):
        self._check()
        refund_anchors.save_candidate_anchors(self.candidate,anchors)

    def rewrite_refund_postings(self, month, replacements):
        self._check()
        rewrite_transactions(self.candidate,month_file(self.candidate,correction_month(month)),replacements)

    def save_plan(self, plan):
        self._check()
        _,cid,preview_id = self._identity
        if (plan['correction_id'],plan['preview_id']) != (cid,preview_id):
            raise CorrectionError('预览计划不属于该任务。',code='execution_ticket_lost',status=409)
        return save_plan(self.directory,plan)
