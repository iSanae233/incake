"""Read the exact posted refund population from an included month file."""
from pathlib import Path

from core.journal.core import data
from core.journal.parser import parser

from core.adapters.month_block_read import auto_block_span
from core.adapters.monthly_records import _in_main
from core.contracts import operation_paths, queue_identity
from core.contracts.errors import RefundLinkError


_FIELD = 'refund.original'
STALE = 'refund_source_stale'


def posted_transactions(root, month):
    """Parse the effective month block without loading other ledger roots."""
    if not _in_main(Path(root), month):
        return {}
    path = operation_paths.month_file(root, month)
    if not path.is_file():
        return {}
    parsed, errors, _ = parser.parse_file(str(path))
    if errors:
        raise RefundLinkError("原入账来源无法读取，请核对来源", _FIELD, STALE)
    span = auto_block_span(root, month)
    bill, result = [], {}
    for txn in parsed:
        if not isinstance(txn, data.Transaction) or f"{txn.date:%Y-%m}" != month:
            continue
        meta = txn.meta or {}
        if meta.get("manual_id"):
            tid = str(meta["manual_id"])
            if tid in result:
                raise RefundLinkError("原单身份重复，请重新核对", _FIELD, STALE)
            result[tid] = txn
        elif span and span[1] <= meta.get("lineno", -1) <= span[2]:
            bill.append(txn)
    result.update(zip(queue_identity.txn_ids(bill), bill))
    return result
