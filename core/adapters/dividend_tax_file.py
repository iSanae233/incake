"""Observed broker tax claims for the selected ledger."""
from pathlib import Path

import yaml


from core.contracts.dividend_tax import DIVIDEND_TAX_FILE as PATH


def read_claims(root):
    path=Path(root)/PATH
    return (yaml.safe_load(path.read_text(encoding='utf-8')) or {}) if path.exists() else {}
