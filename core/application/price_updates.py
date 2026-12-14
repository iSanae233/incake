"""Plan workspace price changes against the prices observed before publication."""
from concurrent.futures import Future
from datetime import date
from threading import Lock
from decimal import Decimal, InvalidOperation

from core import corporate_actions, prices_refresh
from core.application import market_quote_review
from core.contracts.errors import CorrectionError
from core.contracts.period import correction_month, month_last_day
from core.contracts.source_errors import SourceError
from core.domain import accounting_policy, market_prices
from core.domain.account_vocabulary import legal_tender


def _text(blob):
    return blob.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n") if blob is not None else ""


def refresh(root, day, *, collect_quotes, equity_symbols, collect_splits, admitted, files, review_scope=None):
    """Fetch network inputs, then replan under ownership of the fresh file."""
    with admitted(root):
        pass
    quotes = collect_quotes(root, day)
    result = prices_refresh.plan(prices_refresh.parse_existing(_text(files.read_prices(root))), quotes, day)
    splits = {}
    if result["warnings"]:
        blocked = sorted({row["symbol"] for row in result["warnings"]} & set(equity_symbols(root)))
        if blocked:
            oldest = min(row["old_date"] for row in result["warnings"])
            for symbol, rows in collect_splits(blocked, oldest).items():
                splits[symbol] = [
                    corporate_actions.split_event(symbol, row["date"], row["numerator"],
                                                  row["denominator"], source="yahoo")
                    for row in rows
                ]

    with admitted(root):
        previous = files.read_prices(root)
        text = _text(previous)
        if splits:
            currently_equities = set(equity_symbols(root))
            splits = {symbol: events for symbol, events in splits.items() if symbol in currently_equities}
        result = prices_refresh.plan(prices_refresh.parse_existing(text), quotes, day, splits=splits)
        if result["to_write"]:
            separator = "\n" if text and not text.endswith("\n") else ""
            lines = "\n".join(prices_refresh.format_line(*row) for row in result["to_write"])
            files.replace_prices_locked(root, previous, (text + separator + lines + "\n").encode("utf-8"))
        if review_scope is not None and result["warnings"]:
            review_ledger, latest_issued = review_scope(root)
            prior = files.read_reviews(root)
            updated = market_quote_review.update_offers(prior, result, quotes, prices_refresh.parse_existing(text),
                                                        day, ledger=review_ledger, latest_issued=latest_issued)
            files.save_reviews_locked(root, prior, updated)
    return result, max((observed_on for observed_on, _ in quotes.values()), default=day)


def outstanding_reviews(root, *, files, review_scope):
    ledger, latest_issued = review_scope(root)
    return market_quote_review.outstanding(files.read_reviews(root), _text(files.read_prices(root)),
                                           ledger=ledger, latest_issued=latest_issued, day=date.today().isoformat())


def review_quote(root, identity, decision, *, files, admitted, review_scope, provider_for):
    with admitted(root):
        previous = files.read_prices(root)
        offers = files.read_reviews(root)
        ledger, latest_issued = review_scope(root)
        current = date.today()
        document, line = market_quote_review.decide(
            offers, _text(previous), identity, decision, ledger=ledger, latest_issued=latest_issued,
            day=current.isoformat(), provider_for=lambda pair: provider_for(root, pair, through=current))
        if document is not None:
            files.save_reviews_locked(root, offers, document)
        if line is not None:
            contents = previous or b""
            separator = b"\n" if contents and not contents.endswith(b"\n") else b""
            files.replace_prices_locked(root, previous, contents + separator + (line + "\n").encode("utf-8"))
    return dict(review_id=identity, decision=decision)


def refresh_legacy(root, day, *, collect_quotes, admitted, files):
    """Collect outside the lock, then replace one date's automatic quote batch."""
    with admitted(root):
        pass
    quotes = collect_quotes(root, day)
    with admitted(root):
        replace_legacy_quotes_locked(root, day, quotes, files=files)
    return quotes


def replace_legacy_quotes_locked(root, day, quotes, *, files):
    """Refresh the existing monthly batch while the issuer owns the root."""
    previous = files.read_prices(root)
    if previous is None:
        raise FileNotFoundError("prices.bean")
    updated = prices_refresh.legacy_batch(_text(previous), quotes, day)
    files.replace_prices_locked(root, previous, updated.encode("utf-8"))


def append_market_quotes_locked(root, day, quotes, *, files):
    """Fill monthly market gaps without replacing any existing same-day quote."""
    previous = files.read_prices(root)
    existing = prices_refresh.parse_existing(_text(previous))
    added, dates = {}, {}
    for pair, quote in quotes.items():
        observed, value = (quote[0].isoformat(), quote[1]) if isinstance(quote, tuple) else (day, quote)
        if observed <= day and not any(on == observed for on, _ in existing.get(pair, ())):
            value = prices_refresh.quantize(value)
            if value.is_finite() and value > 0:
                added[pair], dates[pair] = value, observed
    if added:
        contents = previous or b""
        separator = b"\n" if contents and not contents.endswith(b"\n") else b""
        lines = "\n".join(prices_refresh.format_line(dates[symbol, currency], symbol, value, currency)
                          for (symbol, currency), value in sorted(added.items())) + "\n"
        files.replace_prices_locked(root, previous, contents + separator + lines.encode("utf-8"))
    return added

def publish_listing_close_locked(root, day, close, *, files):
    """Append a typed observation from the verified listing adapter, never replace a price."""
    from core.journal.parser import parser

    if (not isinstance(close, market_prices.ListingClose)
            or close.day != market_prices.listing_close_day(day)
            or not close.value.is_finite() or close.value <= 0):
        raise ValueError('无有效的当月市场收盘观察。')
    previous = files.read_prices(root)
    text = _text(previous)
    entries, errors, _ = parser.parse_string(text, report_filename=str(root / 'prices.bean'))
    existing, conflict = market_prices.listing_observation(entries, close.listing, day, root / 'prices.bean')
    if errors or conflict or (existing and existing != close):
        raise CorrectionError('行情文件已有不兼容的观察，请核对原记录。', code='prices_changed', status=409)
    if existing:
        return
    listing = close.listing
    line = (f'{close.day} price {listing.commodity} {close.value:f} {listing.currency}\n'
            f'  {market_prices.LISTING_PRICE_META}: "{listing.key}"\n'
            f'  {market_prices.LISTING_CLOSE_META}: "{close.revision}"\n')
    contents = previous or b''
    separator = b'\n' if contents and not contents.endswith(b'\n') else b''
    files.replace_prices_locked(root, previous, contents + separator + line.encode('ascii'))


_historical_lock = Lock()
_historical_pending = {}


def _shared_historical_fixing(key, publish):
    """Share one lookup and publication, including its failure, among concurrent readers."""
    with _historical_lock:
        pending = _historical_pending.get(key)
        if pending is None:
            pending = _historical_pending[key] = Future()
            owner = True
        else:
            owner = False
    if not owner:
        return pending.result()
    try:
        result = publish()
    except BaseException as exc:
        pending.set_exception(exc)
        raise
    else:
        pending.set_result(result)
        return result
    finally:
        with _historical_lock:
            del _historical_pending[key]


def month_end_fx(root, month, currency, *, fetch, admitted, files, policy_files, issued,
                 reporting=None, reporting_needed=None):
    ""
    today = date.today()
    if correction_month(month) > today.strftime('%Y-%m'):
        raise CorrectionError("本月尚未到月末，暂时无法取得月末汇率", code="future_quote")
    day = month_last_day(month)
    if day > today:
        raise CorrectionError("本月尚未到月末，暂时无法取得月末汇率", code="future_quote")
    if not isinstance(currency, str) or currency not in legal_tender(day):
        raise CorrectionError("请选择有效的法币", field="currency")
    if reporting and reporting['date'] != day.isoformat():
        raise CorrectionError("所需汇率日期已变化，请重新读取", status=409, code="fx_scope_changed")

    def inspect():
        if issued(root, month) or reporting and issued(root, reporting['month']):
            raise CorrectionError("已发行月份请从更正流程处理历史行情", status=409, code="issued_period")
        policy = accounting_policy.effective(month, *policy_files.pair(root, missing_projection=True))
        base = accounting_policy.functional_currency(policy)
        if reporting and reporting['base'] != base:
            raise CorrectionError("本位币已变化，请重新读取", code="policy_changed", status=409)
        previous = files.read_prices(root)
        quotes = prices_refresh.parse_existing(_text(previous))
        existing = market_prices.observed_month_end_rate(quotes, currency, base, day)
        if existing is None and any(on == day.isoformat() for on, _ in quotes.get((currency, base), ())):
            raise CorrectionError("已有月末行情无效或互相冲突，请核对价格记录", status=409, code="conflicting_quotes")
        if reporting and not existing and not reporting_needed(root, day, reporting['month'], currency):
            raise CorrectionError("本期折算所需的汇率已有变化，请重新读取", status=409, code="fx_scope_changed")
        return base, previous, existing

    def result(base, observed):
        on, rate = observed
        return dict(month=month, currency=currency, base=base, date=on, rate=str(rate))

    # Every request checks its own current admission before joining. The owner
    # repeats the same checks after obtaining the quote, immediately before writing.
    with admitted(root):
        base, _, observed = inspect()
        if currency == base:
            return result(base, (day.isoformat(), Decimal(1)))
        if observed:
            return result(base, observed)

    def publish():
        with admitted(root):
            first_base, _, observed = inspect()
            if first_base != base:
                raise CorrectionError("本位币已变化，请重新取得汇率", code="policy_changed", status=409)
            if observed:
                return result(base, observed)
        # A cross rate is derived from the same provider response and observation.
        symbols = [c for c in (currency, base) if c != "CNY"]
        try:
            quotes = fetch(day.isoformat(), currencies=symbols)
            values = {"CNY": Decimal(1)}
            for symbol in symbols:
                value = Decimal(str(quotes.get((symbol, "CNY"))))
                if not value.is_finite() or value <= 0:
                    raise ValueError("invalid historical rate")
                values[symbol] = value
            rate = (values[currency] / values[base]).quantize(Decimal("0.00000001"))
            if rate <= 0:
                raise ValueError("rate below supported precision")
        except (SourceError, InvalidOperation, ValueError) as error:
            raise CorrectionError(f"未取得 {month} 的 {currency}/{base} 历史汇率，可稍后重试",
                                  code="historical_rate_unavailable", status=502) from error
        with admitted(root):
            current_base, previous, observed = inspect()
            if current_base != base:
                raise CorrectionError("本位币已变化，请重新取得汇率", code="policy_changed", status=409)
            if observed:
                return result(base, observed)
            line = f"{day} price {currency}  {rate} {base}  ; auto historical FX\n"
            contents = previous or b""
            separator = b"\n" if contents and not contents.endswith(b"\n") else b""
            files.replace_prices_locked(root, previous, contents + separator + line.encode("ascii"))
            return result(base, (day.isoformat(), rate))

    return _shared_historical_fixing((root, day, currency, base), publish)
