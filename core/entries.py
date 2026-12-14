"""Compatibility bindings for the original entry instructions and query names."""
from functools import partial

from core.adapters.manual_entry_files import _seed_month_file, write_chunks
from core.adapters.month_block_read import auto_block_span, manual_index, read_chunks
from core.adapters.report_source_files import FileReportSources
from core.application.entry_commands import _patch_bill, live_accounts
from core.entry_records import _mint_id as _new_id, classify as _classify
from core.entry_records import (
    AMOUNT_RE, BILL_FIELDS, BILL_ID_RE, CCY_RE, Conflict, DATE_RE, EntryError, ID_PREFIX, KINDS,
    MANUAL_FIELDS, MANUAL_ID_RE, MANUAL_MARK_IN, MANUAL_MARK_OUT, MANUAL_SOURCE, MANUAL_TAG,
    META_ID, META_NOTE, META_RECORDED, META_SOURCE, META_UPDATED,
    _amount, _block_body, _check_version, _chunk_id, _currency as _policy_currency, _marks, _normalize_dated as _dated,
    _parse_chunk, bill_fields_for, bill_index, build_txn,
    category_facets, category_rows, content_of, decompose, effective_note, locate,
    manual_fields, manual_fields_for, manual_patch_fields, manual_replacement_body,
    normalize as _normalize, normalize_manual as _normalize_manual, postings_of, read_override as _read_override, render, resolve_account,
    resolve_category, version_of, view,
)
from core.composition.entry_updates import create_entry as create, delete_entry as delete, update_entry as update


classify = partial(_classify,entry_files=FileReportSources.entry_files)
read_override = partial(_read_override,entry_files=FileReportSources.entry_files)
_mint_id = partial(_new_id,entry_files=FileReportSources.entry_files)


normalize = partial(_normalize, policy_files=FileReportSources.policy_files)
normalize_manual = partial(_normalize_manual, policy_files=FileReportSources.policy_files)
_currency = partial(_policy_currency, policy_files=FileReportSources.policy_files)
_normalize_dated = partial(_dated, policy_files=FileReportSources.policy_files)
