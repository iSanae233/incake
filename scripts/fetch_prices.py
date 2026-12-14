import os
import sys
from datetime import date
from pathlib import Path


CODE_ROOT = Path(__file__).resolve().parents[1]
# 数据根：LEDGER_ROOT 环境变量指定工作区（runs.py/演示生成器注入），
# 缺省 = 主仓库。代码与依赖永远走 CODE_ROOT，账本数据走 ROOT。
ROOT = Path(os.environ.get("LEDGER_ROOT") or CODE_ROOT)

#: 政策里一只 USD 标的都没有时的回落清单（空账本 / 代码侧模板）
ETF_SYMBOLS = ()
#: Yahoo 走的报价币——只有美股这一条腿。别的市场要各自的后缀规则（.HK 等），
#: 不在本管道覆盖范围，届时按缺失如实报，不拿美股价冒充。


if str(CODE_ROOT) not in sys.path:
    # 裸跑（cwd 不在代码根）时也要能 `from config import policy`
    sys.path.insert(0, str(CODE_ROOT))


from core.adapters import market_quotes
from core.domain import market_prices
from core.domain.accounting_policy import base_of
from core.adapters.market_quotes import CRYPTO_PAIRS, EQUITY_QUOTE, fetch_crypto_historical, fetch_crypto_latest, fetch_splits


def fetch_fiat_latest(currencies=None):
    return _ledger_fiat(ROOT) if currencies is None else market_quotes.fetch_fiat_latest(currencies)


def fetch_fiat_historical(day, currencies=None):
    """Use dated formal reference quotations, including any verified official coverage fallback."""
    return _ledger_fiat(ROOT, day) if currencies is None else market_quotes.fetch_fiat_historical(day, currencies)


def fetch_etf_dated(day, symbols=None):
    return market_quotes.fetch_etf_dated(day, equity_symbols() if symbols is None else symbols)


def _market_declarations(root):
    from core.journal.parser import parser

    chart = Path(root) / 'accounts.bean'
    declarations, errors, _ = parser.parse_file(str(chart)) if chart.is_file() else ((), (), None)
    return () if errors else declarations


def equity_symbols(root=None, *, through=None):
    """旧式股票清单；限定市场的持仓只走其独立的验证取价。"""
    from config import policy
    from core.domain import accounting_policy

    root = Path(root or ROOT)
    pol_path = root / "config" / "policy.yaml"
    try:
        pol = policy.load(pol_path) if pol_path.exists() else {}
    except Exception as exc:                      # 政策读不动不该拖垮取价
        print(f"政策读取失败，回落缺省取价清单: {exc}", file=sys.stderr)
        pol = {}
    crypto = set(CRYPTO_PAIRS.values())
    fiat = accounting_policy.currencies(pol)
    out = set()
    declarations = _market_declarations(root)
    custom = {account for account, _ in market_prices.listing_registrations(declarations)}
    unit_cost = accounting_policy.unit_cost(pol, declarations, through=through or date.today())
    for account, (quote, _adj) in unit_cost.items():
        if quote != EQUITY_QUOTE or account in custom:
            continue
        symbol = account.rsplit(":", 1)[-1]
        if symbol in crypto or symbol in fiat:
            continue
        out.add(symbol)
    return tuple(sorted(out)) or ETF_SYMBOLS


def fiat_currencies(root=None):
    from config.policy import currencies_of
    return currencies_of(ROOT if root is None else root)


def _ledger_fiat(root, day=None):
    currencies = fiat_currencies(root)
    base = base_of(currencies)
    if not set(currencies) - {base}:
        return {}
    symbols = market_prices.reference_symbols(currencies, base)
    quotes = fetch_fiat_latest(symbols) if day is None else fetch_fiat_historical(day, currencies=symbols)
    if base == market_prices.REFERENCE_CURRENCY:
        return quotes
    return market_prices.fiat_quotes(quotes, currencies, base)


def fetch_etf(day, symbols=None):
    """美股日线收盘（价格字典，CLI 既有入口）。见 `fetch_etf_dated()`。"""
    return {k: v[1] for k, v in fetch_etf_dated(day, symbols).items()}


def collect_splits(symbols, since, until=None):
    """一批标的的拆股事件：{symbol: [事件…]}（只收非空）。

    **逐标的兜异常**由 `fetch_splits()` 自己做（一只拿不到不该把整批带走），
    本函数只负责循环与「空的不进结果」。
    """
    out = {}
    for sym in symbols:
        events = fetch_splits(sym, since, until)
        if events:
            out[sym] = events
    return out


def quote_provider(root, pair, *, through):
    symbol, quote = pair
    if quote == "EUR" and symbol in CRYPTO_PAIRS.values():
        return "Kraken"
    if quote == EQUITY_QUOTE and symbol in equity_symbols(root, through=through):
        return "Yahoo Finance"
    currencies = fiat_currencies(root)
    if symbol in currencies and quote in currencies:
        return "open.er-api.com"
    return None


class MarketObservations(dict):
    def __init__(self):
        super().__init__()
        self.providers = {}

    def observe(self, pair, day, value, provider):
        self[pair] = (day, value)
        self.providers[pair] = provider


def collect_quotes(root, day=None):
    """`POST /api/prices/refresh` 要取的全部报价（core/prices_refresh.plan
    的输入）：{(commodity, quote): (date_str, Decimal)}。

    法币/加密固定按「取价当天」（open.er-api.com / Kraken Ticker 本就是
    即时价，没有"上一交易日"这个概念——法币每天开盘、加密 24/7 不收盘）；
    美股按各自**实际**最近交易日（`fetch_etf_dated`，可能早于取价当天，
    如周末/节假日刷新）。三段各自 try/except（与既有 CLI `main()` 同一条
    纪律）：一类失败不拖垮另外两类，如实报到 stderr。

    `root` 显式传入，不碰模块级 `ROOT`/`LEDGER_ROOT`——多工作区场景下
    每次请求各自的账本各自的政策，不共用长驻进程的第一次读取（坑 47）。
    """
    from core.prices_refresh import quantize

    today = date.today().isoformat()
    day = day or today
    out = MarketObservations()
    try:
        for (b, q), v in _ledger_fiat(root).items():
            out.observe((b, q), today, quantize(v), "open.er-api.com")
    except Exception as exc:
        print(f"法币行情获取失败: {exc}", file=sys.stderr)
    try:
        for (b, q), v in fetch_crypto_latest().items():
            out.observe((b, q), today, quantize(v), "Kraken")
    except Exception as exc:
        print(f"加密行情获取失败（保留旧价）: {exc}", file=sys.stderr)
    try:
        for (b, q), (d, v) in fetch_etf_dated(day, equity_symbols(root, through=date.fromisoformat(day))).items():
            out.observe((b, q), d.isoformat(), quantize(v), "Yahoo Finance")
    except Exception as exc:
        print(f"美股行情获取失败（保留旧价）: {exc}", file=sys.stderr)
    return out


def collect_legacy_quotes(root, day):
    """Gather the complete batch for the standalone, explicit-day refresh."""
    fiat = _ledger_fiat(root, None if day == date.today().isoformat() else day)
    return {**fiat, **collect_market_quotes(root, day)}


def collect_market_quotes(root, day, *, pairs=None):
    """Supplement crypto and security closes after formal FX has been collected."""
    if pairs is not None:
        from core.domain.market_prices import listing_registrations

        custom = {commodity for _, commodity in listing_registrations(_market_declarations(root))}
        crypto = {symbol for symbol, quote in pairs if quote == "EUR" and symbol in CRYPTO_PAIRS.values()}
        stocks = {symbol for symbol, quote in pairs if quote == EQUITY_QUOTE
                  and symbol not in CRYPTO_PAIRS.values() and symbol not in custom}
        quotes = {}
        if crypto:
            quotes.update({pair: (date.fromisoformat(day), value)
                           for pair, value in fetch_crypto_historical(day, sorted(crypto), exact=True).items()})
        if stocks:
            quotes.update(fetch_etf_dated(day, sorted(stocks)))
        return {pair: value for pair, value in quotes.items() if pair in pairs}
    quotes = {}
    try:
        quotes.update(
            fetch_crypto_latest()
            if day == date.today().isoformat()
            else fetch_crypto_historical(day)
        )
    except Exception as exc:
        print(f"加密行情获取失败（保留旧价）: {exc}", file=sys.stderr)
    try:
        quotes.update(fetch_etf(day, equity_symbols(root)))
    except Exception as exc:
        print(f"美股行情获取失败（保留旧价）: {exc}", file=sys.stderr)

    return quotes


def print_legacy_quotes(quotes):
    for (base, quote), v in sorted(quotes.items()):
        print(f"{base}->{quote}: {v:.6f}")


def main():
    from core.composition.price_updates import refresh_legacy
    from core.contracts.errors import CorrectionError, WalletError

    day = sys.argv[1] if len(sys.argv) > 1 else date.today().isoformat()
    try:
        quotes = refresh_legacy(ROOT, day, collect_quotes=collect_legacy_quotes)
    except (CorrectionError, WalletError) as error:
        print(str(error), file=sys.stderr)
        return 1
    print_legacy_quotes(quotes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
