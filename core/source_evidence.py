"""Verify persisted source identity and aggregate evidence for one workspace."""
import hashlib
import json
from pathlib import Path

from core.adapters.read_storage import FileReadStorage, file_ref
from core.contracts import request_memo
from core.contracts.errors import CorrectionError
from core.contracts.period import correction_month
from core.contracts.source_evidence import (
    API_FILES, CONFIG_FILES, INDEX_DIR, PARSER_CONFIG_FILES, PUBLICATION, SOURCE_PUBLISHING,
    _id, attempt_path, digest, error, index_path, parser_config, result_path,
)
from core.contracts.storage_values import FileRef, ReadChangedError, ReadKey, ReadProof, observed_dependencies

_storage = FileReadStorage()


def _bytes(path):
    ref = path if isinstance(path, FileRef) else file_ref(path)
    try:
        return _storage.read_blob(ref).data
    except OSError as exc:
        if exc.filename is not None:
            exc.filename = ref.original_path or ref.physical_path
        raise


def _root_file(root, path):
    try:
        ref = file_ref(path, root=root)
    except (OSError, RuntimeError):
        raise CorrectionError("来源识别文件位置无法核实。", code="source_extraction_conflict", status=409) from None
    if not path.is_relative_to(root) or Path(ref.physical_path) != path:
        raise CorrectionError("来源识别文件位置不属于当前账本的指定文件。", code="source_extraction_conflict", status=409)
    return ref


def _read_index_json(ref):
    import errno
    import os
    import time

    if _storage.probe(ref).revision.kind == 'missing':
        return None, None
    for attempt in range(5):
        try:
            raw = _bytes(ref)
            text=raw.decode('utf-8').replace('\r\n','\n').replace('\r','\n')
            return json.loads(text), hashlib.sha256(raw).hexdigest()
        except PermissionError as exc:
            if (os.name!='nt' or exc.errno!=errno.EACCES
                    or getattr(exc,'winerror',None) not in (None,5,32,33) or attempt==4):raise
            time.sleep(.01*(attempt+1))


def file_digest(path):
    return hashlib.sha256(_bytes(path)).hexdigest()


def read_index_snapshot(root, month):
    """Verify the decoded index and the digest of the exact observed bytes."""
    root = Path(root).resolve()
    correction_month(month)
    ref = _root_file(root, index_path(root, month))
    try:
        with request_memo.capture() as observed:
            value, content_digest = _read_index_json(ref)
        proof = ReadProof(ReadKey('source-index', ref.root, (month,)), observed_dependencies(observed),
                          'source-index.observed.v1', False)
        if not _storage.valid(proof):raise ReadChangedError('Source index changed during collection')
        request_memo.observe(proof)
    except (ValueError, OSError):
        raise error("来源识别记录无法读取，请保留原件后核查。") from None
    if value is None:
        return None, None
    if (not isinstance(value, dict) or type(value.get("version")) is not int
            or value["version"] not in (1, 2) or value.get("month") != month
            or not isinstance(value.get("sources"), dict)):
        raise error("来源识别记录的版本或月份无法核实。")
    if value["version"] == 2:
        from core.contracts.source_bindings import verify_bindings
        try:
            verify_bindings(value)
        except (ValueError, TypeError, KeyError):
            raise error("来源识别记录中的身份依据无法核实。") from None
    return value, content_digest


def read_index(root, month):
    return read_index_snapshot(root, month)[0]



def _file_fingerprint(root, path):
    ref = _root_file(root, path)
    if _storage.probe(ref).revision.kind == 'file':
        return file_digest(ref)
    return None


def aggregate_bytes(root, month):
    """Read this root's canonical extraction while preserving caller path spelling."""
    requested = Path(root) / "ledger" / f"extracted-{month}.bean"
    root = Path(root).resolve()
    correction_month(month)
    ref = _root_file(root, root / "ledger" / f"extracted-{month}.bean")
    if _storage.probe(ref).revision.kind == 'missing':
        return None
    return requested, _bytes(ref)


def aggregate_digest(root, month):
    """Observe only this root's canonical monthly extraction artifact."""
    root = Path(root).resolve()
    correction_month(month)
    return _file_fingerprint(root, root / "ledger" / f"extracted-{month}.bean")


def index_fingerprint(root, month):
    """Get the stored index revision without interpreting its contents."""
    root = Path(root).resolve()
    correction_month(month)
    return _file_fingerprint(root, index_path(root, month))
