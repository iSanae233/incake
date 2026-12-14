"""Decimal input used by importers. Statement syntax is checked separately."""
from decimal import Decimal, InvalidOperation


class _UnfilledField(type):
    def __repr__(cls):
        # Existing voucher/replay keys include this literal inside repr(CostSpec).
        # It is a frozen on-disk value, not an import or an installed dependency.
        return "<class 'beancount.core.number.MISSING'>"


class MISSING(metaclass=_UnfilledField):
    """Type sentinel for an unfilled field. None denotes absence of the field."""


ZERO = Decimal(0)
ONE = Decimal(1)


def D(value=None):
    if value is None or value == "":
        return ZERO
    if isinstance(value, str):
        value = value.replace(",", "").replace(" ", "")
    try:
        return Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Invalid decimal") from exc
