"""Month-end extinguishment of opposite fiat balances of one registered party."""
from decimal import Decimal
from itertools import accumulate, chain, groupby
from operator import itemgetter

from core.journal.core import data
from core.journal.core.amount import Amount

from core.domain.accounting_policy import base_of
from core.domain.account_vocabulary import counterparty_identities, is_fvadj, legal_tender


AUTO_TAG = "counterparty-settlement"
EDITION = "counterparty-settlement-v1"
ZERO = Decimal(0)


def is_settlement(entry):
    return isinstance(entry, data.Transaction) and AUTO_TAG in (entry.tags or ())


def edition_months(entries):
    return {str(entry.date)[:7] for entry in entries if isinstance(entry, data.Custom) and entry.type == EDITION}


def _declared_parties(declarations, sources, day):
    dated = {account: entry.meta for account, entry in declarations.items() if entry.date <= day}
    parents = {account.rsplit(":", depth)[0] for account in dated for depth in range(1, account.count(":"))}
    return counterparty_identities({
        account: {**meta, "account": account, "structural": account in parents or meta.get("structural"),
                  "technical": is_fvadj(account) or meta.get("technical") or meta.get("measured_position"),
                  "source_owned": account in sources or meta.get("source_owned")}
        for account, meta in dated.items()
    })


def _groups(rows, key):
    return groupby(sorted(rows, key=key), key)


def _limited(rows, total):
    """Allocate a bound across ordered positive balances."""
    used = chain((ZERO,), accumulate(row[-1] for row in rows))
    return ((row, min(row[-1], total - prior)) for row, prior in zip(rows, used) if prior < total)


def _currency_balance(physical, sign):
    net = sign * sum((units for _, units, _ in physical), ZERO)

    available = tuple((account, sign * units) for account, units, usable in physical if usable and units * sign > 0)
    return available, min(net, sum((units for _, units in available), ZERO))


def _side(currencies, sign):
    return tuple((currency, available, units)
                 for currency, physical in currencies
                 for available, units in (_currency_balance(physical, sign),) if units > 0)


def _quote(currency, rates, day):
    rate = rates.get(currency, ZERO)
    if not rate.is_finite() or rate <= 0:
        raise ValueError(f"缺少 {day} 月末 {currency}/{base_of(rates)} 汇率，往来尚未冲销。")
    return rate


def _postings(side, limit, total, sign, base):


    positions = ((row, row[-1]) for row in side) if limit == total else _limited(side, limit)
    return [data.Posting(account, Amount(-sign * portion, currency), None,
                         None if currency == base else Amount(rate, base), None, None)
            for (currency, accounts, units, rate, value), matched in positions
            for quantity in (units if matched == value else min(units, matched / rate),)
            for (account, _), portion in _limited(accounts, quantity)]


def _transaction(owner, rows, day, rates):
    currencies = tuple((currency, tuple(row[1:] for row in physical))
                       for currency, physical in _groups(rows, itemgetter(0)))
    # Legal accounts and currency order determine the residual even when the
    # original postings arrive in a different order.
    legs = tuple(_side(currencies, sign) for sign in (1, -1))
    if not all(legs):
        return None
    sides = tuple(tuple((currency, accounts, units, rate, units * rate)
                        for currency, accounts, units in side
                        for rate in (_quote(currency, rates, day),)) for side in legs)
    debit_total, credit_total = (sum((row[-1] for row in side), ZERO) for side in sides)
    shared = min(debit_total, credit_total)
    debit, credit = sides
    base = base_of(rates)
    meta = data.new_metadata("ledger/fxreval.bean", 0, {"settlement_counterparty": owner})
    return data.Transaction(meta, day, "*", None, "往来月末原币冲销", frozenset((AUTO_TAG,)),
                            data.EMPTY_SET,
                            _postings(debit, shared, debit_total, 1, base) + _postings(credit, shared, credit_total, -1, base))


class SettlementAccounts:
    """Account identity and eligibility over the same effective ledger."""

    def __init__(self, entries, sources):
        self.declarations = {entry.account: entry for entry in entries if isinstance(entry, data.Open)}
        self.closed = {entry.account: entry.date for entry in entries if isinstance(entry, data.Close)}
        self.sources = sources
        self.accounts = {account for account, entry in self.declarations.items()
                         if entry.meta.get("cn_l1") and account.startswith(("Assets:", "Liabilities:"))}

    def _can_post(self, account, currency, day):
        allowed = self.declarations[account].currencies
        return (account not in self.closed or day < self.closed[account]) and (not allowed or currency in allowed)

    def settle(self, inventories, day, rates):
        identities = _declared_parties(self.declarations, self.sources, day)
        excluded = {identities[account]["account"] for account, inventory in inventories.items()
                    if account in identities and any(position.cost is not None for position in inventory)}
        currencies = legal_tender(day)
        amounts = sorted((identities[account]["account"], position.units.currency, account, position.units.number,
                          self._can_post(account, position.units.currency, day))
                         for account, inventory in inventories.items()
                         if account in identities and identities[account]["account"] not in excluded
                         for position in inventory if position.units.currency in currencies)
        return tuple(entry for owner, group in groupby(amounts, key=itemgetter(0))
                     if (entry := _transaction(owner, tuple(row[1:] for row in group), day, rates)) is not None)
