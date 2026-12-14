"""Read the persisted Wise funding confirmation document."""

from pathlib import Path

import yaml

from core.contracts.source_formats import WISE_FUNDING_RECORDS_PATH as RELATIVE_PATH


def read_record_document(root):
    path = Path(root).resolve() / RELATIVE_PATH
    if path.resolve() != path:
        return True, None
    if not path.is_file():
        return False, None
    try:
        return True, yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return True, None
