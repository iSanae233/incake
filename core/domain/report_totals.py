"""Named as-of projections shared by report readers and their cache."""
from dataclasses import dataclass
from datetime import date

from collections import defaultdict
from decimal import Decimal
from core.journal.core import convert
from core.journal.core.data import Transaction
from core.journal.core.inventory import Inventory
from core.domain.market_prices import exchange_rates as rates


@dataclass(frozen=True)
class RatesAt:
    entries: list
    cutoff: date
    currencies: tuple[str, ...]
    base: str = "CNY"

    def __call__(self):
        return rates(self.entries, self.cutoff, self.currencies, base=self.base)


@dataclass(frozen=True)
class BalancesAt:
    entries: list
    cutoff: date
    currencies: tuple[str, ...]

    def __call__(self):
        return {account: dict(amounts) for account, amounts in
                account_balances(self.entries, self.cutoff, self.currencies).items()}


def account_balances(entries, cutoff, currencies):
    """{账户: {币种: 余额}}，按成本归集，截至 cutoff（不含当日）。

    坑 18：`currencies` 之外的币种在此**静默丢弃**——这是列报口径，
    不是性能优化，所以币种表必须由调用方显式传进来。
    """
    invs = defaultdict(Inventory)
    for e in entries:
        if isinstance(e, Transaction) and e.date < cutoff:
            for p in e.postings:
                invs[p.account].add_position(p)
    return _balances_from_inventories(invs, currencies)


def account_balance_series(entries, cutoffs):
    """Balance snapshots for ascending dates, carrying the same booked inventories."""
    cutoffs = tuple(cutoffs)
    snapshots = account_inventory_series(entries, (cutoff for cutoff, _ in cutoffs))
    return (_balances_from_inventories(invs, currencies)
            for invs, (_, currencies) in zip(snapshots, cutoffs, strict=True))


def add_inventory_postings(inventories, postings):
    for posting in postings:
        inventories[posting.account].add_position(posting)


def account_inventory_series(entries, cutoffs, *, accounts=None):
    """Advance the effective inventory once; consumers may post booked steps into it."""
    transactions = sorted((entry for entry in entries if isinstance(entry, Transaction)), key=lambda entry: entry.date)
    invs = defaultdict(Inventory)
    next_index = 0
    for cutoff in cutoffs:
        while next_index < len(transactions) and transactions[next_index].date < cutoff:
            add_inventory_postings(invs, (posting for posting in transactions[next_index].postings
                                          if accounts is None or posting.account in accounts))
            next_index += 1
        yield invs


def _balances_from_inventories(invs, currencies):
    ccys = set(currencies)
    out = defaultdict(lambda: defaultdict(Decimal))
    for acct, inv in invs.items():
        for pos in inv.reduce(convert.get_cost):
            if pos.units.number == 0:
                continue
            ccy = pos.units.currency
            if ccy in ccys:
                out[acct][ccy] += pos.units.number
    return out
