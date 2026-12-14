"""Compatibility entry for extraction-version checks on a selected workspace."""
from core.adapters.issuance_records import is_closed
from core.application import extraction_versions as rules
from core.application.extraction_versions import (
    MESSAGE, PREFIX, REPORT_ENV, VERSION, WHY_CHANGED, WHY_MISSING, OutdatedExtraction,
    _channel, _legacy_versions, current_versions, format_manifest, make_hook, manifest,
    read_manifest, require_current, required,
)


def check(root, month, path=None, *, for_write=False, versions=None):
    return rules.check(root, month, path, for_write=for_write, versions=versions, is_closed=is_closed)
