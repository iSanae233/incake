"""A priced lot and its unbooked specification."""
import datetime
from decimal import Decimal
from typing import NamedTuple
from .amount import Amount


class Cost(NamedTuple):
    number: Decimal
    currency: str
    date: datetime.date | None
    label: str | None


class CostSpec(NamedTuple):
    number_per: Decimal | type | None
    number_total: Decimal | None
    currency: str | type | None
    date: datetime.date | None
    label: str | None
    merge: bool | None


class Position(NamedTuple):
    units: Amount
    cost: Cost | None
