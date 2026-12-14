"""Public dated references for the analytical trend. No accounting price writes."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
import re
import time as monotonic_time
from zoneinfo import ZoneInfo

from core.adapters.market_quotes import CRYPTO_PAIRS, EQUITY_QUOTE, _KRAKEN_OHLC_KEYS
from core.contracts.source_errors import SourceError
from core.domain.net_worth_trend import Observation
from core.domain.account_vocabulary import legal_tender
from core.online_fetch import json_request


_reads = ThreadPoolExecutor(max_workers=4, thread_name_prefix='trend-quotes')


def _midnight(day):
    return datetime.combine(day, time(), timezone.utc)


def _number(raw):
    value = Decimal(str(raw))
    if not value.is_finite() or value <= 0:
        raise ValueError('invalid public quote')
    return value


def _equity(pair, first, last, now, deadline):
    symbol, quote = pair
    body = json_request('get', f'https://query1.finance.yahoo.com/v8/finance/chart/{symbol}',
                        params={'period1': int(_midnight(first).timestamp()),
                                'period2': int(_midnight(last + timedelta(days=2)).timestamp()), 'interval': '1d'},
                        headers={'User-Agent': 'Mozilla/5.0'}, channel='Yahoo Finance', phase='每日估值行情',
                        deadline=deadline)
    result, = body['chart']['result']
    meta = result['meta']
    if meta.get('symbol', '').upper() != symbol.upper() or meta.get('currency') != quote:
        return {}
    exchange = ZoneInfo(meta.get('exchangeTimezoneName', 'America/New_York'))
    rows = {}
    for stamp, value in zip(result['timestamp'], result['indicators']['quote'][0]['close'], strict=True):
        if value is None:
            continue
        when = datetime.fromtimestamp(stamp, exchange).date()
        actual_close = datetime.combine(when, time(16), exchange)
        provisional = meta.get('regularMarketTime')
        offered = datetime.fromtimestamp(provisional, exchange) if provisional else None
        if actual_close > now and (not offered or offered.date() != when or not offered <= now):
            continue
        available = (min(actual_close, now) if when == now.astimezone(exchange).date() else actual_close).astimezone().date()
        if first <= when <= last and available <= last:
            tick = (meta.get('regularMarketPrice') if actual_close > now else value)
            if tick is not None:
                rows[when] = Observation(when, max(when, available), _number(tick), 'Yahoo Finance')
    return {pair: tuple(rows.values())}


def _crypto(pair, first, last, now, deadline):
    symbol, _ = pair
    market = next(key for key, value in CRYPTO_PAIRS.items() if value == symbol)
    body = json_request('get', 'https://api.kraken.com/0/public/OHLC',
                        params={'pair': market, 'interval': 1440, 'since': int(_midnight(first).timestamp())},
                        channel='Kraken', phase='每日估值行情', deadline=deadline)
    candles = {key: rows for key, rows in body['result'].items() if key != 'last'}
    if body['error'] or len(candles) != 1 or set(candles) - {market, _KRAKEN_OHLC_KEYS[market]}:
        return {}
    rows = {}
    for row in next(iter(candles.values())):
        start = datetime.fromtimestamp(row[0], timezone.utc)
        if row[0] % 86400 or start > now:
            continue
        when = start.date()
        available = min(start + timedelta(days=1), now).astimezone().date()
        if first <= when <= last and available <= last:
            rows[when] = Observation(when, max(when, available), _number(row[4]), 'Kraken')
    return {pair: tuple(rows.values())}


def _fiat(base, currencies, first, last, now, deadline):
    rates = {}
    params = {'base': base, 'symbols': ','.join(currencies)}
    body = json_request('get', f'https://api.frankfurter.dev/v1/{first}..{last}', params=params,
                        channel='Frankfurter', phase='每日估值汇率', deadline=deadline)
    if body.get('base') != base or _number(body.get('amount', 1)) != 1:
        return {}
    for raw_day, observations in body['rates'].items():
        day = date.fromisoformat(raw_day)
        fixing = datetime.combine(day, time(16), ZoneInfo('Europe/Brussels'))
        available = fixing.astimezone().date()
        if not first <= day <= last or fixing > now or available > last:
            continue
        for currency in currencies:
            if currency in observations:
                rates[(currency, day)] = Observation(day, max(day, available), Decimal(1) / _number(observations[currency]),
                                                    'Frankfurter ECB')
    missing = [currency for currency in currencies if not any(ccy == currency for ccy, _ in rates)]
    for provider in ('CFETS', 'MAS'):
        if not missing or monotonic_time.monotonic() >= deadline:
            break
        try:
            official = json_request('get', f'https://api.frankfurter.dev/v2/providers/{provider}/rates',
                                    params={'base': base, 'from': first.isoformat(), 'to': last.isoformat(),
                                            'quotes': ','.join(missing), 'expand': 'providers'},
                                    channel='Frankfurter', phase='每日官方参考汇率', deadline=deadline)
            for row in official:
                currency = row['quote']
                day = date.fromisoformat(row['date'])
                proof, = row['providers']
                # Official reference-rate series do not guarantee a precise
                # publication hour. Apply them from the next calendar day.
                available = day + timedelta(days=1)
                if (row['base'] == base and currency in missing and first <= day <= last and available <= last
                        and proof['key'] == provider and proof['date'] == row['date'] and not proof.get('excluded')
                        and _number(row['rate']) == _number(proof['rate'])):
                    rates.setdefault((currency, day), Observation(day, available, Decimal(1) / _number(row['rate']),
                                                                  'Frankfurter ' + provider))
        except (SourceError, ValueError, KeyError, TypeError, InvalidOperation):
            continue
    return {(currency, base): tuple(row for (ccy, _), row in rates.items() if ccy == currency)
            for currency in currencies}


def fetch(pairs, first, last, *, now=None):
    now = now or datetime.now(timezone.utc)
    deadline = monotonic_time.monotonic() + 15
    tender = legal_tender(last)
    fiat = {(symbol, quote) for symbol, quote in pairs if symbol in tender and quote in tender}
    equities = sorted(pair for pair in pairs - fiat
                      if pair[1] == EQUITY_QUOTE and re.fullmatch(r'[A-Z][A-Z0-9.-]{0,15}', pair[0]))
    crypto = sorted(pair for pair in pairs if pair[1] == 'EUR' and pair[0] in CRYPTO_PAIRS.values())
    tasks = []
    for base in sorted({quote for _, quote in fiat}):
        currencies = sorted(symbol for symbol, quote in fiat if quote == base)
        tasks.append(_reads.submit(_fiat, base, currencies, first, last, now, deadline))
    for pair in equities:
        tasks.append(_reads.submit(_equity, pair, first, last, now, deadline))
    for pair in crypto:
        tasks.append(_reads.submit(_crypto, pair, first, last, now, deadline))
    values = {}
    for task in tasks:
        try:
            values.update(task.result())
        except (SourceError, ValueError, KeyError, TypeError, IndexError, InvalidOperation, OSError):
            continue
    return values
