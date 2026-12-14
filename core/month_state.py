"""Monthly state adapter and legacy evidence entry points.

MonthFacts owns shared reads; this adapter adds period/workflow projections.
Existing evidence functions remain import-compatible for CLI and writers.
"""
from functools import partial

from core.adapters.issue_markers import write_digests
from core.adapters.month_inventory import known_months
from core.adapters import issuance_records as issued_periods
from core import periods
from core.composition.source_reads import files as source_reads
from core.application.month_status import current_month, month_state
from core.month_facts import (
    ledger_digest,
    uploaded_source_snapshot as _bound_uploaded_source_snapshot,
    input_snapshot as _bound_input_snapshot,
    review_input_snapshot as _review_input_snapshot,
    _observed_input_snapshot as _bound__observed_input_snapshot,
    _input_snapshot as _bound__input_snapshot,
    inputs_digest,
    format_extract_trailer,
    _manifest_seqs,
    last_extract_seq,
    input_changes as compare_inputs,
    _first_close_hint,
    _next_month,
    _ledger_first_month,
    STAGE_LABELS,
    MONTH_RE,
    _TRANSIENT_SUFFIXES,
    WHY_EXTRACT,
    WHY_APPLY_EXTRACT,
    WHY_APPLY_INCOMPLETE,
    WHY_APPLY_DECISIONS,
    WHY_APPLY_OVERRIDES,
    WHY_CLOSE_POLICY,
    WHY_CLOSE_LEDGER,
)
from core.adapters.month_posting_records import (
    _STAMP_RE, apply_changes, apply_incomplete, apply_pending_path,
    close_posting_issue, format_block_stamp, queue_changed_since_apply, read_block_stamp,
)
from core.adapters.month_price_records import _PRICE_DATE_RE, prices_digest
from core.month_files import (
    _INCLUDE_MONTH_RE, main_digest,
    _month_file,
    _mtime,
    _imports_files,
    _reports_ready,
    _newest_report,
    _in_main,
    has_issued,
    is_block_filled,
    read_extract_trailer,
    WORKBOOK_PREFIXES,
    POLICY_DIGEST,
    PRICES_DIGEST,
    MAIN_DIGEST,
    LEDGER_DIGEST,
    CLOSE_SENTINELS,
    EXTRACT_TRAILER_HEAD,
    _INPUTS_RE,
    _INPUT_LINE_RE,
    _EXTRACT_D_RE,
)


def is_closed(root, month):
    return issued_periods.is_closed(root, month, periods.date.today())


def last_closed_month(root):
    return issued_periods.last_closed_month(root, periods.date.today())

def input_changes(root, month, extracted=None, *, source_context=None):
    return compare_inputs(root, month, extracted, is_closed=is_closed, source_reads=source_reads, source_context=source_context)


uploaded_source_snapshot = partial(_bound_uploaded_source_snapshot, source_reads=source_reads)
input_snapshot = partial(_bound_input_snapshot, source_reads=source_reads)
_observed_input_snapshot = partial(_bound__observed_input_snapshot, source_reads=source_reads)
_input_snapshot = partial(_bound__input_snapshot, source_reads=source_reads)


def review_input_snapshot(root, month):
    return _review_input_snapshot(root, month, source_reads=source_reads)
