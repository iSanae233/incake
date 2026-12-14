"""Observe predecessor source files and the name/version evidence used by extraction."""
import hashlib
import json
from datetime import date, timedelta
from functools import wraps
from pathlib import Path

from core.adapters.read_storage import FileReadStorage, file_ref
from core.contracts import importer_versions, request_memo
from core.contracts.source_formats import shot_month, wallet_filename
from core.contracts.storage_values import (
    ReadChangedError, ReadKey, ReadProof, observed_dependencies as flatten_observations,
)

_storage = FileReadStorage()
_TOKENS = ("wechat-main", "wechat-alt")
_EXTENSIONS = {".xlsx", ".csv"}


def _checked_read(function):
    """Validate captured facts without claiming an external callback's closure."""
    @wraps(function)
    def checked(*args, storage=None, **kwargs):
        with request_memo.capture() as observed:
            result = function(*args, storage=storage, **kwargs)
        # Child proofs can be the only carrier of known facts. Merge their
        # typed dependencies, never their operation-specific completeness.
        proof = ReadProof(ReadKey('history.' + function.__name__),
                          flatten_observations(observed), 'history.observed.v1', False)
        if not (storage or _storage).valid(proof):
            raise ReadChangedError('History inputs changed during ' + function.__name__)
        return result
    return checked


def _target_month(month):
    if isinstance(month, str):
        try:
            year, number = (int(part) for part in month.split("-", 1))
            return date(year, number, 1)
        except (ValueError, TypeError):
            raise ValueError("month must be YYYY-MM") from None
    if isinstance(month, date):
        return date(month.year, month.month, 1)
    raise ValueError("month must be YYYY-MM")


def _previous_dir(root, month):
    target = _target_month(month)
    previous_last = target - timedelta(days=1)
    return Path(root) / "imports" / previous_last.strftime("%Y-%m")


def _prior_files(root, month, storage):
    folder = _previous_dir(root, month)
    ref = file_ref(folder, root=root)
    if storage.probe(ref).revision.kind != 'directory':
        return []
    return [folder / member.name for member in storage.list_dir(ref).members
            if storage.probe(file_ref(folder / member.name, root=root)).revision.kind == 'file']


@_checked_read
def prior_paths(root, month, *, storage=None):
    """Sorted eligible local files from the immediately preceding month."""
    paths = [path for path in _prior_files(root, month, storage or _storage)
             if path.suffix.lower() in _EXTENSIONS
             and (any(token in path.name.lower() for token in _TOKENS)
                  or path.name.lower().startswith("alipay-") and path.suffix.lower()==".csv"
                  or (wallet_filename(path.name) or {}).get('channel') in ('alipay_cn','wechat'))]
    return sorted(paths, key=lambda path: path.name.casefold())


@_checked_read
def prior_shot_paths(root, month, *, storage=None):
    """Uploaded HK originals only; never consult extracted or archived cash."""
    folder = _previous_dir(root, month)
    previous = folder.name
    return sorted((path for path in _prior_files(root, month, storage or _storage)
                   if shot_month(path.name) == previous),
                  key=lambda path: path.name.casefold())


@_checked_read
def _shot_inventory(root, month, *, storage=None):
    """A recorded upload can prove a missing original; absence cannot."""
    path = _previous_dir(root, month) / ".uploads.yaml"
    storage = storage or _storage
    ref = file_ref(path, root=root)
    if storage.probe(ref).revision.kind != 'file':
        return [], False
    try:
        import yaml
        doc = storage.read_yaml(ref).value or {}
        return sorted(name for name in doc.get("files", {})
                      if isinstance(name, str) and Path(name).name == name
                      and shot_month(name) == path.parent.name), False
    except ReadChangedError:
        raise
    except (OSError, ValueError, TypeError, AttributeError, yaml.YAMLError):
        return [], True


def _relative(root, path):
    return path.relative_to(Path(root)).as_posix()


def _canonical_hash(value):
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _file_bytes(root, path, storage):
    blob = storage.read_blob(file_ref(path, root=root))
    if not storage.valid(blob.proof):
        raise ReadChangedError('History input changed while hashing: ' + str(path))
    return blob.data


@_checked_read
def input_dependencies(root, month, *, read_card_accounts, storage=None):
    """Hash prior eligible bytes with the supplied ledger's account bindings."""
    storage = storage or _storage
    paths = prior_paths(root, month, storage=storage)
    raw_files = {}
    imports_root = Path(root) / "imports"
    for path in paths:
        key = "@wechat_bill/imports/" + path.relative_to(imports_root).as_posix()
        try:
            raw_files[key] = hashlib.sha256(_file_bytes(root, path, storage)).hexdigest()
        except ReadChangedError:
            raise
        except OSError:
            raw_files[key] = _canonical_hash({"readable":False})
    release = importer_versions.snapshot()
    versions = {"history": release["wallet_history"], "wechat_multi": release["wechat"],
                "enrich": release["enrich"], "alipay_cn": release["alipay_cn"], "boc": release["boc"],
                "wechathk_shots": release["wechathk_shots"]}
    shot_files = {}
    for path in prior_shot_paths(root, month, storage=storage):
        key = "@wechat_bill/" + _relative(root, path)
        try:
            shot_files[key] = hashlib.sha256(_file_bytes(root, path, storage)).hexdigest()
        except ReadChangedError:
            raise
        except OSError:
            shot_files[key] = _canonical_hash({"readable": False})
    bindings = read_card_accounts(root)
    return {
        "@wechat_bill/versions": _canonical_hash(versions),
        "@wechat_bill/funding": _canonical_hash(bindings),
        "@wechat_bill/wechathk_inventory": _canonical_hash(_shot_inventory(root, month, storage=storage)),
        **raw_files,
        **shot_files,
    }
