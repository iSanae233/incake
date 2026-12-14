"""Ordered market quotes and benchmark returns over explicit periods."""
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, localcontext
from pathlib import PurePath
import re

from core.journal.core.amount import Amount
from core.journal.core.data import Commodity, Open, Price, Transaction
from core.domain import accounting_policy

from core.contracts.legacy_hash import correction_digest
from core.contracts.period import month_last_day


# Only these expressly supported Yahoo market identities are eligible. The
# ledger commodity is market-qualified; it is not sent to the provider as ticker.
LISTING_PROVIDER = 'Yahoo Finance'
LISTING_EXCHANGES = {'XNAS': frozenset({'NMS', 'NGM', 'NCM'}), 'XNYS': frozenset({'NYQ'})}
LISTING_META = 'measurement_listing'
LISTING_PRICE_META = 'verified_listing'
LISTING_CLOSE_META = 'verified_close'


@dataclass(frozen=True)
class PricingListing:
    commodity: str
    ticker: str
    venue: str
    currency: str

    @property
    def key(self):
        return f'yahoo:{self.ticker}:{self.venue}:{self.currency}'


@dataclass(frozen=True)
class ListingClose:
    listing: PricingListing
    day: date
    value: Decimal

    @property
    def revision(self):
        return _close_revision(self.listing.commodity, self.listing.currency, self.listing.key, self.day, self.value)


def _close_revision(symbol, currency, key, day, value):
    return correction_digest((symbol, currency, key, day.isoformat(), format(value, 'f')))


def _listing_declarations(entries, commodity, day):
    return [entry for entry in entries if isinstance(entry, Commodity) and entry.currency == commodity and entry.date <= day]


def declared_listing(entries, commodity, day):
    """Describe the recorded listing even when this product cannot price it."""
    matches = _listing_declarations(entries, commodity, day)
    if len(matches) != 1:
        return {}
    meta = matches[0].meta or {}
    fields = {'symbol': 'pricing_symbol', 'venue': 'pricing_venue', 'currency': 'pricing_currency'}
    return {field: value for field, key in fields.items() if isinstance(value := meta.get(key), str) and value}


def pricing_listing(entries, commodity, day):
    """Read an explicitly registered listing, never infer venue from a ticker or cost."""
    matches = _listing_declarations(entries, commodity, day)
    if len(matches) > 1:
        return None, ('conflicting_listing',)
    meta = (matches[0].meta or {}) if matches else {}
    ticker, venue, currency = (meta.get(key) for key in ('pricing_symbol', 'pricing_venue', 'pricing_currency'))
    missing = tuple(key for key, value in zip(('security_symbol', 'listing_market', 'quote_currency'),
                                               (ticker, venue, currency), strict=True)
                    if not isinstance(value, str) or not value)
    if missing:
        return None, missing
    unsupported = tuple(key for key, eligible in (
        ('unsupported_symbol', re.fullmatch(r'[A-Z][A-Z0-9]{0,9}', ticker)),
        ('unsupported_market', venue in LISTING_EXCHANGES),
        ('unsupported_quote_currency', currency == 'USD'),
    ) if not eligible)
    if unsupported:
        return None, unsupported
    if commodity != f'{ticker}.{venue}':
        return None, ('market_qualified_commodity',)
    return PricingListing(commodity, ticker, venue, currency), ()


def listing_registrations(entries, *, through=None):
    """(base, commodity) -> adjustment declaration for the custom path only."""
    return {(e.meta['measured_position'], e.meta['measurement_symbol']): e for e in entries
            if isinstance(e, Open) and e.meta.get(LISTING_META)
            and e.meta.get('measured_position') and e.meta.get('measurement_symbol')
            and (through is None or accounting_policy.measurement_start(e) <= through)}


def _positive_price(value):
    return isinstance(value, Decimal) and value.is_finite() and value > 0


def _verified_listing_price(entry, key, prices_file):
    meta = entry.meta or {}
    return (meta.get(LISTING_PRICE_META) == key and bool(meta.get('filename'))
            and PurePath(meta['filename']) == prices_file and _positive_price(entry.amount.number)
            and meta.get(LISTING_CLOSE_META) == _close_revision(entry.currency, entry.amount.currency, key,
                                                              entry.date, entry.amount.number))


def listing_close_day(day):
    """This adapter supports weekday close or preceding Friday, not holiday inference."""
    return day - timedelta(days=max(day.weekday() - 4, 0))


def listing_observation(entries, listing, day, prices_file):
    """Read the unique, recent producer observation; do not let bare Prices shadow it."""
    window = [e for e in entries if isinstance(e, Price) and e.currency == listing.commodity
              and valuation_price_floor(day) <= e.date <= day]
    path = PurePath(prices_file)
    if any(e.amount.currency != listing.currency or not _verified_listing_price(e, listing.key, path)
           for e in window):
        return None, True
    observed = listing_close_day(day)
    daily = defaultdict(set)
    for entry in window:
        daily[entry.date].add(entry.amount.number)
    if any(len(values) != 1 or on > observed or on.weekday() >= 5 for on, values in daily.items()):
        return None, True
    if observed not in daily:
        return None, False
    return ListingClose(listing, observed, daily[observed].pop()), False


def price_map(entries):
    """(commodity, quote) -> [(date, rate)], with custom series isolated from legacy prices."""
    if isinstance(entries, Iterator):
        entries = tuple(entries)
    scoped = defaultdict(list)
    for (_, commodity), entry in listing_registrations(entries).items():
        meta = entry.meta
        filename = meta.get('filename')
        prices_file = PurePath(filename).with_name('prices.bean') if filename else None
        scoped[commodity].append((accounting_policy.measurement_start(entry).replace(day=1), meta[LISTING_META],
                                  meta.get('measurement_currency'), prices_file))
    prices = {}
    for e in entries:
        if isinstance(e, Price):
            bindings = {(key, quote, path) for start, key, quote, path in scoped.get(e.currency, ()) if start <= e.date}
            if bindings and (len(bindings) != 1 or not any(
                    e.amount.currency == quote and _verified_listing_price(e, key, path)
                    for key, quote, path in bindings)):
                continue
            prices.setdefault((e.currency, e.amount.currency), []).append(
                (e.date, e.amount.number)
            )
    for v in prices.values():
        v.sort()
    return prices


def dated_price_at(prices, commodity, quote, day):
    best_date, best_price = None, None
    for d, r in prices.get((commodity, quote), ()):
        if d <= day:
            best_date, best_price = d, r
    return best_date, best_price


def price_at(prices, commodity, quote, day):
    return dated_price_at(prices, commodity, quote, day)[1]


def valuation_pairs(entries, day, currencies, unit_cost, crypto_method, *, include_cost_holdings=False):
    """Quote pairs for nonzero positions at this month-end, annotated for 24/7 markets."""
    holdings = defaultdict(Decimal)
    quotes = defaultdict(set)
    for entry in entries:
        if not isinstance(entry, Transaction) or entry.date > day:
            continue
        for posting in entry.postings:
            account, units = posting.account, posting.units
            symbol = getattr(units, "currency", None)
            if (not account.startswith("Assets:") or not symbol or symbol in currencies
                    or not units.number or crypto_method == "cost" and account.startswith("Assets:Intangible")
                    or account not in unit_cost and not (include_cost_holdings and posting.cost)):
                continue
            key = (account, symbol)
            holdings[key] += units.number
            if account in unit_cost:
                quotes[key].add(unit_cost[account][0])
            elif posting.cost.currency in currencies:
                quotes[key].add(posting.cost.currency)
    required = {}
    for (account, symbol), quantity in holdings.items():
        if not quantity:
            continue
        for quote in quotes[account, symbol]:
            pair = (symbol, quote)
            required[pair] = required.get(pair, False) or account.startswith("Assets:Intangible")
    return required


def valuation_price_floor(day, *, continuous=False):
    return day if continuous else max(day.replace(day=1), day - timedelta(days=4))


def missing_valuation_pairs(entries, day, pairs):
    """A 24/7 holding needs the exact close; a trading venue may close earlier."""
    prices = price_map(entries)
    missing = []
    for (symbol, quote), exact in sorted(pairs.items()):
        observed, price = dated_price_at(prices, symbol, quote, day)
        if (observed is None or observed < valuation_price_floor(day, continuous=exact)
                or not price.is_finite() or price <= 0):
            missing.append((symbol, quote))
    return tuple(missing)


def month_end_fx_floor(day):
    return max(day.replace(day=1), day - timedelta(days=max(day.weekday() - 4, 0)))


def observed_month_end_rate(quotes, original: str, base: str, day: date) -> tuple[str, Decimal] | None:
    """Find a single formal month-end quote, with a same-month weekend close."""


    first = month_end_fx_floor(day)
    return _latest_quote(quotes, original, base, first.isoformat(), day.isoformat())


def latest_cached_rate(quotes, original: str, base: str, through: date) -> tuple[str, Decimal] | None:
    """A recent local observation may inform an estimate only."""
    return _latest_quote(quotes, original, base, "", through.isoformat())


def quote_entries(quotes):
    return [Price({}, date.fromisoformat(on), original, Amount(rate, quote))
            for (original, quote), series in quotes.items() for on, rate in series]


def _latest_quote(quotes, original, base, start, end):
    cutoff = date.fromisoformat(end) + timedelta(days=1)
    rate, legs = exchange_paths(quote_entries(quotes), cutoff, [original], base)[original]
    if rate is not None:
        observed = min((leg.date.isoformat() for leg in legs), default=end)
        if observed >= start:
            return observed, rate


def _benchmark_series(prices, symbol):
    ""






    cands = [(q, s) for (c, q), s in prices.items() if c == symbol and s]
    if not cands:
        return None
    cands.sort(key=lambda t: -len(t[1]))
    return cands[0]


def benchmark_returns(prices, symbol, month_rows, *, require_recent=False):
    """基准逐月收益 + 区间累计（价格比值，法币折算在分子分母里抵消——
    见 core/invest_view.monthly_returns 的月内同汇率折算同一考虑，两端
    用同一个月的汇率，比值里天然约掉，不需要再乘汇率）。

    `month_rows` 是 core/invest_view.monthly_returns() 输出的
    `["months"]`（含 start/end 边界），与组合收益共用同一份月份切分，
    保证两条线可比。任一月两端价格缺失，该月记 None；只要有一个月是
    None，区间累计（twr）就是 None（同组合口径的「任一月无解则整体
    None」）。
    """
    found = _benchmark_series(prices, symbol)
    if found is None:
        return None
    quote, _series = found
    rows = []
    for row in month_rows:
        begin_day, end_day = (row[key] - timedelta(days=1) for key in ("start", "end"))
        begin_date, p_b = dated_price_at(prices, symbol, quote, begin_day)
        end_date, p_e = dated_price_at(prices, symbol, quote, end_day)
        r = None
        if require_recent and (begin_date is None or begin_date < valuation_price_floor(begin_day)
                               or end_date is None or end_date < valuation_price_floor(end_day)
                               or not p_b.is_finite() or not p_e.is_finite() or min(p_b, p_e) <= 0):
            p_b = None
        if p_b is not None and p_e is not None and p_b != 0:
            with localcontext() as ctx:
                ctx.prec = 60
                r = (p_e - p_b) / p_b
        rows.append({"month": row["month"], "r": r})
    twr = None
    if rows and all(r["r"] is not None for r in rows):
        with localcontext() as ctx:
            ctx.prec = 60
            prod = Decimal("1")
            for r in rows:
                prod *= (Decimal("1") + r["r"])
            twr = prod - Decimal("1")
    return {"symbol": symbol, "quote": quote, "rows": rows, "twr": twr}


REFERENCE_CURRENCY = "CNY"


def reference_symbols(currencies, base):
    return sorted((set(currencies) | {base}) - {REFERENCE_CURRENCY})


def fiat_quotes(quotes, currencies, base):
    values = {REFERENCE_CURRENCY: Decimal(1)}
    for symbol in reference_symbols(currencies, base):
        raw = quotes.get((symbol, REFERENCE_CURRENCY))
        value = Decimal(str(raw)) if raw is not None else None
        if not _positive_price(value):
            raise ValueError(f"缺少 {symbol}/{REFERENCE_CURRENCY} 正规行情")
        values[symbol] = value
    return {(ccy, base): values[ccy] / values[base] for ccy in currencies if ccy != base}


class ExchangeRates(dict):
    def __init__(self, values, base):
        super().__init__(values)
        self.base = base


def _exchange_graph(entries, cutoff, currencies):
    from core.domain.account_vocabulary import legal_tender

    latest = {}
    conflicts = set()
    for entry in entries:
        if not isinstance(entry, Price) or entry.date >= cutoff:
            continue
        pair = entry.currency, entry.amount.currency
        previous = latest.get(pair)
        if previous is None or entry.date > previous.date:
            latest[pair] = entry
            conflicts.discard(pair)
        elif entry.date == previous.date and entry.amount != previous.amount:
            conflicts.add(pair)
    fiat = legal_tender(cutoff - timedelta(days=1))
    graph = defaultdict(dict)
    reverse = []
    for (source, target), entry in latest.items():
        if target not in fiat or source == target:
            continue
        if source in fiat or source in currencies:
            graph[source][target] = entry
        if source in fiat:
            reverse.append((target, source, entry))
    return graph, reverse, conflicts


def exchange_paths(entries, cutoff, currencies, base=None):
    base = base or accounting_policy.base_of(currencies)
    currencies = tuple(currencies)
    graph, reverse, conflicts = _exchange_graph(entries, cutoff, currencies)

    def paths(source, visited):
        edges = graph[source]
        if base in edges:
            yield [edges[base]]
        if len(visited) == 3:
            return
        for target, entry in edges.items():
            if target != base and target not in visited:
                for rest in paths(target, visited | {target}):
                    yield [entry, *rest]

    def measured(source, legs):
        numerator = denominator = Decimal(1)
        for entry in reversed(legs):
            pair = entry.currency, entry.amount.currency
            value = entry.amount.number
            if pair in conflicts or not _positive_price(value):
                return None, []
            if entry.amount.currency == source:
                numerator *= value
                source = entry.currency
            else:
                denominator *= value
                source = entry.amount.currency
        return numerator / denominator, legs

    def priority(legs):
        return min(entry.date for entry in legs), -len(legs)

    result = {ccy: (Decimal(1), []) for ccy in currencies if ccy == base}
    if base == 'CNY':
        for ccy in currencies:
            if ccy != base and (legs := next(paths(ccy, {ccy}), None)):
                result[ccy] = measured(base, legs)
    if len(result) < len(currencies):
        for source, target, entry in reverse:
            direct = graph[source].get(target)
            if not direct or direct.date < entry.date:
                graph[source][target] = entry
        for ccy in currencies:
            if ccy not in result:
                legs = max(paths(ccy, {ccy}), key=priority, default=None)
                result[ccy] = measured(base, legs) if legs else (None, [])
    return {ccy: result[ccy] for ccy in currencies}


def exchange_rates(entries, cutoff, currencies, base=None):
    base = base or accounting_policy.base_of(currencies)
    paths = exchange_paths(entries, cutoff, currencies, base)
    return ExchangeRates({ccy: rate or Decimal(0) for ccy, (rate, _) in paths.items()}, base)


def missing_month_end_rates(entries, day, currencies, base=None):
    first = month_end_fx_floor(day)
    base = base or accounting_policy.base_of(currencies)
    paths = exchange_paths(entries, day + timedelta(days=1), set(currencies) - {base}, base)
    return {ccy for ccy, (rate, quotes) in paths.items()
            if rate is None or any(quote.date < first for quote in quotes)}


def month_end_rates(entries, currencies, cutoff=None, base=None):
    cache = {}

    def rates_for(month):
        if month not in cache:
            end = month_last_day(month) + timedelta(days=1)
            if cutoff is not None:
                end = min(cutoff, end)
            cache[month] = exchange_rates(entries, end, currencies, base)
        return cache[month]

    return rates_for


def unmapped_positions(entries, document, day):
    measured = accounting_policy.unit_cost(document, entries, through=day)
    snapshot = accounting_policy.snapshot(document)
    trading = {e.account for e in entries if isinstance(e, Open) and e.date <= day
               and (e.meta or {}).get("cn_l1") == "交易性金融资产"}
    holdings = {}
    for entry in entries:
        if not isinstance(entry, Transaction) or entry.date > day:
            continue
        for leg in entry.postings:
            if leg.account in trading and leg.account not in measured and leg.cost and leg.units:
                if any(leg.account == a or leg.account.startswith(a + ":") for a in snapshot):
                    continue
                key = (leg.account, leg.units.currency)
                holdings[key] = holdings.get(key, Decimal(0)) + leg.units.number
    return sorted(key for key, quantity in holdings.items() if quantity)
