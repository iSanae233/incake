"""Read account deletion facts independently of journal recovery."""
import yaml

from core.contracts.account_record_paths import deleted_path


def load_deleted(root):
    """Read the existing deletion evidence. Preserve missing/corrupt semantics."""
    from core import read_context
    from core.contracts.storage_values import ReadChangedError

    path = deleted_path(root)
    if read_context.path_kind(path) != "file":
        return []
    try:
        doc = read_context.yaml_document(path) or {}
    except ReadChangedError:
        raise
    except (OSError, yaml.YAMLError):
        return []
    rows = doc.get("deleted") if isinstance(doc, dict) else None
    return [row for row in (rows or []) if isinstance(row, dict) and row.get("account")]


def deleted_accounts(root):
    return {row["account"] for row in load_deleted(root)}
