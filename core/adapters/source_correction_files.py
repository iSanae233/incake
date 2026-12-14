"""File operations admitted only for an explicitly controlled source correction."""

from pathlib import Path

import yaml

from core.adapters import review_queue_file, source_overlay, voucher_proof_records
from core.adapters.json_files import atomic_bytes
from core.contracts.admission import current_target_permit
from core.contracts.errors import CorrectionError
from core.contracts.operation_paths import queue_path
from core.contracts.period import correction_month


class FileSourceCorrections:
    def __init__(self, root):
        self.root = Path(root).resolve()

    def require_source_root(self, root):
        if Path(root).resolve() != self.root:
            raise CorrectionError('来源更正与授权候选的账本不一致。',
                                  code='invalid_execution_ticket', status=409)

    def read_source_overlay(self):
        return source_overlay.load(self.root)

    def save_source_overlay(self, document):
        self._save(self.root / source_overlay.PATH, document)

    def read_source_review(self, month):
        month = correction_month(month)
        if queue_path(self.root, month).is_file():
            return review_queue_file.load_queue(self.root, month)
        return None

    def save_source_review(self, month, document):
        self._save(queue_path(self.root, correction_month(month)), document)

    def remember_voucher(self, root, owner, proof):
        self.require_source_root(root)
        current_target_permit(self.root)
        voucher_proof_records.remember_proof(self.root, owner, proof)

    def _save(self, path, document):
        current_target_permit(self.root)
        if path.resolve() != path:
            raise CorrectionError('来源更正文件位置不属于当前候选。',
                                  code='invalid_execution_ticket', status=409)
        atomic_bytes(path, yaml.safe_dump(document, allow_unicode=True, sort_keys=False).encode('utf-8'))
