"""Find issued periods affected by a change to an earlier month."""
from core.contracts.period import MONTH


def impacted_closed(root, months, *, has_issued, list_months):
    """Find published periods that require controlled corrections from this boundary."""
    months = [month for month in months if isinstance(month, str) and MONTH.fullmatch(month)]
    if not months:
        return []
    first = min(months)
    return [month for month in list_months(root) if month >= first and has_issued(root, month)]
