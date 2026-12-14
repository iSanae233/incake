"""Observe the source identification output for an explicit ledger and month."""
from pathlib import Path

from core import source_evidence


def _extraction_path(root, month):
    return Path(root) / "ledger" / f"extracted-{month}.bean"


def existing_extraction(root, month):
    path = _extraction_path(root, month)
    return path if path.is_file() else None


def read_extraction(root, month):
    return source_evidence.aggregate_bytes(root, month)


def extraction_revision(root, month):
    return source_evidence.aggregate_digest(root, month)


def source_index_revision(root, month):
    return source_evidence.index_fingerprint(root, month)
