"""Read-only end-of-day net-worth marks on the same booked assets and liabilities."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from core.journal.core.data import Open, Transaction
from core import reporting_integrity
from core.domain import accounting_policy, market_prices
from core.domain.cashflow import cash_accounts
from core.domain.account_vocabulary import MARKET_ASSET_GROUPS, is_fvadj
from core.domain.report_totals import account_balance_series


ZERO = Decimal(0)


@dataclass(frozen=True)
class Observation:
    day: date
    available: date
    value: Decimal
    provider: str


def dates(start, end, first):
    if first is None or end < first:
        return []
    start = max(start, first)
    count = (end - start).days + 1
    if count <= 62:
        return [start + timedelta(days=i) for i in range(count)]
    from core.contracts.period import month_last_day

    samples = [start]
    month = start.replace(day=1)
    while month < end:
        last = month_last_day(month.strftime('%Y-%m'))
        if start < last < end:
            samples.append(last)
        month = last + timedelta(days=1)
    samples.append(end)
    if len(samples) > 120:
        samples = [samples[round(i * (len(samples) - 1) / 119)] for i in range(120)]
    return samples


def _position_groups(entries, selected, options):
    held = defaultdict(lambda: defaultdict(Decimal))
    costs = defaultdict(lambda: defaultdict(Decimal))
    nonautomatic = set()
    owners = {account for account, _ in options.values()}
    txns = iter(sorted((entry for entry in entries if isinstance(entry, Transaction)), key=lambda entry: entry.date))
    current = next(txns, None)
    for day in selected:
        while current is not None and current.date <= day:
            for posting in current.postings:
                if posting.account in owners and 'fv-auto' not in (current.tags or ()) and posting.units.number:
                    nonautomatic.add(posting.account)
                if posting.account in options and posting.cost is not None:
                    key = (posting.units.currency, posting.cost.currency)
                    held[posting.account][key[0]] += posting.units.number
                    costs[posting.account][key] += posting.units.number * posting.cost.number
            current = next(txns, None)
        yield held, costs, nonautomatic


def valuation_currencies(entries, configured, cutoff):
    """Only analytical scope expands to actually booked legal-tender assets or liabilities."""
    known = reporting_integrity.reporting_currencies(entries, configured, cutoff)
    extra = {currency for day, account, currency, kind in reporting_integrity.dated_monetary_legs(
        entries, cash_accounts(entries), cutoff)
        if kind in ('units', 'cost') and account.startswith(('Assets:', 'Liabilities:'))
        and currency not in known and currency in reporting_integrity.legal_tender(day)}
    known.extend(sorted(extra))
    return known


def needed_pairs(entries, policy, first, last, currencies):
    """Use only publicly quoted units of configured holdings in the selected time window."""
    scopes = accounting_policy.unit_cost(policy, entries, through=last)
    held = set()
    for quantities, _, _ in _position_groups(entries, [first, last], scopes):
        for account, items in quantities.items():
            quote, _ = scopes[account]
            if not _cost_only(account, policy):
                held.update((symbol, quote) for symbol, count in items.items() if count)
    # Include intraperiod positions that open and close between the sampled endpoints.
    for entry in entries:
        if not isinstance(entry, Transaction) or not first < entry.date <= last:
            continue
        for posting in entry.postings:
            if posting.account in scopes and posting.cost is not None and not _cost_only(posting.account, policy):
                held.add((posting.units.currency, scopes[posting.account][0]))
    cutoff = last + timedelta(days=1)
    actual = reporting_integrity.required(entries, cash_accounts(entries), cutoff) & set(
        valuation_currencies(entries, currencies, cutoff))
    base = accounting_policy.functional_currency(policy)
    return held | {(ccy, base) for ccy in (actual | {quote for _, quote in held}) if ccy != base}


def _cost_only(account, policy):
    return account.startswith('Assets:Intangible:') and accounting_policy.crypto_measurement(policy) == 'cost'


def _latest_local(quotes, pair, day):
    # Equal-day contradictory quotes are not a valuation basis.
    matches = [(stamp, value) for stamp, value in quotes.get(pair, ()) if stamp <= day]
    if not matches:
        return None
    stamp = matches[-1][0]
    amounts = {value for on, value in matches if on == stamp}
    if len(amounts) == 1:
        value = next(iter(amounts))
        if value.is_finite() and value > 0:
            return Observation(stamp, stamp, value, '账本行情')
    return None


def _observed(quotes, market, pair, day, *, days):
    floor = day - timedelta(days=days)
    local = _latest_local(quotes, pair, day)
    if local and local.day == day:
        return local
    items = [row for row in market.get(pair, ()) if floor <= row.day <= row.available <= day]
    for row in sorted(items, key=lambda row: (row.day, row.available), reverse=True):
        prior = _latest_local(quotes, pair, row.day)
        if prior and prior.day == row.day:
            continue
        # A daily chart cannot silently adopt a price held back by the portfolio
        # guard. Date-range observations stay estimates and are never posted.
        if prior and (abs(row.value - prior.value) / prior.value > Decimal('0.40')):
            continue
        if not local or row.day > local.day:
            return row
    return local if local and local.day >= floor else None


def estimate(entries, policy, selected, configured, market, formal):
    """Each day's closing positions with views that replace, never add to, booked FV."""
    base = accounting_policy.functional_currency(policy)
    quotes = market_prices.price_map(entries)
    scopes = accounting_policy.unit_cost(policy, entries, through=selected[-1]) if selected else {}
    siblings = Counter(adjustment for _, adjustment in scopes.values())
    snapshots = accounting_policy.snapshot(policy)
    market_accounts = {entry.account for entry in entries if isinstance(entry, Open)
                       and (entry.meta or {}).get('cn_l1') in MARKET_ASSET_GROUPS
                       and not is_fvadj(entry.account)}
    cutoffs = [(day + timedelta(days=1), valuation_currencies(
        entries, configured, day + timedelta(days=1))) for day in selected]
    balances = account_balance_series(entries, cutoffs)
    groups = _position_groups(entries, selected, scopes)
    result = []
    for day, (cutoff, currencies), book, (held, costs, nonautomatic) in zip(selected, cutoffs, balances, groups, strict=True):
        if day in formal:
            result.append((day, formal[day], 'issued', (), None))
            continue
        active = accounting_policy.unit_cost(policy, entries, through=day)
        required = {currency for account, amounts in book.items() if account.startswith(('Assets:', 'Liabilities:'))
                    for currency, value in amounts.items() if value}
        rates = market_prices.exchange_rates(entries, cutoff, currencies, base)
        described, carried, fresh_rates = [], set(), set()
        for currency in set(currencies) - {base}:
            found = _observed(quotes, market, (currency, base), day, days=5)
            if found:
                rates[currency] = found.value
                fresh_rates.add(currency)
                if currency in required:
                    described.append(found.day)
            elif currency in required:
                carried.add('汇率')
        issues = reporting_integrity.inspect(entries, currencies, cutoff, rates)
        if any(account.startswith(('Assets:', 'Liabilities:')) for issue in issues for account in issue['accounts']):
            result.append((day, None, 'unavailable', (), None))
            continue
        total = sum((value * rates[currency] for account, amounts in book.items()
                    if account.startswith(('Assets:', 'Liabilities:')) for currency, value in amounts.items()), ZERO)
        used = bool(required & fresh_rates)
        for account, (quote, adjustment) in active.items():
            if _cost_only(account, policy):
                continue
            quantities = {symbol: amount for symbol, amount in held.get(account, {}).items() if amount}
            marked_cost = costs.get(account, {})
            adjustment_values = book.get(adjustment, {})
            if not quantities and not any(marked_cost.values()) and not any(adjustment_values.values()):
                continue
            if (siblings[adjustment] != 1 or adjustment in nonautomatic or
                    any(currency != base for currency in adjustment_values) or
                    quantities and quote != base and quote not in fresh_rates):
                carried.add(account)
                continue
            max_age = 1 if account.startswith('Assets:Intangible:') else 4
            market_values = {symbol: _observed(quotes, market, (symbol, quote), day, days=max_age) for symbol in quantities}
            if (not all(market_values.values()) or any(amount and not rates.get(currency) for (_, currency), amount in marked_cost.items())
                    or not quantities and any(marked_cost.values())):
                carried.add(account)
                continue
            original = sum((amount * rates.get(currency, ZERO) for (_, currency), amount in marked_cost.items()), ZERO)
            marked = sum((amount * market_values[symbol].value for symbol, amount in quantities.items()), ZERO)
            total += marked * rates.get(quote, ZERO) - original - adjustment_values.get(base, ZERO)
            described.extend(value.day for value in market_values.values())
            used = True
        at_book = set(snapshots) | (market_accounts - active.keys()) | {
            account for account in active if _cost_only(account, policy)
        }
        carried.update(account for account in at_book if any(book.get(account, {}).values()))
        state = 'mixed' if used and carried else 'market' if used else 'book'
        result.append((day, total, state, tuple(sorted(carried)), min(described, default=None)))
    return result
