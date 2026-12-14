"""Names shared by producers and durable operation observers."""
from pathlib import Path


CORRECTION_ACTIVE = 'corrections/.active.json'
CORRECTION_PUBLISHING = 'corrections/.publishing.json'
APPLY_EPOCH = 'ledger/.apply-publication-epoch.json'
APPLY_HISTORY = 'runs/apply-recovery'
APPLY_PENDING_PREFIX = '.apply-pending-'
PUBLICATION_EPOCH = 'corrections/.publication-epoch.json'
VOUCHER_ANNOTATIONS = 'metadata/voucher-annotations.json'
SOURCE_CORRECTIONS = 'evidence/source-corrections.yaml'
MANUAL_SOURCE_LINKS = 'evidence/manual-source-links.yaml'
MANUAL_SOURCE_LINK_VERSION = 1
MANUAL_MOVE_PUBLICATION = 'ledger/.manual-voucher-move.json'
UPLOAD_MANIFEST = '.uploads.yaml'
SOURCE_PUBLISHING = 'ledger/.source-extraction-pending.json'
POLICY_PUBLICATION = 'config/.policy-publication.json'


def source_result_path(root, run_id):
    return Path(root) / 'runs' / f'{run_id}.sources.json'


def month_file(root, month):
    """月账本序时账文件路径。"""
    return Path(root) / "ledger" / month[:4] / f"{month[5:7]}.bean"


def queue_path(root, month):
    return root / "review" / f"{month}.yaml"
