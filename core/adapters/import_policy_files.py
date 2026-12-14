"""Read staged source policy when a legacy parser call has no bound inputs."""
import os
from pathlib import Path

from core.adapters.policy_documents import read_changes, read_policy
from core.domain.accounting_policy import ordered_changes


_config = Path(__file__).resolve().parents[2] / "config"
_ledger_root = os.environ.get("LEDGER_ROOT")
_default_directory = Path(_ledger_root) / "config" if _ledger_root else _config
_default_policy = _default_directory / "policy.yaml"
if not _ledger_root and not _default_policy.exists():
    _default_policy = _config / "policy-template.yaml"


def document(root=None):
    if root is None:
        return read_policy(_default_policy)
    for filename in ("policy.yaml", "policy-template.yaml"):
        try:
            return read_policy(Path(root) / "config" / filename)
        except FileNotFoundError:
            continue
    return {}


def amendments(root=None):
    directory = Path(root) / "config" if root is not None else _default_directory
    return read_changes(directory / "policy-changes.yaml", ordered_changes)
