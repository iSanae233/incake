"""Read ordered classification rules for standalone legacy parser calls."""
import os
from pathlib import Path

import yaml

from core.domain.merchant_rules import active_rules, decode_rows


_default_path = Path(os.environ.get("LEDGER_ROOT") or Path(__file__).resolve().parents[2]) / "config" / "rules.yaml"


def rules_for(root, month):
    path = Path(root) / "config" / "rules.yaml" if root else _default_path
    if not path.exists():
        return []
    return active_rules(decode_rows(yaml.safe_load(path.read_text(encoding="utf-8")) or {}), month)
