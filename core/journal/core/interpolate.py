"""Residuals and tolerances for price-converted, booked entries."""
from decimal import Decimal
from .convert import get_weight
from .inventory import Inventory
from .number import ZERO


def compute_residual(postings):
    values = Inventory()
    for p in postings:
        if not (p.meta or {}).get("__residual__"):
            values.add_amount(get_weight(p))
    return values


def infer_tolerances(postings, options, use_cost=None):
    factor = options.get("tolerance_multiplier", options.get("inferred_tolerance_multiplier", Decimal("0.5")))
    result = dict(options.get("inferred_tolerance_default", {}))
    if use_cost is None:
        use_cost = options.get("infer_tolerance_from_cost", False)
    converted = {}
    for p in postings:
        n = getattr(p.units, "number", None)
        if not isinstance(n, Decimal) or not n.is_finite() or (p.meta or {}).get("__automatic__"):
            continue
        exponent = n.as_tuple().exponent
        if exponent >= 0:
            continue
        c = p.units.currency
        limit = factor.scaleb(exponent)
        result[c] = max(result.get(c, ZERO), limit)
        if use_cost:
            for basis in (p.cost, p.price):
                if basis is None:
                    continue
                rate = getattr(basis, "number", getattr(basis, "number_per", None))
                if isinstance(rate, Decimal) and isinstance(basis.currency, str):
                    target = basis.currency
                    converted[target] = converted.get(target, ZERO) + min(abs(rate * limit), Decimal("0.5"))
    for c, limit in converted.items():
        result[c] = max(result.get(c, ZERO), limit)
    return result
