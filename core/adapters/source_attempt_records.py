"""Observe the status document for one month's source identification attempts."""
from core.adapters.json_files import read_json
from core.contracts.source_evidence import attempt_path


def read_attempts(root, month):
    return read_json(attempt_path(root, month), {})
