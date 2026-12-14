"""Compatibility imports for source evidence, status and explicit commands."""
from core.source_evidence import (
    SOURCE_PUBLISHING, INDEX_DIR, PUBLICATION, API_FILES, CONFIG_FILES,
    PARSER_CONFIG_FILES, error, digest, file_digest, index_path, attempt_path,
    result_path, read_index, _id, parser_config,
)
from functools import partial

from core import credentials
from core.source_catalogue import _source_inputs as _read_inputs
from core.source_catalogue import catalogue as _catalogue
from core.composition.legacy_query_scopes import scopes
from core.composition.source_reads import files as source_reads
from core.source_input_snapshot import dependencies_changed as _changed_dependencies, dependency_snapshot as _dependency_snapshot
from core.source_publication import recover_idle, _publication_target, _hash_bytes, recover, publish
from core.source_rules import block as _block, stale_source as _stale_source
from core.source_status import completeness, SourceReadSnapshot, read_snapshot, sources, directory
from core import source_admission
from core.source_admission import require_stage


catalogue = partial(_catalogue, identify_workspace=scopes.root_key, reads=source_reads)
validate_scope = partial(source_admission.validate_scope, identify_workspace=scopes.root_key, reads=source_reads)
_config = source_reads.config_fingerprints
dependency_snapshot = partial(_dependency_snapshot, source_reads=source_reads)
dependencies_changed = partial(_changed_dependencies, source_reads=source_reads)


def _source_inputs(root, month, row):
    return _read_inputs(root,month,row,reads=source_reads,credential_fingerprint=credentials.source_fingerprint)


def declare_coverage(root, month, body, *, queries, write_scope):
    """Report the retired write to legacy clients without modifying records."""
    raise error("账单期间作为资料提示，无需确认。", "coverage", 410, "coverage_declaration_retired")
