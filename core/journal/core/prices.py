"""Dated price lookup for diagnostic and comparison tools."""
from bisect import bisect_right
from .data import Price
from .number import ONE


def build_price_map(entries):
    series = {}
    for entry in entries:
        if isinstance(entry, Price):
            key = entry.currency, entry.amount.currency
            series.setdefault(key, []).append((entry.date, entry.amount.number))
    result = {}
    for key in series:
        if key in result:
            continue


        reverse = key[::-1]
        if len(series.get(reverse, ())) > len(series[key]):
            key, reverse = reverse, key
        quotes = dict(series[key])
        if reverse != key:
            for day, rate in series.get(reverse, ()):
                if rate:
                    quotes[day] = ONE / rate
        result[key] = sorted(quotes.items())
        if reverse != key:
            result[reverse] = [(day, ONE / rate) for day, rate in result[key] if rate]
    return result


def get_price(series, pair, date=None):
    if isinstance(pair, str):
        pair = tuple(pair.split("/"))
    if pair[0] == pair[1]:
        return None, ONE
    rows = series.get(pair, ())
    end = len(rows) if date is None else bisect_right(rows, date, key=lambda r: r[0])
    return rows[end - 1] if end else (None, None)
