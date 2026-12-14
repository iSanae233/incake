""
from core.adapters.policy_documents import FilePolicyInputs
from core.application.matching_diagnostics import _fmt_record, _month_merged, findings as _findings
from core.composition.source_reads import files as _source_files
from core.domain.policy_rules import matching_merge_mode
from core.matching_facts import cash_leg, REVERSAL_TAG, REVERSAL_PAIR_KEY, MERGE_SOURCES_KEY, MERGE_ROUND_KEY, UNCATEGORIZED
from core.matching_rules import (
    DEFAULT_MERGE_MODE,
    MERGE_MODES,
    MERGE_TAG,
    TRANSFER_WINDOW_DAYS,
    TRANSFER_FIELD,
    TRANSFER_TAG,
    REVERSAL_WINDOW_DAYS,
    REVERSAL_MARKERS,
    cash_of,
    keyed_postings,
    pair,
    extracted_sources,
    with_sources,
    merge_plan,
    apply_plan,
    merge_notes,
    transfer_plan,
    transfer_notes,
    reversal_plan,
    apply_reversals,
    reversal_notes,
    queue_decisions,
    merge_extracted as _merge_extracted,
    _merged_entry,
)


_policy_files = FilePolicyInputs()


def merge_mode(root, pol=None):
    if pol is not None:
        return matching_merge_mode(pol)
    return _policy_files.matching_mode(root)


def merge_extracted(root, month, path, txns, mode=None, cash=None, *, memberships=None,
                    bind_published=True, decisions=None, source_reads=None):
    selected = _policy_files.matching_mode(root) if mode is None else mode
    return _merge_extracted(root,month,path,txns,selected,cash,memberships=memberships,
                            bind_published=bind_published,decisions=decisions,
                            source_reads=_source_files if source_reads is None else source_reads)



def findings(root, month, generated_at=None, *, bill_reader, book_reader):
    return _findings(root,month,generated_at,bill_reader=bill_reader,book_reader=book_reader,
                     mode=_policy_files.matching_mode(root))
