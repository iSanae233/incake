"""Bound physical and issued facts consumed by original-expense selection."""
from hashlib import sha256
from pathlib import Path

from core import read_context, refund_anchors
from core.adapters.approved_financial_records import read_document as read_approved_document
from core.adapters import source_overlay
from core.adapters.month_inventory import first_reporting_month, known_months
from core.adapters.durable_records import load as ledger_assets
from core.adapters.price_file import acquisition_quotes
from core.adapters import archive_records, issuance_records, manual_link_records, month_posting_records, refund_archive, review_queue_file
from core.adapters.refund_posted import posted_transactions
from core.adapters.policy_documents import FilePolicyInputs
from core.contracts.archive_paths import archive_dir


class FileRefundFacts:
    policy_files = FilePolicyInputs()
    def __init__(self, source_reads):
        self.source_reads = source_reads

    approved_document = staticmethod(read_approved_document)
    known_months = staticmethod(known_months)
    first_reporting_month = staticmethod(first_reporting_month)
    ledger_assets = staticmethod(ledger_assets)
    acquisition_quotes = staticmethod(acquisition_quotes)
    closed = staticmethod(issuance_records.is_closed)
    latest_archive = staticmethod(archive_records.latest_archive)
    saved_queue = staticmethod(review_queue_file.load_queue)
    manual_links = staticmethod(manual_link_records._load)
    source_overlay = staticmethod(source_overlay.load)
    posted = staticmethod(posted_transactions)
    anchored_reference = staticmethod(refund_anchors.anchored_reference)
    retained_proofs = staticmethod(refund_archive.read_proofs)

    def manifest(self, root, month, archive):
        return archive_records.load_manifest(archive_dir(root,month,archive))

    def current_posting(self, root, month, document):
        return (month_posting_records.read_block_stamp(root,month) is not None
                and not month_posting_records.apply_incomplete(root,month)
                and not month_posting_records.apply_changes(root,month,document)['extract_changed'])

    def proof_image_hash(self, root, relative):
        root = Path(root).resolve()
        selected = (root/relative).resolve()
        try:
            selected.relative_to((root/'imports').resolve())
            selected.relative_to(root)
            if not selected.is_file():
                return None
            return sha256(read_context.file_bytes(selected)).hexdigest()
        except (OSError,ValueError):
            return None
