"""Audit a local ledger for the selected month."""
from datetime import date
import os
from pathlib import Path
import sys

CODE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_ROOT))
from config import policy
from core.accounting_audit import (
    BALANCE_EXCLUDE, COVER_EXTRA_PREFIXES, NegativeDays, classify_negative_days,
    coverage_gaps as _coverage_gaps, covered, negative_days as _negative_days,
    negative_diagnostics as _negative_diagnostics,
)
from core.composition.financial_maintenance import audit_month
from core.composition.measurement import files

# Compatibility exports for the standalone audit module.
TOL = policy.audit_tolerance()
ALLOW_NEGATIVE = policy.allow_negative()
COVER_WINDOW_DAYS = policy.get("audit.coverage_window_days", 7)
ROOT = Path(os.environ.get("LEDGER_ROOT") or CODE_ROOT)


def negative_days(entries, through, *, pol=None, root=None):
    return _negative_days(entries, through, pol=policy.load() if pol is None else pol,
                          root=root, policy_files=files.policy_files)


def negative_diagnostics(entries, through, *, root, pol, cn=None):
    return _negative_diagnostics(entries,through,root=root,pol=pol,cn=cn,policy_files=files.policy_files)


def coverage_gaps(entries, month, *, pol=None):
    if pol is not None:
        return _coverage_gaps(entries, month, pol=pol)
    document, changes = files.policy_files.pair(ROOT)
    return _coverage_gaps(entries, month, pol=document, changes=changes)



def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    month = args[0] if args else date.today().isoformat()[:7]
    sys.exit(audit_month(ROOT, month, strict="--strict" in sys.argv))


if __name__ == "__main__":
    main()
