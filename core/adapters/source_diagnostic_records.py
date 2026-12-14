"""Read the latest native identity diagnostic from its fixed workspace path."""

from pathlib import Path

from core.adapters.json_files import read_json
from core.contracts.period import MONTH


def read_native_conflicts(root, month):
    root = Path(root).resolve()
    if not isinstance(month, str) or not MONTH.fullmatch(month):
        raise ValueError("A valid diagnostic month is required.")
    path = root / "runs" / f"native-conflicts-{month}.json"
    if path.resolve() != path:
        return False, None
    return True, read_json(path, {})
