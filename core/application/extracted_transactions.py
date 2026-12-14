"""Read the official pre-overlay transaction ordering used by review and matching."""
from hashlib import sha256
from io import BytesIO

from core.adapters.extracted_records import extraction_revision, read_extraction, source_index_revision
from core.application.saved_review import revision_for
from core.contracts import queue_identity
from core.contracts.identity import reject_reserved

_extract_cache = {}


def _parse(path, raw):
    from core.journal.core.data import Transaction
    from core.journal.parser import parser

    entries, errors, _ = parser.parse_file(BytesIO(raw), report_filename=str(path))
    return [entry for entry in entries if isinstance(entry, Transaction)], errors


def _merge(root, month, path, transactions, *, mode, source_reads):
    from core.matching_rules import merge_extracted

    return merge_extracted(root,month,path,transactions,mode=mode, source_reads=source_reads)["txns"]


def review_revisions(root, months):
    """Observe revisions only for the periods with a saved extraction."""
    return {month: revision for month in months
            if (revision := extraction_revision(root, month)) is not None}


def raw_transactions(root, month, *, mode_of, source_reads):
    """Index exact recognized transactions, rejecting a malformed extraction."""
    observed = read_extraction(root, month)
    if observed is None:
        return {}
    path, raw = observed
    transactions, errors = _parse(path, raw)
    if errors:
        return {}
    mode = mode_of(root)
    merged = _merge(root,month,path,transactions,mode=mode, source_reads=source_reads)
    return dict(zip(queue_identity.txn_ids(merged), merged))


def extracted_txns(root, month, *, mode_of, source_reads):
    """Replay the review order from the extraction, queue and publication bytes."""
    observed = read_extraction(root, month)
    if observed is None:
        return []
    path, raw = observed
    mode = mode_of(root)
    source_revision = source_index_revision(root, month) or ""
    revision = (sha256(raw).hexdigest()[:16], revision_for(root, month), source_revision[:16], mode)
    cached = _extract_cache.get(str(path))
    if cached and cached[0] == revision:
        return cached[1]
    transactions, _ = _parse(path, raw)
    merged = _merge(root,month,path,transactions,mode=mode, source_reads=source_reads)
    _extract_cache[str(path)] = (revision, merged)
    return merged


def source_index(root, month, *, mode_of, source_reads):
    """Index the official recognized rows before applying any source overlay."""
    transactions = extracted_txns(root,month,mode_of=mode_of, source_reads=source_reads)
    reject_reserved(transactions)
    return dict(zip(queue_identity.txn_ids(transactions), transactions))
