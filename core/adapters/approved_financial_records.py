"""Read the persisted source approval document."""

from pathlib import Path

from core.contracts.source_evidence import APPROVED_FINANCIAL_FACTS_PATH as PATH


def read_document(root):
    from core import read_context

    path = Path(root) / PATH
    return read_context.yaml_document(path) if read_context.path_kind(path) == "file" else {}
