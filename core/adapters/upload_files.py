"""Observe visible uploads and their existing public file metadata."""
import hashlib
import os
from pathlib import Path

import yaml

from core.contracts.operation_paths import UPLOAD_MANIFEST
from core.contracts.source_formats import CREDENTIAL_EXT


def upload_receipts(directory):
    """Only the current receipts can prove ownership, never replacement history."""
    path = directory / UPLOAD_MANIFEST
    if path.is_symlink():
        return None
    try:
        doc = yaml.safe_load(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError, yaml.YAMLError):
        return None
    if isinstance(doc, dict) and doc.get('version') == 1 and isinstance(doc.get('files'), dict):
        return doc['files']
    return None


def visible_files(directory):
    directory = Path(directory)
    if not directory.is_dir():
        return []
    return sorted(
        (path for path in directory.iterdir()
         if not path.is_symlink() and path.is_file() and path.suffix.lower() not in CREDENTIAL_EXT),
        key=lambda path: path.name,
    )


def file_snapshot(path):
    ""




    path = Path(path)
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        stats = os.fstat(stream.fileno())
        for chunk in iter(lambda: stream.read(128 * 1024), b''):
            digest.update(chunk)
    identity = (stats.st_dev, stats.st_ino, stats.st_mtime_ns, stats.st_ctime_ns)
    version = hashlib.sha256(os.fsencode(path.resolve()) + b'\0' + repr(identity).encode()
                             + digest.digest()).hexdigest()
    return {"size": stats.st_size, "mtime": int(stats.st_mtime), "version": version}, digest.hexdigest()


def file_facts(path):
    return file_snapshot(path)[0]
