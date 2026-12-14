"""Bind the formal account and opening balance block writer."""
from pathlib import Path

from core.blocks import write_marked_block


def write_account_block(path, *args, **kwargs):
    if Path(path).name not in {"accounts.bean", "opening.bean"}:
        raise ValueError("booking writer requires the account or opening declaration file")
    return write_marked_block(path, *args, **kwargs)
