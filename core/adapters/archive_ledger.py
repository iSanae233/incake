"""Read a frozen ledger or select the inputs needed to reproduce one."""
from core.adapters import ledger_files
from core.contracts.archive_paths import ArchiveError
from core.adapters.beancount_read import ArchiveInputError


def input_files(root, month):
    """Files needed to replay this ledger and its month-specific review."""
    return _archive_inputs(root, (month,), candidate_layout=False)


def inputs_for_months(root, months):
    ""
    return _archive_inputs(root, months, candidate_layout=True)


def _archive_inputs(root, months, *, candidate_layout):
    try:
        return ledger_files.archive_inputs(root, months, candidate_layout=candidate_layout)
    except ArchiveInputError as exc:
        raise ArchiveError(str(exc)) from exc


# ── 物化报表 ────────────────────────────────────────────────────

def load_entries(root):
    ""





    from core.adapters.beancount_read import read_ledger
    from core.ledger_validation import LedgerValidationError
    try:
        entries, _ = read_ledger(root, tolerate_balance=True)
    except LedgerValidationError as exc:
        raise ArchiveError(f"账本加载失败，无法物化归档报表：{exc.errors[:3]}") from exc
    return entries
