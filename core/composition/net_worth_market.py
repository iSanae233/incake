"""Root-keyed non-accounting observation cache for the daily estimate route."""
from concurrent.futures import Future
from datetime import date
from decimal import Decimal
from threading import Lock
from time import time

from core import read_context, workspaces
from core.adapters.json_files import atomic_json
from core.domain.net_worth_trend import Observation
import json


_lock = Lock()
_flights = {}
TODAY_TTL = 600
HISTORY_TTL = 86400
RETRY_AFTER = 600


def _path(ledger):
    return workspaces.data_home() / 'cache' / 'net-worth-estimates' / (ledger + '.json')


def read(ledger):
    try:
        payload = json.loads(read_context.file_bytes(_path(ledger)))
    except (FileNotFoundError, ValueError):
        return {}
    return payload['series'] if isinstance(payload, dict) and payload.get('version') == 1 else {}


def _key(pair):
    return '/'.join(pair)


def pending(cache, pairs, first, last, today):
    now = time()
    result = set()
    for pair in pairs:
        checked = cache.get(_key(pair), {}).get('checked')
        if checked and checked['first'] <= first.isoformat() and checked['last'] >= last.isoformat():
            ttl = RETRY_AFTER if not checked['ok'] else TODAY_TTL if last == today else HISTORY_TTL
            if 0 <= now - checked['at'] < ttl:
                continue
        result.add(pair)
    return result


def observations(cache, pairs):
    return {pair: tuple(Observation(date.fromisoformat(row[0]), date.fromisoformat(row[1]),
                                   Decimal(row[2]), row[3]) for row in cache.get(_key(pair), {}).get('quotes', ()))
            for pair in pairs}


def refresh(ledger, pairs, first, last, today, fetch):
    with _lock:
        flight = _flights.get(ledger)
        if flight is None:
            flight = _flights[ledger] = Future()
            owner = True
        else:
            owner = False
    if not owner:
        flight.result()
        if not pending(read(ledger), pairs, first, last, today):
            return False
        return refresh(ledger, pairs, first, last, today, fetch)
    try:
        earlier = read(ledger)
        wanted = pending(earlier, pairs, first, last, today)
        if not wanted:
            return False
        obtained = fetch(wanted, first, last)
        for pair in wanted:
            key = _key(pair)
            previous = {row[0]: row for row in earlier.get(key, {}).get('quotes', ())}
            for row in obtained.get(pair, ()):
                if first <= row.day <= row.available <= last and row.value.is_finite() and row.value > 0:
                    previous[row.day.isoformat()] = [row.day.isoformat(), row.available.isoformat(),
                                                     format(row.value, 'f'), row.provider]
            earlier[key] = {'checked': {'first': first.isoformat(), 'last': last.isoformat(),
                                        'at': time(), 'ok': bool(obtained.get(pair))},
                            'quotes': [row for _, row in sorted(previous.items())[-740:]]}
        atomic_json(_path(ledger), {'version': 1, 'series': earlier})
        return True
    finally:
        with _lock:
            del _flights[ledger]
            flight.set_result(None)
