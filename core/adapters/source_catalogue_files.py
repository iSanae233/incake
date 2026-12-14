""

from pathlib import Path

from core.adapters.extracted_records import existing_extraction
from core.adapters.extract_sections import extracted_sources
from core.adapters.source_attempt_records import read_attempts
from core.month_files import read_extract_trailer
from core.source_evidence import aggregate_digest, read_index_snapshot
from core.adapters.read_storage import FileReadStorage, file_ref
from core.contracts.operation_paths import UPLOAD_MANIFEST
from core.contracts.source_evidence import CONFIG_FILES, error
from core.contracts.source_formats import CREDENTIAL_EXT, WISE_FUNDING_CSV_GLOB

_storage = FileReadStorage()


def _fingerprint(root, path, *, uploaded):
    ref = file_ref(path, root=root)
    physical = Path(ref.physical_path)
    if not physical.is_relative_to(root):
        raise error("来源资料的位置不属于当前账本。")
    relative = physical.relative_to(root)
    credential_suffix = physical.suffix.lower() in CREDENTIAL_EXT
    protected = (root / "config" / "secrets").resolve()
    if (physical.is_relative_to(protected)
            or (relative.parts and relative.parts[0] == "imports" and credential_suffix
                and physical.name != UPLOAD_MANIFEST)
            or (uploaded and (path.suffix.lower() in CREDENTIAL_EXT or credential_suffix))):
        raise error("凭据不能作为账单资料读取。")
    return _storage.read_blob(ref).revision.content_revision.removeprefix("sha256:")


def config_fingerprints(root):
    root = Path(root).resolve()
    return {name: _fingerprint(root, root / name, uploaded=False)
            for name in CONFIG_FILES if (root / name).is_file()}


def input_fingerprints(root, month, row):
    root = Path(root).resolve()
    folder = root / "imports" / month
    inputs = {name: _fingerprint(root, folder / name, uploaded=True) for name in row["files"]}
    if row["kind"] == "online" and row["channel_id"] == "wise":
        # The resolver reads exact resource IDs across these CSV exports.
        inputs.update({"@" + p.relative_to(root).as_posix(): _fingerprint(root, p, uploaded=True)
                       for p in sorted(root.glob(WISE_FUNDING_CSV_GLOB)) if p.is_file()})
    return inputs



def committed_recognition(root, month):
    """Collect the index and exact revision used by the source directory."""
    index, revision = read_index_snapshot(root, month)
    attempts = read_attempts(root, month).get("sources", {})
    return index, revision, attempts


def legacy_recognition(root, month):
    """Observe the prior aggregate, input trailer and sections if available."""
    aggregate = existing_extraction(root, month)
    if aggregate is None:
        return None
    fingerprint = aggregate_digest(root, month)
    remembered_uploads = (read_extract_trailer(aggregate) or {}).get("inputs", {})
    sections = extracted_sources(aggregate)
    return aggregate, fingerprint, remembered_uploads, sections
