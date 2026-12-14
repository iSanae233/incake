"""Network quote providers operating on explicitly selected symbols and dates."""
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import re

import requests

CRYPTO_PAIRS = {"XBTEUR": "BTC", "ETHEUR": "ETH", "BABYEUR": "BABY"}
_KRAKEN_OHLC_KEYS = {"XBTEUR": "XXBTZEUR", "ETHEUR": "XETHZEUR", "BABYEUR": "BABYEUR"}
EQUITY_QUOTE = "USD"
_HISTORICAL_REFERENCE_PROVIDERS = ("CFETS", "MAS")


def _fiat_values(body,currencies):
    from core.online_fetch import SourceError
    rates=body.get('rates') if isinstance(body,dict) else None
    if not isinstance(rates,dict):raise SourceError('汇率','法币行情','protocol')
    values={}
    for ccy in currencies:
        value=None
        try:value=Decimal(str(rates.get(ccy)))
        except (ValueError,ArithmeticError):pass
        if value is None or not value.is_finite() or value<=0:
            raise SourceError('汇率',f'{ccy}/CNY 正规行情')
        values[ccy]=value
    return values


def _fiat_quotes(body,currencies):
    values = _fiat_values(body, currencies)
    out = {(ccy, 'CNY'): float(1/value) for ccy, value in values.items()}
    if 'USD' in values and 'HKD' in values:
        out[('USD','HKD')]=float(values['HKD']/values['USD'])
    return out

def fetch_fiat_latest(currencies):
    from core.online_fetch import json_request
    body=json_request('get','https://open.er-api.com/v6/latest/CNY',channel='汇率',phase='当日法币行情',client=requests)
    return _fiat_quotes(body,currencies)

def _historical_fiat_document(day, currencies):
    """Prefer the existing ECB series, then fill holes from named official data."""
    from core.online_fetch import json_request
    from core.contracts.source_errors import SourceError

    try:
        requested = date.fromisoformat(day)
    except (TypeError, ValueError):
        raise SourceError("汇率", "指定的历史报价日期无效", "protocol") from None
    currencies = tuple(currencies)
    if (day != requested.isoformat() or requested > date.today()
            or any(not isinstance(ccy, str) or not re.fullmatch(r"[A-Z]{3}", ccy) for ccy in currencies)):
        raise SourceError("汇率", "指定的历史报价日期或法币无效", "protocol")
    currencies = tuple(dict.fromkeys(ccy for ccy in currencies if ccy != "CNY"))
    if not currencies:
        return {"base": "CNY", "date": day, "rates": {}}

    phase = _historical_phase(requested, currencies, "ECB")
    try:
        body = json_request('get', f"https://api.frankfurter.dev/v1/{day}", channel='汇率',
                            phase=phase, client=requests,
                            params={"base": "CNY", "symbols": ",".join(currencies)})
    except SourceError as exc:
        if exc.status not in (404, 422):
            raise
        body = None

    rates = {}
    fixing = None
    if body is not None:
        if (not isinstance(body, dict) or body.get("base") != "CNY" or not isinstance(body.get("rates"), dict)
                or _historical_number(body.get("amount", 1), phase) != 1):
            raise SourceError("汇率", phase + "基准币或单位不符", "protocol")
        fixing = _fixing_date(body.get("date"), requested, phase)
        for ccy in currencies:
            if ccy in body["rates"]:
                rates[ccy] = _historical_number(body["rates"][ccy], _historical_phase(requested, (ccy,), "ECB"))
        if not rates:
            fixing = None

    mismatched = set()
    for provider in _HISTORICAL_REFERENCE_PROVIDERS:
        missing = [ccy for ccy in currencies if ccy not in rates]
        if not missing:
            break
        published = _provider_historical_rates(provider, requested, missing)
        if fixing is None and published:
            fixing = max(on for on, _ in published.values())
        for ccy, (observed, rate) in published.items():
            if observed != fixing:
                mismatched.add(ccy)
                continue
            rates[ccy] = rate
    missing = [ccy for ccy in currencies if ccy not in rates]
    if missing:
        issue = "未取得同一有效观察日的正式行情" if mismatched.intersection(missing) else "缺少正式历史行情"
        raise SourceError("汇率", _historical_phase(requested, missing) + issue)
    return {"base": "CNY", "date": fixing.isoformat(), "rates": rates}


def _historical_phase(requested, currencies, provider=None):
    pairs = "、".join(f"{ccy}/CNY" for ccy in currencies)
    return f"{requested} {pairs} {provider + ' ' if provider else ''}"


def _historical_number(value, phase):
    from core.contracts.source_errors import SourceError

    try:
        number = Decimal(str(value))
    except (TypeError, ValueError, InvalidOperation):
        number = None
    if number is None or not number.is_finite() or number <= 0:
        raise SourceError("汇率", phase + "历史报价数值无效", "protocol")
    return number


def _fixing_date(value, requested, phase):
    from core.contracts.source_errors import SourceError

    try:
        observed = date.fromisoformat(value)
        month_end = (requested + timedelta(days=1)).month != requested.month
        valid = (observed.isoformat() == value and 0 <= (requested - observed).days <= 7
                 and (not month_end or observed.month == requested.month))
    except (TypeError, ValueError, OverflowError):
        valid = False
    if not valid:
        raise SourceError("汇率", phase + "历史报价日期不符", "protocol")
    return observed


def _provider_historical_rates(provider, requested, currencies):
    """Accept only attributed, same-base official observations, including non-working days."""
    from core.online_fetch import json_request
    from core.contracts.source_errors import SourceError

    phase = _historical_phase(requested, currencies, provider)
    try:
        rows = json_request('get', f"https://api.frankfurter.dev/v2/providers/{provider}/rates",
                            channel='汇率', phase=phase, client=requests,
                            params={'base':'CNY', 'date':requested.isoformat(), 'quotes':','.join(currencies),
                                    'expand':'providers'})
    except SourceError as exc:
        if exc.status in (404, 422):
            return {}
        raise
    if not isinstance(rows, list):
        raise SourceError("汇率", phase + "正式报价格式不符", "protocol")
    result = {}
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise SourceError("汇率", phase + "正式报价格式不符", "protocol")
        ccy = row.get("quote")
        if ccy not in currencies:
            raise SourceError("汇率", phase + "报价币种不符", "protocol")
        pair = _historical_phase(requested, (ccy,), provider)
        if row.get("base") != "CNY" or ccy in seen:
            raise SourceError("汇率", pair + "基准币不符或报价重复", "protocol")
        seen.add(ccy)
        proofs = row.get("providers")
        # Unattributed rows can be implied by a peg, even when returned by the API.
        if not proofs:
            continue
        if (not isinstance(proofs, list) or len(proofs) != 1 or not isinstance(proofs[0], dict)
                or proofs[0].get("key") != provider or proofs[0].get("excluded")
                or proofs[0].get("date") != row.get("date")):
            raise SourceError("汇率", pair + "官方报价来源不符", "protocol")
        observed = _fixing_date(row.get("date"), requested, pair)
        rate = _historical_number(row.get("rate"), pair)
        if _historical_number(proofs[0].get("rate"), pair) != rate:
            raise SourceError("汇率", pair + "官方报价数值不一致", "protocol")
        result[ccy] = (observed, rate)
    return result


def fetch_fiat_historical(day, currencies):
    values = _historical_fiat_document(day, currencies)["rates"]
    out = {(ccy, "CNY"): Decimal(1) / value for ccy, value in values.items()}
    if "USD" in values and "HKD" in values:
        out["USD", "HKD"] = values["HKD"] / values["USD"]
    return out


def fetch_fiat_acquisition(day, currencies):
    ""
    body = _historical_fiat_document(day, currencies)
    values = body['rates']
    return body['date'], {'CNY': Decimal(1), **{symbol: 1/value for symbol, value in values.items()}}

def fetch_crypto_latest():
    # Kraken 返回键可能是老式记法（XBTEUR→XXBTZEUR），按代币记号匹配
    tokens = {"XBT": "BTC", "ETH": "ETH", "BABY": "BABY"}
    r = requests.get(
        "https://api.kraken.com/0/public/Ticker",
        params={"pair": ",".join(CRYPTO_PAIRS)},
        timeout=30,
    )
    r.raise_for_status()
    body = r.json()
    out = {}
    for key, data in body.get("result", {}).items():
        if "EUR" not in key:
            continue
        for tok, sym in tokens.items():
            if tok in key:
                out[(sym, "EUR")] = float(data["c"][0])
                break
    for err in body.get("error") or []:
        print("Kraken:", err, file=sys.stderr)
    return out

def fetch_crypto_historical(day, symbols=None, *, exact=False):
    # Kraken 日线时间是 UTC 开盘。正式月结使用同一天且已结束的日线。
    target = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    if exact and target.date() >= datetime.now(timezone.utc).date():
        return {}
    since = int((target - timedelta(days=7)).timestamp())
    out = {}
    for pair, sym in CRYPTO_PAIRS.items():
        if symbols is not None and sym not in symbols:
            continue
        from core.online_fetch import json_request, SourceError
        phase = f'{day} {sym}/EUR 历史定价'
        body = json_request('get',
            "https://api.kraken.com/0/public/OHLC",
            channel='Kraken', phase=phase, client=requests,
            params={"pair": pair, "interval": 1440, "since": since},
        )
        if (not isinstance(body, dict) or body.get('error')
                or not isinstance(body.get('result'), dict)):
            raise SourceError('Kraken', phase, 'protocol')
        markets = {k: v for k, v in body["result"].items() if k != "last"}
        if exact and (len(markets) != 1 or not markets.keys() <= {pair, _KRAKEN_OHLC_KEYS[pair]}):
            raise SourceError('Kraken', phase, 'protocol')
        candles = next(iter(markets.values()), [])
        if not isinstance(candles, list):
            raise SourceError('Kraken', phase, 'protocol')
        eligible = {}
        for c in candles:
            valid = False
            try:
                stamp = int(c[0])
                when = datetime.fromtimestamp(stamp, tz=timezone.utc).date()
                value = Decimal(str(c[4]))
                valid = value.is_finite() and value > 0 and (not exact or stamp % 86400 == 0)
            except (ValueError, ArithmeticError, TypeError, IndexError):
                pass
            if not valid:
                raise SourceError('Kraken', phase, 'protocol')
            if when <= target.date() and (not exact or when == target.date()):
                if when in eligible and eligible[when] != value:
                    raise SourceError('Kraken', phase, 'protocol')
                eligible[when] = value
        if eligible:
            value = eligible[max(eligible)]
            out[(sym, "EUR")] = value if exact else float(value)
    return out

def fetch_etf_dated(day, symbols):
    ""











    target = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    # 回看 10 天：够跨过长周末与连假。窗口内一根 K 都没有就报「无数据」，
    # 不再往前够——那只会把一个很旧的收盘价贴上今天的日期。
    p1 = int((target - timedelta(days=10)).timestamp())
    p2 = int((target + timedelta(days=1)).timestamp())
    out = {}
    for sym in symbols:
        try:
            r = requests.get(
                f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}",
                params={"period1": p1, "period2": p2, "interval": "1d"},
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=30,
            )
            r.raise_for_status()
            data = r.json()["chart"]["result"][0]
            meta = data["meta"]
            if meta["symbol"] != sym or meta["currency"] != EQUITY_QUOTE:
                raise ValueError("returned ticker or quote currency does not match the request")
            closes = [
                (datetime.fromtimestamp(t, tz=timezone.utc).date(), c)
                for t, c in zip(
                    data["timestamp"], data["indicators"]["quote"][0]["close"]
                )
                if c is not None
            ]
            closes = [x for x in closes if x[0] <= target.date()]
        except Exception as exc:
            print(f"Yahoo: {sym} 取价失败（保留旧价）: {exc}", file=sys.stderr)
            continue
        if closes:
            out[(sym, EQUITY_QUOTE)] = closes[-1]
        else:
            print(f"Yahoo: {sym} 无数据", file=sys.stderr)
    return out

def fetch_listing_close(listing, day):
    """Strict dated Yahoo chart path for an explicitly registered US listing."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    from core.contracts.source_errors import SourceError
    from core.domain.market_prices import (
        LISTING_EXCHANGES, LISTING_PROVIDER, ListingClose, listing_close_day, valuation_price_floor,
    )
    from core.online_fetch import json_request

    venue = LISTING_EXCHANGES.get(listing.venue)
    if (not venue or listing.currency != 'USD' or not re.fullmatch(r'[A-Z][A-Z0-9]{0,9}', listing.ticker)
            or listing.commodity != f'{listing.ticker}.{listing.venue}'):
        raise SourceError(LISTING_PROVIDER, '未配置该标的、市场及报价币', 'protocol')
    try:
        exchange_zone = ZoneInfo('America/New_York')
    except ZoneInfoNotFoundError:
        raise SourceError(LISTING_PROVIDER, '本机缺少上市市场时区数据', 'protocol') from None
    if day >= datetime.now(exchange_zone).date():
        raise SourceError(LISTING_PROVIDER, '请求日尚无完整的日线收盘')
    start = valuation_price_floor(day)
    p1 = int(datetime.combine(start, datetime.min.time(), exchange_zone).timestamp())
    p2 = int(datetime.combine(day + timedelta(days=1), datetime.min.time(), exchange_zone).timestamp())
    phase = f'{day} {listing.ticker} {listing.venue}/{listing.currency}'
    body = json_request('get', f'https://query1.finance.yahoo.com/v8/finance/chart/{listing.ticker}',
                        channel=LISTING_PROVIDER, phase=phase, client=requests,
                        params={'period1': p1, 'period2': p2, 'interval': '1d'},
                        headers={'User-Agent': 'Mozilla/5.0'})
    try:
        chart = body['chart']
        if 'error' not in chart or chart['error'] is not None or not isinstance(chart['result'], list):
            raise ValueError
        record, = chart['result']
        meta = record['meta']
        if (meta['symbol'] != listing.ticker or meta['currency'] != listing.currency or meta['exchangeName'] not in venue
                or meta['exchangeTimezoneName'] != exchange_zone.key or meta['dataGranularity'] != '1d'
                or meta['instrumentType'] not in ('EQUITY', 'ETF')):
            raise ValueError
        quote, = record['indicators']['quote']
        timestamps, closes = record['timestamp'], quote['close']
        if not isinstance(timestamps, list) or not isinstance(closes, list) or not timestamps:
            raise ValueError
        observed = start - timedelta(days=1)
        for stamp, close in zip(timestamps, closes, strict=True):
            if type(stamp) is not int or not p1 <= stamp < p2 or type(close) not in (int, float, Decimal):
                raise ValueError
            session = datetime.fromtimestamp(stamp, tz=exchange_zone).date()
            value = Decimal(str(close))
            if not observed < session <= day or session.weekday() >= 5 or not value.is_finite() or value <= 0:
                raise ValueError
            observed = session
        if observed != listing_close_day(day):
            raise ValueError
    except (KeyError, TypeError, ValueError, ArithmeticError):
        raise SourceError(LISTING_PROVIDER, phase + ' 返回的市场身份、日期或收盘数据不完整或不一致', 'protocol') from None
    return ListingClose(listing, observed, value)


def fetch_splits(symbol, since, until=None):
    ""





















    day_since = _as_date(since)
    day_until = _as_date(until) if until else None
    p1 = int(datetime(day_since.year, day_since.month, day_since.day,
                      tzinfo=timezone.utc).timestamp())
    p2 = int((datetime(day_until.year, day_until.month, day_until.day,
                       tzinfo=timezone.utc) + timedelta(days=2)).timestamp()
             if day_until else datetime.now(timezone.utc).timestamp()
             + 86400)
    try:
        r = requests.get(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
            params={"period1": p1, "period2": p2, "interval": "1d",
                    "events": "split"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=30,
        )
        r.raise_for_status()
        result = r.json()["chart"]["result"][0]
        raw = ((result.get("events") or {}).get("splits") or {})
    except Exception as exc:
        print(f"Yahoo splits: {symbol} 取拆股事件失败（按「无事件」处理）: "
              f"{exc}", file=sys.stderr)
        return []

    out = []
    for item in raw.values():
        try:
            ts = int(item["date"])
            day = datetime.fromtimestamp(ts, tz=timezone.utc).date()
            num = Decimal(str(item["numerator"]))
            den = Decimal(str(item["denominator"]))
        except Exception as exc:
            print(f"Yahoo splits: {symbol} 事件 {item!r} 解不动，跳过: {exc}",
                  file=sys.stderr)
            continue
        if num <= 0 or den <= 0 or num == den:
            continue
        if day < day_since or (day_until and day > day_until):
            continue
        out.append({"symbol": symbol, "date": day,
                    "numerator": num, "denominator": den,
                    "ratio": item.get("splitRatio")
                    or f"{_plain(num)}:{_plain(den)}"})
    out.sort(key=lambda r: r["date"])
    return out

def _as_date(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return datetime.strptime(str(v), "%Y-%m-%d").date()

def _plain(v):
    ""


    return str(v.to_integral_value()) if v == v.to_integral_value() else str(v)
