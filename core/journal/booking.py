"""Book journal postings and check the effective ledger, one load at a time."""
from collections import defaultdict
from decimal import Decimal
from typing import NamedTuple

from .core import data, interpolate
from .core.amount import Amount
from .core.number import MISSING
from .core.position import Cost


class ValidationError(NamedTuple):
    source: dict
    message: str
    entry: object


class BookingError(ValidationError):
    pass


class ReductionError(BookingError):
    pass


class _InvalidReduction(ValueError):
    pass


class BalanceError(ValidationError):
    pass


class PadError(ValidationError):
    pass


ZERO = Decimal(0)


def _number(value):
    return isinstance(value, Decimal) and value.is_finite()


def _currency(value):
    return isinstance(value, str) and bool(value)


def _weight_currency(p):
    if p.cost is not None:
        return p.cost.currency
    if p.price is not None:
        return p.price.currency
    return getattr(p.units, 'currency', None)


def _unit_cost(spec, quantity):
    if isinstance(spec, Cost):
        return spec.number
    if spec.merge:
        raise ValueError("Merging cost lots requires explicit instructions")
    if spec.number_per is MISSING or spec.number_total is MISSING:
        return MISSING
    if _number(spec.number_total):
        if not _number(quantity) or not quantity:
            raise ValueError("A total cost requires non-zero units")
        return (spec.number_per * abs(quantity) + spec.number_total) / abs(quantity)
    return spec.number_per


def _reduce(p, bucket, method):
    """Allocate only against opposing lots in this account and commodity."""
    spec = p.cost
    quantity = p.units.number
    per = _unit_cost(spec, quantity)
    available = [c for c, q in bucket.items() if quantity and q.is_signed() != quantity.is_signed()]
    if not available or method == "NONE":
        return None
    matching = [c for c in available if c is not None and
                (not _number(per) or per == c.number) and
                (not _currency(spec.currency) or spec.currency == c.currency) and
                (not spec.date or spec.date == c.date) and
                (spec.label is None or spec.label == c.label)]
    if not matching:
        raise _InvalidReduction(f"No position matches {p.units} in {p.account}")
    if len({c.currency for c in matching}) != 1:
        raise ValueError(f"Ambiguous cost currency in {p.account}")
    required = abs(quantity)
    if method in ("STRICT", "STRICT_WITH_SIZE"):
        if len(matching) > 1 and sum(abs(bucket[c]) for c in matching) != required:
            exact = [c for c in matching if abs(bucket[c]) == required]
            if method != "STRICT_WITH_SIZE" or not exact:
                raise _InvalidReduction(f"Ambiguous lot reduction in {p.account}")
            matching = [min(exact, key=lambda c: c.date)]
    elif method in ("FIFO", "LIFO"):
        matching.sort(key=lambda c: c.date, reverse=method == "LIFO")
    elif method == "HIFO":
        matching.sort(key=lambda c: c.number, reverse=True)
    else:
        raise ValueError(f"Unsupported lot selection method: {method}")
    result = []
    for c in matching:
        size = min(abs(bucket[c]), required)
        units = Amount(size.copy_sign(quantity), p.units.currency)
        result.append(p._replace(units=units, cost=c))
        required -= size
        if not required:
            return result
    raise _InvalidReduction(f"Not enough lots to reduce {p.units} in {p.account}")


def _record(bucket, p):
    cost = p.cost
    remaining = bucket.get(cost, ZERO) + p.units.number
    if remaining:
        bucket[cost] = remaining
    else:
        bucket.pop(cost, None)


def _complete(p, ccy, day):
    """Substitute known currencies and turn a complete specification into a lot."""
    if p.cost is not None:
        spec = p.cost
        if p.price is not None and p.price.currency != ccy:
            raise ValueError("Cost and price currencies must match")
        cost = Cost(_unit_cost(spec, getattr(p.units, 'number', None)), ccy,
                    spec.date or day, spec.label)
        return p._replace(cost=cost)
    if p.price is not None:
        return p._replace(price=Amount(p.price.number, ccy))
    number = getattr(p.units, "number", MISSING)
    return p._replace(units=Amount(number, ccy))


def _weight(p):
    if not _number(p.units.number):
        return None
    basis = p.cost if p.cost is not None else p.price
    if basis is None:
        return p.units.number
    return p.units.number * basis.number if _number(basis.number) else None


def _fill(posting, required, tolerance, declared_cost):
    """One unknown (units, per-unit cost or exchange rate) in a weight currency."""
    p = posting._replace(meta={**(posting.meta or {}), "__automatic__": True})
    if not _number(p.units.number):
        if not required:
            return None
        basis = p.cost if p.cost is not None else p.price
        if basis is not None:
            if not _number(basis.number) or not basis.number:
                raise ValueError("Cannot infer units from an unspecified or zero price")
            required /= basis.number
        elif tolerance:
            # A nonzero residual may round to zero. That posting and any
            # metadata still participate in account and currency validation.
            required = required.quantize((tolerance * 2).normalize())
        return p._replace(units=Amount(required, p.units.currency))
    if not p.units.number:
        raise ValueError("Cannot infer cost or price from zero units")
    rate = required / p.units.number
    if p.cost is not None:
        # A missing unit component never cancels a separately declared
        # lump sum. Solve for the unit component first, then apply the
        # lump sum per absolute unit and check the final signed weight.
        total = getattr(declared_cost, "number_total", None)
        if _number(total):
            unit = (required - total) / p.units.number
            rate = (unit * abs(p.units.number) + total) / abs(p.units.number)
            if p.units.number < 0 and total:
                raise ValueError("Cannot infer a short position's unit cost from a fixed total")
        return p._replace(cost=p.cost._replace(number=rate))
    return p._replace(price=Amount(rate, p.price.currency))


def _group(postings, currency, entry, tolerances, precise):
    completed = [_complete(p, currency, entry.date) for p in postings]
    weights = [_weight(p) for p in completed]
    if weights.count(None) > 1:
        raise ValueError(f"Too many missing numbers for currency group '{currency}'")
    if None in weights:
        idx = weights.index(None)
        required = -sum((w for w in weights if w is not None), ZERO)
        tolerance = tolerances.get(currency, tolerances.get("*", ZERO))
        filled = _fill(completed[idx], required, None if precise else tolerance, postings[idx].cost)
        if filled is None:
            del completed[idx]
        else:
            completed[idx] = filled
    for p in completed:
        if not _currency(p.units.currency) or not _number(p.units.number):
            raise ValueError("Incomplete units")
        if p.cost is not None and not p.units.number:
            raise ValueError(f"Amount is zero: {p.units}")
        for conversion in (p.cost, p.price):
            if conversion is not None and (not _number(conversion.number) or conversion.number < 0):
                raise ValueError("Negative or incomplete cost or price")
    return completed


def _transaction(entry, books, policies, options):
    """Work on local copies. A failed reduction cannot consume another entry's lots."""
    working = {}
    grouped = {}
    unassigned = []
    tolerances = interpolate.infer_tolerances(entry.postings, options)
    # Infer a missing lot currency from the supplied weights *before*
    # matching inventory. Otherwise an unrelated settlement currency
    # could generate two income legs and mask a missing exchange rate.
    candidates = {_weight_currency(p) for p in entry.postings if _currency(_weight_currency(p))}
    for index, p in enumerate(entry.postings):
        if p.cost is not None and not _currency(p.cost.currency):
            target = getattr(p.price, "currency", None)
            if not _currency(target):
                if len(candidates) > 1:
                    raise ValueError("Ambiguous cost currency")
                target = next(iter(candidates), None)
            if target:
                p = p._replace(cost=p.cost._replace(currency=target))
        parts = [p]
        if p.cost is not None and _number(getattr(p.units, "number", None)):
            key = p.account, p.units.currency
            if key not in working:
                working[key] = books.get(key, {}).copy()
            method = policies.get(p.account) or options.get('booking_method')
            reduced = _reduce(p, working[key], getattr(method, 'name', method) or 'STRICT')
            if reduced:
                parts = reduced
                for part in parts:
                    _record(working[key], part)
        for part in parts:
            ccy = _weight_currency(part)
            if _currency(ccy):
                grouped.setdefault(ccy, []).append((index, part))
            else:
                unassigned.append((index, part))
    if len([p for _, p in unassigned if p.units is MISSING]) > 1:
        raise ValueError("Too many missing numbers in transaction")
    if unassigned and not grouped:
        raise ValueError("Cannot determine posting currency")
    for item in unassigned:
        p = item[1]
        if len(grouped) > 1 and (p.cost is not None or p.price is not None
                                 or _number(getattr(p.units, 'number', None))):
            raise ValueError("Ambiguous posting currency")
        for group in grouped.values():
            group.append(item)
    postings = []
    for ccy, group in grouped.items():
        group.sort(key=lambda item: item[0])
        postings.extend(_group([p for _, p in group], ccy, entry, tolerances,
                               options.get("use_precise_interpolation", False)))
    for p in postings:
        _record(books.setdefault((p.account, p.units.currency), {}), p)
    return entry._replace(postings=postings, meta={**entry.meta, '__tolerances__': tolerances})


def book(entries, options):
    lots, policies, result, errors = {}, {}, [], []
    for entry in entries:
        if isinstance(entry, data.Open):
            policies[entry.account] = entry.booking
        elif isinstance(entry, data.Transaction):
            try:
                entry = _transaction(entry, lots, policies, options)
            except (ArithmeticError, ValueError) as exc:
                error = ReductionError if isinstance(exc, _InvalidReduction) else BookingError
                errors.append(error(entry.meta, str(exc), entry))
                entry = entry._replace(postings=[])
        result.append(entry)
    return result, errors


def _tolerance(balance, options):
    if balance.tolerance is not None:
        return balance.tolerance
    exponent = balance.amount.number.as_tuple().exponent
    multiplier = options.get("tolerance_multiplier", Decimal("0.5"))
    return (2 * multiplier).scaleb(exponent) if exponent < 0 else ZERO


def _accumulate(totals, txn):
    for p in txn.postings:
        account = p.account
        while account:
            totals[account, p.units.currency] += p.units.number
            account = account.rpartition(':')[0]


def _padding(pad, balance, difference):
    units = Amount(difference, balance.amount.currency)
    memo = f"(Padding inserted for Balance of {balance.amount} for difference {units})"
    legs = [data.Posting(pad.account, units, None, None, None, balance.meta),
            data.Posting(pad.source_account, Amount(-difference, units.currency),
                         None, None, None, balance.meta)]
    return data.Transaction(pad.meta, pad.date, "P", None, memo, data.EMPTY_SET, data.EMPTY_SET, legs)


def pad(entries, options):
    """A pad may explain the first following assertion in each currency exactly once."""
    if not any(isinstance(e, data.Pad) for e in entries):
        return entries, []
    active, inserted, errors = {}, {}, []
    totals, holdings = defaultdict(Decimal), defaultdict(Decimal)
    for index, entry in enumerate(entries):
        if isinstance(entry, data.Transaction):
            _accumulate(totals, entry)
            for p in entry.postings:
                if p.cost is not None:
                    holdings[p.account, p.units.currency, p.cost] += p.units.number
        elif isinstance(entry, data.Pad):
            active[entry.account] = index, set()
            inserted[index] = []
        elif isinstance(entry, data.Balance) and entry.account in active:
            pos, attempted = active[entry.account]
            ccy = entry.amount.currency
            if ccy in attempted:
                continue
            attempted.add(ccy)
            diff = entry.amount.number - totals[entry.account, ccy]
            if abs(diff) <= _tolerance(entry, options):
                continue
            if any(a == entry.account and c == ccy and q for (a, c, _), q in holdings.items()):
                errors.append(PadError(entry.meta, "Cannot pad a position held at cost", entry))
                continue
            generated = _padding(entries[pos], entry, diff)
            inserted[pos].append(generated)
            _accumulate(totals, generated)
    result = []
    for index, entry in enumerate(entries):
        result.append(entry)
        if index in inserted:
            if not inserted[index]:
                errors.append(PadError(entry.meta, "Unused Pad entry", entry))
            result.extend(inserted[index])
    return result, errors


def validate(entries, options):
    """Check ordered account lifecycle, posting weights and opening balances."""
    opened, closed, assertions, commodities = {}, set(), {}, set()
    totals = defaultdict(Decimal)
    results, errors = [], []
    for entry in entries:
        def error(reason, cls=ValidationError):
            errors.append(cls(entry.meta, reason, entry))

        def check(account, currency=None):
            if account not in opened:
                error(f"Invalid reference to unknown account '{account}'")
                return
            if account in closed and not isinstance(entry, (data.Note, data.Document, data.Balance)):
                error(f"Invalid reference to inactive account '{account}'")
            allowed = opened[account].currencies
            if currency and allowed and currency not in allowed:
                if isinstance(entry, data.Balance):
                    error(f"Invalid currency '{currency}' for Balance directive: {account}", BalanceError)
                else:
                    error(f"Invalid currency {currency} for account '{account}'")

        if isinstance(entry, data.Open):
            if entry.account in opened:
                error(f"Duplicate open directive for {entry.account}")
            opened[entry.account] = entry
        elif isinstance(entry, data.Close):
            check(entry.account)
            closed.add(entry.account)
        elif isinstance(entry, data.Commodity):
            if entry.currency in commodities:
                error(f"Duplicate commodity directive for {entry.currency}")
            commodities.add(entry.currency)
        elif isinstance(entry, data.Transaction):
            for p in entry.postings:
                check(p.account, p.units.currency)
            residual = defaultdict(Decimal)
            for p in entry.postings:
                residual[_weight_currency(p)] += _weight(p)
            tolerances = entry.meta.get('__tolerances__', {})
            values = [str(Amount(total, ccy)) for ccy, total in residual.items()
                      if abs(total) > tolerances.get(ccy, tolerances.get("*", ZERO))]
            if values:
                error("Transaction does not balance: (" + ", ".join(values) + ")")
            _accumulate(totals, entry)
        elif isinstance(entry, data.Balance):
            account, ccy = entry.account, entry.amount.currency
            check(account, ccy)
            key = account, ccy, entry.date
            if key in assertions and assertions[key] != entry.amount.number:
                error("Duplicate balance assertion with different amounts")
            assertions[key] = entry.amount.number
            actual = totals[account, ccy]
            difference = actual - entry.amount.number
            if abs(difference) > _tolerance(entry, options):
                side = "little" if difference < 0 else "much"
                error(f"Balance failed for '{account}': expected {entry.amount} != accumulated "
                      f"{actual} {ccy} ({abs(difference)} too {side})", BalanceError)
                entry = entry._replace(diff_amount=Amount(difference, ccy))
        elif isinstance(entry, data.Pad):
            check(entry.account)
            check(entry.source_account)
        elif isinstance(entry, (data.Note, data.Document)):
            check(entry.account)
        results.append(entry)
    return results, errors
