"""Money and quantities preserve their original scale."""
from decimal import Decimal
import re
from typing import NamedTuple
from .number import D, MISSING


class Amount(NamedTuple):
    number: Decimal | type
    currency: str | type

    def __str__(self):
        n, c = self
        return " ".join(part for part in (
            "" if n is MISSING or n is None else format(n, "f"),
            "" if c is MISSING or c is None else c) if part)

    __repr__ = __str__

    def __bool__(self):
        return bool(self.number)

    def __neg__(self):
        return Amount(-self.number, self.currency)


def from_string(text):
    parsed = re.fullmatch(
        r"\s*([+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?)\s+([A-Z][A-Z0-9._'\-]*)\s*",
        text)
    if not parsed:
        raise ValueError("Expected a decimal and a currency")
    return Amount(D(parsed[1]), parsed[2])
