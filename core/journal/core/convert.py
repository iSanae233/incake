"""Project booked postings into cost basis or balancing value."""
from decimal import Decimal
from .amount import Amount
from .position import Cost
from .number import MISSING


def get_cost(position):
    units, cost = position.units, position.cost
    if isinstance(cost, Cost) and isinstance(cost.number, Decimal):
        return Amount(units.number * cost.number, cost.currency)
    return units


def get_weight(posting):
    if isinstance(posting.cost, Cost) and isinstance(posting.cost.number, Decimal):
        return get_cost(posting)
    price = getattr(posting, "price", None)
    units = posting.units
    if price is None:
        return units
    if price.number is MISSING or units.number is MISSING:
        return Amount(MISSING, price.currency)
    return Amount(units.number * price.number, price.currency)
