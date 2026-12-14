""
from hashlib import sha256
from pathlib import Path

from core.journal.core.data import Transaction
from core.journal.parser import parser

from core import refund_anchors, source_evidence
from core.candidate_book import input_file_names
from core.adapters.approved_financial_records import read_document as read_approved_document
from core.adapters import source_overlay
from core.adapters import correction_draft_file, correction_records, interim_records, manual_link_records, month_block_read, report_inputs, review_queue_file, voucher_note_file
from core.contracts.errors import CorrectionError
from core.adapters.legacy_read_identity import root_key
from core.adapters.maintenance_fingerprint import execution_runtime, source_fingerprint
from core.contracts.legacy_hash import transaction_content
from core.contracts.operation_paths import VOUCHER_ANNOTATIONS, queue_path
from core.contracts.period import correction_month


class FileCorrectionFacts:
    def __init__(self, source_reads):
        self.source_reads = source_reads

    approved_document = staticmethod(read_approved_document)
    workspace_key = staticmethod(root_key)
    issued_digests = staticmethod(report_inputs.issue_digests)
    confirmed_interim = staticmethod(interim_records.read)
    refund_anchors = staticmethod(refund_anchors.read_anchors)
    correction_draft = staticmethod(correction_records.load)
    review_draft = staticmethod(correction_draft_file.read_draft)
    manual_links = staticmethod(manual_link_records._load)
    source_overlay = staticmethod(source_overlay.load)
    owned_corrections = staticmethod(correction_records._all)
    annotation_document = staticmethod(voucher_note_file.read_notes)
    source_identity = staticmethod(source_evidence.read_index)

    def completed_corrections(self, root):
        return tuple(item for item in correction_records._all(root) if item['state']=='completed')
    extraction_revision = staticmethod(interim_records.extract_revision)

    program_fingerprint = staticmethod(source_fingerprint)
    execution_fingerprint = staticmethod(execution_runtime)

    def input_fingerprints(self, root):
        root = Path(root)
        return {name:sha256((root/name).read_bytes()).hexdigest() for name in input_file_names(root)}

    def review_revision(self, root, month):
        return review_queue_file.rev_of(queue_path(Path(root),correction_month(month)))

    def annotation_revision(self, root):
        annotation = Path(root)/VOUCHER_ANNOTATIONS
        return sha256(annotation.read_bytes()).hexdigest() if annotation.is_file() else None

    def manual_transactions(self, root, month):
        return {key: item['txn'] for key,item in month_block_read.manual_index(root).items() if item['month']==month}

    def changed_extraction(self, frozen, root, month):
        name = f'ledger/extracted-{correction_month(month)}.bean'
        changed = _changed_bytes(Path(frozen)/name,Path(root)/name)
        return tuple(sha256(raw).hexdigest() for raw in changed) if changed else None

    def changed_opening(self, frozen, root):
        left,right = Path(frozen)/'opening.bean',Path(root)/'opening.bean'
        if _changed_bytes(left,right) is None:
            return None
        originals,replacements = _opening_transactions(left),_opening_transactions(right)
        return (originals,replacements) if originals!=replacements else None


def _changed_bytes(left,right):
    try:
        before,after = left.read_bytes(),right.read_bytes()
    except FileNotFoundError:
        return None
    return (before,after) if before!=after else None


def _opening_transactions(path):
    values,errors,_ = parser.parse_file(str(path))
    if errors:
        raise CorrectionError('期初资料无法读取，请先核查原始开账依据',code='opening_invalid',status=409)
    return [transaction_content(txn) for txn in values if isinstance(txn,Transaction)]
