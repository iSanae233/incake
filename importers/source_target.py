"""Legacy AlipayHK target inference used by the directly invoked importer."""
import os
import re


def target_month(paths, *, month=...):
    explicit = os.environ.get("LEDGER_MONTH") if month is ... else month
    if explicit:
        return explicit
    months = {m.group() for p in paths for m in
              re.finditer(r"\b20\d{2}-(?:0[1-9]|1[0-2])\b", str(p))}
    return next(iter(months)) if len(months) == 1 else None
