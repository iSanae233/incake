"""Read the persisted account registry document, before identity projection."""
import yaml

from core.contracts.account_record_paths import registry_path


def read_registry(root):
    from core import read_context
    from core.contracts.storage_values import ReadChangedError

    path = registry_path(root)
    if read_context.path_kind(path) != "file":
        return None
    try:
        doc = read_context.yaml_document(path) or {}
    except ReadChangedError:
        raise
    except (OSError, yaml.YAMLError):
        return None
    return doc if isinstance(doc, dict) else None
