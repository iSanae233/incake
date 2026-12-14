"""One balance per commodity and exact lot. No mixing across prices, dates or labels."""
from .amount import Amount
from .position import Position
from .number import ZERO


class Inventory:
    def __init__(self, positions=()):
        self._lots = {}
        for p in positions:
            self.add_position(p)

    def __iter__(self):
        return iter(self._lots.values())

    def __len__(self):
        return len(self._lots)

    def __repr__(self):
        return repr(list(self))

    def is_empty(self):
        return not self._lots

    def add_position(self, posting):
        self.add_amount(posting.units, posting.cost)

    def add_amount(self, units, cost=None):
        key = units.currency, cost
        total = units.number
        if key in self._lots:
            total += self._lots[key].units.number
        if total:
            self._lots[key] = Position(Amount(total, units.currency), cost)
        else:
            self._lots.pop(key, None)

    def get_positions(self):
        return list(self)

    def get_currency_units(self, currency):
        return Amount(sum((pos.units.number for pos in self if pos.units.currency == currency), ZERO), currency)

    def reduce(self, project, *args):
        result = Inventory()
        for pos in self:
            result.add_amount(project(pos, *args))
        return result

    def is_small(self, tolerances):
        for pos in self:
            n, c = pos.units
            limit = (tolerances.get(c, tolerances.get("*", ZERO))
                     if isinstance(tolerances, dict) else tolerances)
            if abs(n) > limit:
                return False
        return True
