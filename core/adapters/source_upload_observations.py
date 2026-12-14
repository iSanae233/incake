"""Observe only the approved upload files of one ledger period."""

from pathlib import Path

from core.adapters.read_storage import FileReadStorage, file_ref
from core.contracts.period import correction_month
from core.contracts.source_evidence import error
from core.contracts.source_formats import CREDENTIAL_EXT, TRANSIENT_SOURCE_SUFFIXES
from core.contracts.storage_values import ReadChangedError

_storage = FileReadStorage()
_CSV_PREFIX_BYTES = 32768


def _directory(root, month):
    root = Path(root).resolve()
    correction_month(month)
    folder = root / "imports" / month
    ref = file_ref(folder, root=root)
    if Path(ref.physical_path) != folder:
        raise error("来源资料目录不属于当前账本的指定位置。")
    return root, folder, ref


def _upload_file(root, folder, name):
    if (not name or "/" in name or "\\" in name or name.startswith(".")
            or Path(name).suffix.lower() in CREDENTIAL_EXT
            or name.lower().endswith(TRANSIENT_SOURCE_SUFFIXES)):
        return None
    ref = file_ref(folder / name, root=root)
    physical = Path(ref.physical_path)
    if (physical.parent != folder or physical.name.startswith(".")
            or physical.suffix.lower() in CREDENTIAL_EXT
            or physical.name.lower().endswith(TRANSIENT_SOURCE_SUFFIXES)):
        return None
    return ref


def upload_digests(root, month, *, observe=False):
    root, folder, folder_ref = _directory(root, month)
    if observe:
        if _storage.probe(folder_ref).revision.kind != "directory":
            return {}
        names = (member.name for member in _storage.list_dir(folder_ref).members)
    else:
        if not folder.is_dir():
            return {}
        names = (path.name for path in folder.iterdir())
    result = {}
    for name in sorted(names):
        try:
            ref = _upload_file(root, folder, name)
            if ref is not None and _storage.probe(ref).revision.kind == "file":
                result[name] = _storage.read_blob(ref).revision.content_revision.removeprefix("sha256:")
        except ReadChangedError:
            raise
        except OSError:
            continue
    return result


def csv_header(root, month, name):
    root, folder, _ = _directory(root, month)
    ref = _upload_file(root, folder, name)
    if ref is None or Path(name).suffix.lower() != ".csv":
        return None
    path = Path(ref.physical_path)
    if path.suffix.lower() != ".csv" or _storage.probe(ref).revision.kind != "file":
        return None
    with path.open("rb") as stream:
        return stream.read(_CSV_PREFIX_BYTES)
