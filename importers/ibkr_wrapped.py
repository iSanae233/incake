""











































from core.contracts.importer_versions import IMPORTER_VERSIONS

VERSION = IMPORTER_VERSIONS["ibkr"]
# 注：`opening_lots_from_flex` 是**期初建仓**的旁路产出，不经 `extract()`，
# 加它不改变任何一份报文解析出的分录，故本号不动（约定见 importers/__init__.py）。

import json
import os
import re
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import yaml
from ibflex.enums import AssetClass

from core.journal.core import amount, data
from core.journal.core.number import D
from core.contracts.source_errors import SourceAccountError
from core.domain.broker_accounts import IBKR_ACCOUNT, flex_account
from core.secret_stream import secret_stream
from core.adapters.import_policy_files import document as read_policy
from core.adapters.dividend_tax_file import read_claims
from core.domain import dividend_withholding as dividend_tax
from importers import flex_entries as upstream
from importers import month_window
from importers.ibkr_transport import download as download_flex
from importers.ingestion import Importer as BaseImporter

CASH = "Assets:Invest:IBKR:Cash"
FX_PAIR = re.compile(r"([A-Z]{3})\.([A-Z]{3})")

DEFAULT_ROOT = "Assets:Invest:IBKR"
# 每单位成本精度（同 core/lots.py、importers/za_invest.py）
UNIT_COST_EXP = Decimal("0.00000001")
COST_EXP = Decimal("0.01")


QTY_EPS = Decimal("0.00000001")
# 成本对账容差：costBasisMoney 券商只给到 6 位小数，逐笔 cost 求和会多出尾数
COST_EPS = Decimal("0.01")


def _ledger_start(pol=None):
    """The opening month from the calling ledger policy."""
    if pol is None:
        pol = read_policy()
    fm = ((pol.get("fair_value") or {}).get("first_month")
          or (pol.get("fx") or {}).get("first_month"))
    if not fm:
        raise RuntimeError(
            "IBKR 导入需要开账月：请在 config/policy.yaml 配置 "
            "fair_value.first_month（YYYY-MM）")
    y, m = str(fm).split("-")
    return date(int(y), int(m), 1)


class Importer(BaseImporter):
    def __init__(self, config=None, *, window=None):
        super().__init__()
        self.run_config = config
        self.window = window

    def identify(self, filepath: str) -> bool:
        return Path(filepath).name.endswith("ibkr.yaml")

    def account(self, filepath: str) -> str:
        return ""

    def getAssetAccount(self, account, asset):
        return account_for(asset)

    def getLiquidityAccount(self, account, currency):
        return CASH

    def getReceivableAccount(self, account):
        return "Assets:Invest:IBKR:Receivable"

    def getIncomeAccount(self, account):
        return "Income:Invest:IBKR"

    def getFeeAccount(self, account):
        return "Expenses:Invest:Fees"

    def cleanupSymbol(self, symbol):
        return (symbol or "").partition(".")[0]

    def matches(self, trx, row, account):
        return (account == row["account"] and trx.dateTime == row["date"]
                and self.cleanupSymbol(trx.symbol) == row["symbol"]
                and upstream.per_share(trx.description) == upstream.per_share(row["description"]))

    def extract(self, filepath, existing=None):
        with secret_stream(filepath) as stream:
            with os.fdopen(os.dup(stream), "r") as source:
                config = yaml.safe_load(source)
        entries = self._source_entries(config, existing)
        start = _ledger_start() if self.run_config is None else _ledger_start(self.run_config["_policy"])
        kept = [e for e in entries if e.date >= start]
        if len(entries) != len(kept):
            print(
                f"[IBKR] 丢弃开账月（{start:%Y-%m}）前历史条目 "
                f"{len(entries) - len(kept)} 条（持仓成本由期初建仓覆盖）",
                file=sys.stderr,
            )
        filter_month = self.window.filter if self.window is not None else month_window.filter_entries
        kept = filter_month(kept, filepath, source="api")
        return [self._fix_fx(e) for e in kept]

    def _source_entries(self, config, existing):
        """一次下载解析 Flex；按账户、币种、时刻、标的和每股额合并股息与预扣税。"""
        self.source_coverage = ()
        expected = config.get(IBKR_ACCOUNT)
        if self.run_config is not None and "_ledger_root" in self.run_config and not expected:
            raise SourceAccountError("ibkr_account_unbound")
        price_lookup = upstream.PriceLookup(existing, config["baseCcy"])
        response = download_flex(config["token"], config["queryId"])
        statement = upstream.parser.parse(response)
        if not isinstance(statement, upstream.Types.FlexQueryResponse):
            raise SourceAccountError("ibkr_account_scope")
        flex_account(statement.FlexStatements, expected=expected)
        windows = [(stmt.fromDate, stmt.toDate) for stmt in statement.FlexStatements
                   if getattr(stmt, "fromDate", None) and getattr(stmt, "toDate", None)]
        if windows and len(windows) == len(statement.FlexStatements):
            start, end = max(left for left, _ in windows), min(right for _, right in windows)
            if start <= end:
                self.source_coverage = ((start, end),)
        entries = []
        for stmt in statement.FlexStatements:
            account = stmt.accountId
            for trade in stmt.Trades:
                entries.append(self._trade_entry(trade, account, config["baseCcy"]))

            dividends = []
            for trx in stmt.CashTransactions:
                if trx.type not in (upstream.CashAction.DIVIDEND, upstream.CashAction.WHTAX):
                    continue
                row = next((item for item in dividends if trx.currency == item["currency"]
                            and self.matches(trx, item, account)), None)
                if row is None:
                    row = {
                        "date": trx.dateTime, "symbol": self.cleanupSymbol(trx.symbol),
                        "currency": trx.currency, "account": account,
                        "description": trx.description, "type": trx.type,
                        "amount": D(0), "whAmount": D(0),
                        "source_transactions": [], "source_actions": [],
                    }
                    dividends.append(row)
                row["source_transactions"].append(str(getattr(trx, "transactionID", "") or ""))
                row["source_actions"].append(str(getattr(trx, "actionID", "") or ""))
                if trx.type == upstream.CashAction.WHTAX:
                    row["whAmount"] += trx.amount
                else:
                    row["amount"] += trx.amount
                    row["description"] = trx.description
                    row["type"] = trx.type
                    row["issuer_country"] = getattr(trx, "issuerCountryCode", None) or ""
            claims = None
            for row in dividends:
                tax = row["whAmount"]
                if row["type"] == upstream.CashAction.DIVIDEND:
                    if claims is None:
                        ledger_root = (self.run_config["_ledger_root"] if self.run_config is not None
                                       else Path(os.environ.get("LEDGER_ROOT") or Path(__file__).resolve().parents[1]))
                        claims = dividend_tax.validate_claims(read_claims(ledger_root))
                    entry = self._dividend_entry(row, max(-tax, D(0)), price_lookup)
                    entries.append(dividend_tax.normalize(entry, claims))
                    if tax <= 0:
                        continue
                # 未配对的扣税、或净退税都要单独保留，不能冲抵股息毛额。
                if tax:
                    entries.append(dividend_tax.standalone(SimpleNamespace(
                        amount=tax, currency=row["currency"], dateTime=row["date"],
                        description=row["description"], accountId=account,
                        transactionID=",".join(row["source_transactions"]))))
        return entries

    def _dividend_entry(self, row, paid, price_lookup):
        account, symbol, currency = row["account"], row["symbol"], row["currency"]
        day = row["date"].date()
        # 普通股息以原币入账；实际发生的 AutoFX 由独立成交记录生成。
        price = (None if "(Ordinary Dividend)" in row["description"]
                 else price_lookup.fetchPrice(currency, day))
        postings = [
            data.Posting(self.getAssetAccount(account, symbol), amount.Amount(D(0), symbol),
                         None, None, None, None),
            data.Posting(self.getLiquidityAccount(account, currency),
                         amount.Amount(row["amount"] - paid, currency), None, price, None, None),
        ]
        if paid:
            postings.append(data.Posting(self.getReceivableAccount(account),
                                         amount.Amount(paid, currency), None, None, None, None))
        postings.append(data.Posting(self.getIncomeAccount(account), None, None, None, None, None))
        meta = data.new_metadata("dividend", 0, {
            "account": account,
            "dividend_issuer_country": row["issuer_country"],
            "dividend_source_same_currency": "flex",
            "dividend_source_gross": str(row["amount"]),
            "dividend_source_withheld": str(paid),
            "dividend_source_net": str(row["amount"] - paid),
            "dividend_source_currency": currency,
            "dividend_source_transaction_ids": json.dumps(sorted(set(row["source_transactions"]))),
            "dividend_source_action_ids": json.dumps(sorted(set(row["source_actions"]))),
        })
        return data.Transaction(meta, day, "*", "", "Dividend: " + row["description"],
                                frozenset(), frozenset(), postings)

    def _trade_entry(self, trade, account, base_ccy):
        """证券成交三条腿均使用 Flex 原始 Decimal，不预先舍入现金。"""
        metadata = data.new_metadata("buy", 0, {"account": account})
        raw_fields = {
            "flex_trade_price": trade.tradePrice,
            "flex_trade_money": trade.tradeMoney,
            "flex_proceeds": trade.proceeds,
            "flex_net_cash": trade.netCash,
            "flex_ib_commission": trade.ibCommission,
            "flex_fx_rate_to_base": trade.fxRateToBase,
        }
        metadata.update({key: value for key, value in raw_fields.items()
                         if value is not None})
        if trade.tradeID is not None:
            metadata["flex_trade_id"] = str(trade.tradeID)
        # A ticker such as USD can also denote an equity. Only cash trades
        # carrying an explicit currency pair can become an FX transaction.
        category = getattr(trade, "assetCategory", None)
        pair = FX_PAIR.fullmatch(trade.symbol or "")
        foreign = trade.currency != base_ccy
        fx = trade.fxRateToBase if foreign else D(1)
        if category == AssetClass.CASH or (category is None and pair):
            if (not pair or pair[2] != trade.currency or pair[1] == pair[2]
                    or not trade.quantity or not trade.tradePrice or trade.tradePrice <= 0):
                raise ValueError("IBKR 外汇成交缺少一致的货币对和汇率，请核对 Flex 报告。")
            metadata["flex_currency_pair"] = pair[0]
            if trade.ibCommission:
                if not trade.ibCommissionCurrency:
                    raise ValueError("IBKR 外汇成交缺少佣金币种。")
                metadata["flex_fee_currency"] = trade.ibCommissionCurrency
            # 换汇经月份过滤后由 _fix_fx 按货币对和原文汇率重建现金腿。
            unit_cost = trade.tradePrice * fx
            fee_value = round(-trade.ibCommission, 2)
            if foreign:
                fee_value = round(fee_value * fx, 2)
            cash_value = round(trade.netCash, 2)
        else:
            if not trade.quantity or trade.tradeMoney is None:
                raise ValueError(f"IBKR 成交缺数量或 tradeMoney：{trade.tradeID}")
            if trade.ibCommissionCurrency == trade.currency:
                fee_fx = fx
            elif trade.ibCommissionCurrency == base_ccy:
                fee_fx = D(1)
            else:
                raise ValueError(
                    f"IBKR 佣金币种 {trade.ibCommissionCurrency} 无已知汇率："
                    f"{trade.tradeID}")
            unit_cost = trade.tradeMoney / trade.quantity * fx
            fee_value = -trade.ibCommission * fee_fx
            cash_value = trade.netCash
            balance = trade.tradeMoney * fx + fee_value + cash_value * fx
            if balance != 0:
                raise ValueError(
                    f"IBKR Flex 成交金额不一致：{trade.tradeID} 差 {balance} {base_ccy}")
        symbol = self.cleanupSymbol(trade.symbol)
        postings = [
            data.Posting(self.getAssetAccount(account, symbol), amount.Amount(trade.quantity, symbol),
                         data.CostSpec(unit_cost, None, base_ccy, None, None, False), None, None, None),
            data.Posting(self.getFeeAccount(account), amount.Amount(fee_value, base_ccy),
                         None, None, None, None),
            data.Posting(self.getLiquidityAccount(account, trade.currency),
                         amount.Amount(cash_value, trade.currency), None,
                         amount.Amount(fx, base_ccy) if foreign else None, None, None),
        ]
        return data.Transaction(metadata, trade.tradeDate, "*", "", "Buy",
                                frozenset(), frozenset(), postings)

    def _fix_fx(self, entry):
        """Use the quoted currency and original rate, independent of the broker base currency."""
        if not isinstance(entry, data.Transaction):
            return entry
        meta = entry.meta or {}
        pair = FX_PAIR.fullmatch(meta.get("flex_currency_pair", ""))
        if not pair or entry.postings[0].cost is None:
            return entry
        ccy, quote = pair.groups()
        qty = entry.postings[0].units.number
        rate = meta["flex_trade_price"]
        total = (qty * rate).quantize(D("0.01"))
        proceeds = meta.get("flex_proceeds")
        if (proceeds is None or -proceeds.quantize(D("0.01")) != total
                or abs(meta["flex_trade_money"]).quantize(D("0.01")) != abs(total)):
            raise ValueError("IBKR 外汇成交金额与货币对、汇率不符，请核对 Flex 报告。")
        postings = [
            data.Posting(CASH, amount.Amount(qty, ccy), None, amount.Amount(rate, quote), None, None),
            data.Posting(CASH, amount.Amount(-total, quote), None, None, None, None),
        ]
        if fee := meta.get("flex_ib_commission"):
            fee_ccy = meta["flex_fee_currency"]
            postings.extend([
                data.Posting(self.getFeeAccount(meta["account"]), amount.Amount(-fee, fee_ccy), None, None, None, None),
                data.Posting(CASH, amount.Amount(fee, fee_ccy), None, None, None, None),
            ])
        return entry._replace(narration=f"换汇 {ccy}", postings=postings)


# ── 期初批次（Open Positions × Trades 推导，杜绝手抄）──────────────

def account_for(symbol, root=DEFAULT_ROOT) -> str:
    """标的 → 持仓科目。与 `Importer.getAssetAccount` 同一形状。"""
    return f"{root}:{symbol}"


def _statement(source):
    """路径 / bytes / 已解析对象 → `Types.FlexStatement`。

    接受多种入参是为了让调用方**不必先落盘**：拉报文的脚本直接把
    `client.download()` 的 bytes 递进来即可，报文不必在磁盘上留副本。
    """
    if isinstance(source, upstream.Types.FlexStatement):
        flex_account((source,))
        return source
    if isinstance(source, upstream.Types.FlexQueryResponse):
        resp = source
    else:
        if isinstance(source, Path):
            source = source.read_bytes()
        elif isinstance(source, str):
            source = Path(source).read_bytes()
        resp = upstream.parser.parse(source)
    stmts = list(resp.FlexStatements or [])
    flex_account(stmts)
    return stmts[0]


def base_currency(stmt):
    """账户基础货币，从 CashReport 推断；推不出返回 None。

    Flex 报文没有一个「基础货币」字段。CashReport 里有一行
    `currency="BASE_SUMMARY"`，它的 endingCash 就是基础货币口径的合计——
    再在币种明细行里找 endingCash 与之相等的那一行，其 currency 即基础货币。
    多币种账户里恰好等额是理论上可能的，故只在**唯一**匹配时返回。
    """
    rows = list(getattr(stmt, "CashReport", None) or [])
    base = next((r for r in rows if r.currency == "BASE_SUMMARY"), None)
    if base is None or base.endingCash is None:
        return None
    hits = [r.currency for r in rows
            if r.currency != "BASE_SUMMARY" and r.endingCash == base.endingCash]
    return hits[0] if len(hits) == 1 else None


def _ledger_start_or(start):
    if start is None:
        return _ledger_start()
    if isinstance(start, str):

        return (date.fromisoformat(start + "-01") if len(start) == 7
                else date.fromisoformat(start))
    return start


def opening_lots_from_flex(source, start=None, root=DEFAULT_ROOT,
                           base_ccy=None) -> list:
    ""



















    stmt = _statement(source)
    start = _ledger_start_or(start)
    base = base_ccy or base_currency(stmt) or None
    trades = [t for t in (stmt.Trades or [])
              if t.assetCategory != AssetClass.CASH and t.symbol]
    out = []
    for p in sorted(stmt.OpenPositions or [], key=lambda p: p.symbol):
        if p.position is None or p.position == 0:
            continue
        same = [t for t in trades
                if t.symbol == p.symbol and t.assetCategory == p.assetCategory]
        pre = sorted((t for t in same if t.tradeDate < start),
                     key=lambda t: (t.tradeDate, t.tradeID or ""))
        post = [t for t in same if t.tradeDate >= start]

        # 期初数量 = 现持仓 − 开账日及以后的成交净量
        post_qty = sum((t.quantity for t in post), Decimal("0"))
        qty = p.position - post_qty
        # 期初成本 = 开账日之前的逐笔 cost（券商 netCash，含佣金）
        pre_qty = sum((t.quantity for t in pre), Decimal("0"))
        cost_src = sum((t.cost for t in pre), Decimal("0"))
        cost_base = sum((t.cost * t.fxRateToBase for t in pre), Decimal("0"))

        # 双向对账：①逐笔推出的数量 == 现持仓倒推的数量
        #           ②券商 costBasisMoney 扣掉期后成交 == 逐笔推出的成本
        gaps = []
        if abs(pre_qty - qty) > QTY_EPS:
            gaps.append(
                f"期前成交合计 {pre_qty} ≠ 现持仓 {p.position} 减期后成交 "
                f"{post_qty} 得 {qty}（差 {pre_qty - qty}）：取得可能早于报文窗口")
        if p.costBasisMoney is not None:
            expect = p.costBasisMoney - sum((t.cost for t in post), Decimal("0"))
            if abs(expect - cost_src) > COST_EPS:
                gaps.append(
                    f"券商成本基础倒推 {expect} {p.currency} ≠ 逐笔成交合计 "
                    f"{cost_src} {p.currency}（差 {expect - cost_src}）")
        if qty <= 0:
            gaps.append(f"期初数量推为 {qty}，非正数不建仓")

        unit_src = ((cost_src / pre_qty).quantize(UNIT_COST_EXP)
                    if pre_qty else None)
        unit_base = ((cost_base / pre_qty).quantize(UNIT_COST_EXP)
                     if pre_qty else None)
        out.append({
            "symbol": p.symbol,
            "account": account_for(p.symbol, root),
            "qty": qty,
            "unit_cost": unit_base,
            "cost": (qty * unit_base).quantize(COST_EXP) if unit_base else None,
            "ccy": base or p.currency,
            "unit_cost_src": unit_src,
            "cost_src": cost_src.quantize(UNIT_COST_EXP) if pre_qty else None,
            "src_ccy": p.currency,
            "as_of": start - timedelta(days=1),
            "report_date": p.reportDate,
            "reconciled": not gaps,
            "gap": "；".join(gaps) or None,
            "trades": [{"date": t.tradeDate, "qty": t.quantity,
                        "price": t.tradePrice, "commission": t.ibCommission,
                        "cost": t.cost, "fx_to_base": t.fxRateToBase,
                        "trade_id": t.tradeID} for t in pre],
        })
    return out


def to_yaml_safe(lots) -> list:
    """Decimal → str、date → ISO 串。`yaml.safe_dump` 能直接吃。

    与 `importers/za_invest.to_yaml_safe` 同一约定，多一层：`trades` 是
    嵌套 dict 列表，逐层转换。
    """
    def conv(v):
        if isinstance(v, Decimal):
            return str(v)
        if isinstance(v, date):
            return v.isoformat()
        if isinstance(v, dict):
            return {k: conv(x) for k, x in v.items()}
        if isinstance(v, list):
            return [conv(x) for x in v]
        return v

    return [{k: conv(v) for k, v in r.items()} for r in lots]


def opening_bean(source, on=None, start=None, root=DEFAULT_ROOT,
                 equity="Equity:Opening-Balances", narration=None,
                 comment=True) -> str:
    """期初建仓分录的 .bean 文本（**机器产出，杜绝手抄**）。

    `on` 缺省 = 开账日前一天，与账本里其余期初分录同一天落地。
    对不上账（`reconciled=False`）的标的**不写进分录**——宁可缺一行让
    bean-check 的余额断言当场炸，也不写一个猜出来的成本；缺口以注释形式
    留在文本里，调用方看得见。
    """
    lots = opening_lots_from_flex(source, start=start, root=root)
    if not lots:
        return ""
    day = on or lots[0]["as_of"]
    if isinstance(day, str):
        day = date.fromisoformat(day)
    ok = [r for r in lots if r["reconciled"]]
    bad = [r for r in lots if not r["reconciled"]]
    lines = []
    if comment:
        rd = next((r["report_date"] for r in lots if r["report_date"]), None)
        rd = rd.isoformat() if hasattr(rd, "isoformat") else rd
        lines.append("; 本段由 importers/ibkr_wrapped.opening_bean() 产出，未经手抄")
        lines.append(f"; 来源 = IBKR Flex OpenPositions（reportDate {rd}）扣减"
                     f"开账日及以后的 Trades；成本 = 开账日之前逐笔成交的")
        lines.append(";        netCash（含佣金）× 该笔 fxRateToBase")
        for r in ok:
            detail = "，".join(
                f"{t['date']} {t['qty']}@{t['price']} {r['src_ccy']}"
                f"（佣金 {t['commission']}，fx {t['fx_to_base']}）"
                for t in r["trades"])
            lines.append(f";   {r['symbol']}: {r['qty']} 股 = {detail}")
            lines.append(f";     → 单位成本 {r['unit_cost']} {r['ccy']}"
                         f"（原币 {r['unit_cost_src']} {r['src_ccy']}）")
        for r in bad:
            lines.append(f"; !! {r['symbol']} 未建仓——{r['gap']}")
    if not ok:
        return "\n".join(lines) + "\n" if lines else ""
    title = narration or "IBKR 期初建仓（成本 = Flex 逐笔成交 netCash，含佣金）"
    lines.append(f'{day.isoformat()} * "{title}"')
    for r in ok:
        lines.append(f"  {r['account']:<25} {r['qty']} {r['symbol']} "
                     f"{{{r['unit_cost']} {r['ccy']}}}")
    lines.append(f"  {equity}")
    return "\n".join(lines) + "\n"
