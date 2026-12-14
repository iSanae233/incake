"""Unknown activation dates have a technical Open, never a fictitious birthday."""
from calendar import monthrange
from datetime import date


TECHNICAL_OPEN='0001-01-01'


def is_technical(value,metadata=None):
    return str(value)==TECHNICAL_OPEN


def display(value,metadata=None):
    return None if is_technical(value,metadata) else value



def declaration_in_month(declaration, month):
    """Read availability from the existing declaration, allowing missing rows for repair."""
    if declaration is None:
        return True
    first = date.fromisoformat(month + "-01")
    last = date(first.year, first.month, monthrange(first.year, first.month)[1])
    closed = declaration.get("closed_date")
    return date.fromisoformat(declaration["date"]) <= last and (
        not closed or date.fromisoformat(closed) > first)
