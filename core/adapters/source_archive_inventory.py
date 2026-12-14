"""Observe the receipt sequences used to compare legacy recognition."""

from pathlib import Path
import re

import yaml

from core.contracts.operation_paths import UPLOAD_MANIFEST
from core.contracts.period import MONTH


def last_extract_seq(root, month):
    if not isinstance(month, str) or not MONTH.fullmatch(month):
        raise ValueError("A valid monthly extraction sequence is required.")
    folder = Path(root).resolve() / "archives" / "extracts" / month
    if folder.resolve() != folder:
        raise ValueError("The extraction archive does not belong to the selected workspace.")
    if not folder.is_dir():
        return None
    sequences = [int(match.group(1)) for entry in folder.iterdir()
                 if (match := re.fullmatch(r"([0-9]+)-extracted\.bean", entry.name))]
    return max(sequences, default=None)


def upload_sequences(root, month):
    """Return the optional fact sequence for uploads in this physical month."""
    if not isinstance(month, str) or not MONTH.fullmatch(month):
        raise ValueError("A valid upload month is required.")
    folder = Path(root).resolve() / "imports" / month
    if folder.resolve() != folder:
        return False, {}
    path = folder / UPLOAD_MANIFEST
    if path.resolve() != path:
        return True, {}
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return True, {}
    files = document.get("files") if isinstance(document, dict) else None
    return True, {name: row.get("seq") for name, row in (files or {}).items()
                  if isinstance(row, dict) and isinstance(row.get("seq"), int)}
