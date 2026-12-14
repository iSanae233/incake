"""Bind the original source-link entry points to their selected input reader."""
from functools import partial
from core.adapters.policy_documents import FilePolicyInputs
from core.composition.ledger_queries import queries
from core.application.manual_source_links import (
    PATH, VERSION, MONTH, _can_replace, _cash, _facts, _find_source, _source_key, _summary,
    active_links, apply, candidates, notices, require_resolved, validate,
)
from core.source_link_projection import mark_imported as _mark_imported


mark_imported = partial(_mark_imported,mode_of=FilePolicyInputs().matching_mode,source_files=queries.correction_facts)
