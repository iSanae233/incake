""



























from core.contracts.importer_versions import IMPORTER_VERSIONS

VERSION = IMPORTER_VERSIONS["kraken"]










from collections import defaultdict

from functools import cache
import sys
import time
from datetime import date as _date, datetime, timezone
from pathlib import Path

import requests
import yaml
from core.journal.core import amount, data
from core.journal.core.number import D
from importers.ingestion import Importer as BeangulpImporter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.adapters.import_policy_files import document as read_policy  # noqa: E402
from core.domain.accounting_policy import cost_method, setting  # noqa: E402
from core.secretbox import read_secret_file  # noqa: E402
from core.online_fetch import SourceError, json_request  # noqa: E402
from importers import BALANCE_API_SNAPSHOT, BALANCE_BASIS_META  # noqa: E402

from importers.kraken_protocol import API, sign as _sign
# 资产名先去掉 .S/.F/.B/.M 等质押/Earn 后缀再映射（ETH2.S → ETH2 → ETH）
ASSET_MAP = {"XXBT": "BTC", "XBT": "BTC", "BTC": "BTC",
             "XETH": "ETH", "ETH": "ETH", "ETH2": "ETH",
             "ZEUR": "EUR", "EUR": "EUR", "ZUSD": "USD", "USD": "USD",
             "BABY": "BABY"}
FIAT = {"EUR", "USD"}
NON_MONETARY_ASSETS = frozenset({'KFEE'})  # explicit exchange fee credits
REVIEW_ACCOUNT = "Income:Uncategorized"
# Default accounts for standalone callers without a ledger-specific policy.
FEES_ACCOUNT = "Expenses:Invest:Fees"
STAKING_ACCOUNT = "Income:Invest:Staking"
STAKING_TYPES = frozenset(("staking", "reward", "earn"))
#: 期初建仓文本的缺省持仓科目（同 config/channels.yaml 的 kraken 科目）
CRYPTO_ACCOUNT = "Assets:Intangible:Kraken"
QUANT = D("0.00000001")
DUST = D("0.000001")


def _private(path, key, secret, **params):
    def prepare():
        payload = {"nonce": str(time.time_ns()), **params}
        return {"data": payload, "headers": {
            "API-Key": key, "API-Sign": _sign(path, payload, secret)}}
    phase = {"Ledgers": "流水分页", "Balance": "现货余额", "Allocations": "Earn 持仓",
             "TradesHistory": "成交分页"}.get(path.rsplit('/',1)[-1], "原始资料")
    body = json_request('post', API + path, channel='Kraken', phase=phase,
                        prepare=prepare, client=requests)
    if (not isinstance(body, dict) or not isinstance(body.get('error'), list)
            or 'result' not in body):
        raise SourceError('Kraken', phase, 'protocol')
    if body.get("error"):
        auth = any(str(e).startswith(('EAPI:Invalid key', 'EAPI:Invalid signature', 'EGeneral:Permission')) for e in body['error'])
        raise SourceError('Kraken', phase, 'authorization' if auth else 'incomplete')
    if not isinstance(body['result'], dict):
        raise SourceError('Kraken', phase, 'protocol')
    return body["result"]


def month_interval(filepath):
    """从 imports/<年-月>/ 目录名推导月窗口（UTC），同 Wise 惯例"""
    ym = Path(filepath).parent.name
    y, m = int(ym[:4]), int(ym[5:7])
    start = datetime(y, m, 1, tzinfo=timezone.utc)
    end = (datetime(y + 1, 1, 1, tzinfo=timezone.utc) if m == 12
           else datetime(y, m + 1, 1, tzinfo=timezone.utc))
    return start, end


def _sym(asset):
    return ASSET_MAP.get(asset.split(".")[0])


def eur_close(sym, day):
    ""





    from core.adapters.market_quotes import fetch_crypto_historical
    quotes = fetch_crypto_historical(day.isoformat(), symbols=(sym,))
    px = quotes.get((sym, 'EUR'))
    if px is None or not D(str(px)).is_finite() or D(str(px)) <= 0:
        raise SourceError('Kraken', f'{day} {sym}/EUR 收益定价')
    return D(str(px))


class Importer(BeangulpImporter):
    def __init__(self, config) -> None:
        self.config = config
        pol = config.get("_policy")
        if pol is None:
            pol = read_policy()
        self.fees_account = setting(pol, "crypto.staking.fee_account", FEES_ACCOUNT)
        self.staking_account = setting(pol, "crypto.staking.income_account", STAKING_ACCOUNT)
        self.staking_types = frozenset(setting(pol, "crypto.staking.ledger_types", STAKING_TYPES))

    def identify(self, filepath: str) -> bool:
        return Path(filepath).name == "kraken.yaml"

    def account(self, filepath: str) -> str:
        return self.config["importers"]["kraken"]["account"]

    def extract(self, filepath: str, existing=None):
        acct = self.account(filepath)
        creds = yaml.safe_load(read_secret_file(filepath)) or {}
        key, secret = creds.get("key"), creds.get("secret")
        if not key or not secret:
            raise SourceError('Kraken', '在线取数配置', 'authorization')
        start, end = month_interval(filepath)
        led, _n = _paged('/0/private/Ledgers', key, secret, 'ledger',
                         start=int(start.timestamp()), end=int(end.timestamp()))
        entries = self.ledger_entries(led, acct, filepath)
        bal = _private('/0/private/Balance', key, secret)
        earn = _private('/0/private/Earn/Allocations', key, secret)
        if (not isinstance(earn, dict) or not isinstance(earn.get('items'), list)
                or earn.get('cursor') or earn.get('next_cursor')):
            raise SourceError('Kraken', 'Earn 持仓', 'incomplete')
        totals = aggregate_balances(bal, earn['items'])
        entries += self.balance_entries(totals, acct, end.date(), filepath)
        print(f"[kraken] 流水 {len(led)} 条，"
              f"断言 {sum(1 for e in entries if isinstance(e, data.Balance))} 条",
              file=sys.stderr)
        return entries

    # ---- 可独立测试的纯函数 ----

    def ledger_entries(self, ledger, acct, filepath, price_fn=None):
        price_fn = price_fn or cache(eur_close)
        by_ref = {}
        for _lid, it in ledger.items():
            by_ref.setdefault(it["refid"], []).append(it)
        out = []
        staking = {}  # (到账日, 币种) → {gross, fee, refs}：同日同币种合并
        for ref, items in sorted(by_ref.items(),
                                 key=lambda kv: kv[1][0]["time"]):
            day = datetime.fromtimestamp(
                float(items[0]["time"]), tz=timezone.utc).date()
            typ = items[0]["type"]
            meta = data.new_metadata(filepath, 0)
            meta["serial"] = ref

            if typ == "trade" and len(items) == 2:
                legs = sorted(items, key=lambda i: D(i["amount"]))
                sell, buy = legs[0], legs[1]
                s_sym, b_sym = _sym(sell["asset"]), _sym(buy["asset"])
                s_amt, b_amt = D(sell["amount"]), D(buy["amount"])
                if s_sym in FIAT and b_sym and b_sym not in FIAT:
                    # 当期交易费费用化：币手续费按本次成交价折合法币，
                    # 持仓只取得净数量，余下对价作为该批总成本。
                    # 不先取得毛数量再做无成本减仓（会触发 ReductionError，
                    # 也可能误用旧批次成本）。原始毛量/币手续费保留作核对。
                    buy_fee = D(buy.get("fee", "0") or "0")
                    sell_fee = D(sell.get("fee", "0") or "0")
                    if (not all(n.is_finite() for n in
                                (s_amt, b_amt, buy_fee, sell_fee))
                            or s_amt >= 0 or b_amt <= 0
                            or buy_fee < 0 or sell_fee < 0 or buy_fee >= b_amt):
                        raise ValueError("Kraken 买入数量或手续费无效")
                    spend = -s_amt
                    if buy_fee:
                        fee_value = (spend * buy_fee / b_amt).quantize(QUANT)
                        meta["gross_units"] = amount.Amount(b_amt, b_sym)
                        meta["fee_units"] = amount.Amount(buy_fee, b_sym)
                        cost = data.CostSpec(
                            D(0), spend - fee_value, s_sym, None, None, None)
                    else:
                        fee_value = D(0)
                        cost = data.CostSpec(
                            spend / b_amt, None, s_sym, None, None, None)
                    postings = [data.Posting(
                        acct, amount.Amount(b_amt - buy_fee, b_sym), cost,
                        None, None, None)]
                    for leg, sym in ((sell, s_sym), (buy, b_sym)):
                        fee = D(leg.get("fee", "0") or "0")
                        net = D(leg["amount"]) - fee
                        if leg is buy:
                            continue  # 买入腿数量已含在持仓 posting
                        postings.append(data.Posting(
                            acct, amount.Amount(net, sym), None, None, None, None))
                        if fee:
                            postings.append(data.Posting(
                                self.fees_account, amount.Amount(fee, sym),
                                None, None, None, None))
                    if buy_fee:
                        postings.append(data.Posting(
                            self.fees_account, amount.Amount(fee_value, s_sym),
                            None, None, None, None))
                    out.append(data.Transaction(
                        meta=meta, date=day, flag="*", payee="Kraken",
                        narration=f"买入 {b_sym}", tags={"kraken"},
                        links=data.EMPTY_SET, postings=postings))
                    continue



            legs = []
            for it in items:
                sym = _sym(it["asset"])
                if sym is None:
                    if (it['asset'].split('.')[0] not in NON_MONETARY_ASSETS
                            and (D(it['amount']) or D(it.get('fee', '0') or '0'))):
                        raise SourceError('Kraken', '未支持的资产流水')
                    continue
                legs.append((sym, D(it["amount"]),
                             D(it.get("fee", "0") or "0")))
            if not legs:
                continue





















            if typ in HYBRID_TYPES:
                print(f"[kraken] {day} {typ} 现货↔Earn 所内自划转"
                      f"（同一科目内移动），跳过", file=sys.stderr)
                continue

            # 现货↔Earn 内部划转：映射后各币种净额为零 → 无经济实质，整组丢弃
            # （余额断言按 spot/earn 取较大值，两端本就已覆盖）
            if len(legs) > 1 and max(abs(a) for _s, a, _f in legs) > DUST:
                net_by_sym = defaultdict(D)
                for sym, amt, fee in legs:
                    net_by_sym[sym] += amt - fee
                if all(abs(v) <= DUST for v in net_by_sym.values()):
                    print(f"[kraken] {day} {typ} 现货↔Earn 内部划转"
                          f"（净额为零），跳过", file=sys.stderr)
                    continue

            # 质押/Earn 收益 → 按到账日公允价值入账（同日同币种合并）
            if typ in self.staking_types and all(a - f > 0 for _s, a, f in legs):
                for sym, amt, fee in legs:
                    b = staking.setdefault(
                        (day, sym), {"gross": D(0), "fee": D(0), "refs": []})
                    b["gross"] += amt
                    b["fee"] += fee
                    if ref not in b["refs"]:
                        b["refs"].append(ref)
                continue

            # 其余类型（卖出/出入金/转账…）→ 待复核
            postings = [
                data.Posting(acct, amount.Amount(amt - fee, sym),
                             None, None, None, None)
                for sym, amt, fee in legs
            ]
            postings.append(data.Posting(
                REVIEW_ACCOUNT, None, None, None, None, None))
            out.append(data.Transaction(
                meta=meta, date=day, flag="!", payee="Kraken",
                narration=f"{typ}（待复核：涉及成本结转/资金往来）",
                tags={"kraken", "confirmation-needed"},
                links=data.EMPTY_SET, postings=postings))

        out += self.staking_entries(staking, acct, filepath, price_fn)
        out.sort(key=lambda e: e.date)  # 稳定排序：合并后的质押凭证归位到当日
        return out

    def staking_entries(self, buckets, acct, filepath, price_fn):
        ""







        out = []
        for (day, sym) in sorted(buckets):
            b = buckets[(day, sym)]
            net = b["gross"] - b["fee"]
            if net <= 0:
                continue
            meta = data.new_metadata(filepath, 0)
            meta["serial"] = "+".join(b["refs"])

            if sym in FIAT:
                cost, fee_amt = None, amount.Amount(b["fee"], sym)
            else:
                px = price_fn(sym, day)
                if px is None or not D(px).is_finite() or D(px) <= 0:
                    raise SourceError('Kraken', f'{day} {sym}/EUR 收益定价')
                px = D(px).quantize(QUANT)
                cost = data.CostSpec(px, None, "EUR", None, None, None)
                fee_amt = amount.Amount((b["fee"] * px).quantize(QUANT), "EUR")

            postings = [data.Posting(acct, amount.Amount(net, sym),
                                     cost, None, None, None)]
            if fee_amt.number:
                postings.append(data.Posting(self.fees_account, fee_amt,
                                             None, None, None, None))
            postings.append(data.Posting(
                self.staking_account, None, None, None, None, None))
            out.append(data.Transaction(
                meta=meta, date=day, flag="*", payee="Kraken",
                narration=f"{sym} 质押收益", tags={"kraken", "staking"},
                links=data.EMPTY_SET, postings=postings))
        return out

    def balance_entries(self, totals, acct, day, filepath):
        ""







        out = []
        for sym, n in sorted(totals.items()):
            if not n:
                continue
            meta = data.new_metadata(
                filepath, 0, {BALANCE_BASIS_META: BALANCE_API_SNAPSHOT})
            out.append(data.Balance(
                meta, day, acct, amount.Amount(n, sym), None, None))
        return out


def aggregate_balances(spot, earn_items):
    ""





    dust = DUST
    spot_t, earn_t = defaultdict(D), defaultdict(D)
    if not isinstance(spot, dict) or not isinstance(earn_items, list):
        raise SourceError('Kraken', '现货／Earn 余额', 'protocol')
    for asset, v in spot.items():
        sym = _sym(asset)
        n = D(str(v))
        if not n.is_finite():
            raise SourceError('Kraken', '现货余额', 'protocol')
        if sym is None:
            if n and asset.split('.')[0] not in NON_MONETARY_ASSETS:
                raise SourceError('Kraken', '未支持的持仓币种')
            continue
        spot_t[sym] += n
    for it in earn_items:
        if (not isinstance(it, dict) or not isinstance(it.get('native_asset'), str)
                or not isinstance(it.get('amount_allocated'), dict)
                or not isinstance(it['amount_allocated'].get('total'), dict)
                or it['amount_allocated']['total'].get('native') is None):
            raise SourceError('Kraken', 'Earn 持仓', 'protocol')
        sym = _sym(it.get("native_asset", ""))
        n = D(str(it.get("amount_allocated", {}).get("total", {})
                 .get("native", "0")))
        if not n.is_finite():
            raise SourceError('Kraken', 'Earn 持仓', 'protocol')
        if sym is None:
            if n and it['native_asset'].split('.')[0] not in NON_MONETARY_ASSETS:
                raise SourceError('Kraken', '未支持的 Earn 持仓币种')
            continue
        earn_t[sym] += n
    totals = {}
    for sym in set(spot_t) | set(earn_t):
        s, e = spot_t.get(sym, D(0)), earn_t.get(sym, D(0))
        if min(s, e) > dust and abs(s - e) > dust:
            print(f"[kraken] {sym} 现货 {s} 与 Earn {e} 并存且不一致，"
                  f"取较大值，建议人工核对", file=sys.stderr)
        totals[sym] = max(s, e)
    return totals





















#: 现货↔质押/Earn 的内部划转：同币种移动，不改变成本基础
INTERNAL_TYPES = {"transfer"}
#: 混合 Earn 钱包的划入划出——名字里带 withdrawal，实为内部划转（坑 2）
HYBRID_TYPES = {"hybridearndeposit", "hybridearnwithdrawal",
                "earndeposit", "earnwithdrawal"}


def _paged(path, key, secret, result_key, page_sleep=1.0, **params):
    ""





    items, ofs, expected_count = {}, 0, None
    for _page_number in range(1000):
        body = _private(path, key, secret, ofs=ofs, **params)
        if (not isinstance(body, dict) or not isinstance(body.get(result_key), dict)
                or type(body.get('count')) is not int or body['count'] < 0):
            raise SourceError('Kraken', '流水／成交分页', 'protocol')
        page = body[result_key]
        count = body['count']
        if expected_count is not None and expected_count != count:
            raise SourceError('Kraken', '流水／成交分页')
        expected_count = count
        before = len(items)
        items.update(page)
        if len(items) == count:
            return items, count
        if not page or len(items) <= before or len(items) > count:
            raise SourceError('Kraken', '流水／成交分页')
        ofs += len(page)
        if page_sleep:
            time.sleep(page_sleep)
    raise SourceError('Kraken', '流水／成交分页')


def all_ledgers(key, secret, **params):
    """全部账户流水（开户至今）。返回 `{ledger_id: row}`。"""
    items, _count = _paged("/0/private/Ledgers", key, secret, "ledger",
                           start=0, **params)
    return items


def trades_history(key, secret, **params):
    ""






    items, _count = _paged("/0/private/TradesHistory", key, secret, "trades",
                           start=0, **params)
    return items


def _ledger_groups(ledger):
    ""





    by_ref = {}
    for row in ledger.values():
        by_ref.setdefault(row["refid"], []).append(row)
    out = []
    for ref, items in by_ref.items():
        items.sort(key=lambda r: float(r["time"]))
        first = items[0]
        day = datetime.fromtimestamp(float(first["time"]),
                                     tz=timezone.utc).date()
        legs = []
        for it in items:
            amt = D(str(it["amount"]))
            fee = D(str(it.get("fee", "0") or "0"))
            legs.append({"sym": _sym(it["asset"]), "asset": it["asset"],
                         "amount": amt, "fee": fee, "net": amt - fee})
        out.append({"ref": ref, "day": day, "type": first["type"],
                    "subtype": first.get("subtype", ""), "legs": legs,
                    "time": float(first["time"])})
    out.sort(key=lambda g: (g["time"], g["ref"]))
    return out


def derive_lots(ledger, as_of=None, price_fn=None, method=None,
                fiat="EUR", cost_exp=None) -> dict:
    ""




















    from core import lots as lots_mod

    price_fn = price_fn or cache(eur_close)
    pol = read_policy()
    staking_types = set(setting(pol, "crypto.staking.ledger_types", STAKING_TYPES))
    if method is None:
        method = cost_method(pol)
    events, gaps, acq_log = {}, [], []

    def add(sym, ev):
        events.setdefault(sym, []).append(ev)

    for g in _ledger_groups(ledger):
        day, typ, legs = g["day"], g["type"], g["legs"]
        if as_of and day > as_of:
            continue
        known = [l for l in legs if l["sym"]]
        for l in legs:
            if not l["sym"] and l["amount"]:
                gaps.append({"sym": l["asset"], "kind": "未映射资产",
                             "detail": f"{day} {typ} {l['amount']}",
                             "qty": l["amount"]})
        if not known:
            continue

        # ① 现货↔质押/Earn 内部划转：映射后各币种净额为零 → 同币种移动
        if typ in INTERNAL_TYPES:
            net = {}
            for l in known:
                net[l["sym"]] = net.get(l["sym"], D(0)) + l["net"]
            if all(abs(v) <= DUST for v in net.values()):
                continue
        # ② 混合 Earn 钱包划入划出：名为 withdrawal，实为内部划转（坑 2）
        if typ in HYBRID_TYPES:
            continue

        # ③ 法币买入加密：法币腿出、加密腿进
        if typ == "trade" and len(known) == 2:
            legs_sorted = sorted(known, key=lambda l: l["amount"])
            sell, buy = legs_sorted[0], legs_sorted[1]
            if (sell["sym"] in FIAT and buy["sym"] not in FIAT
                    and buy["net"] > 0):





                spend = -sell["amount"]
                unit = (spend / buy["net"]).quantize(QUANT)
                add(buy["sym"], lots_mod.acquire(day, buy["net"], unit,
                                                 sell["sym"], ref=g["ref"]))
                acq_log.append({"day": day, "sym": buy["sym"], "kind": "买入",
                                "qty": buy["net"], "unit_cost": unit,
                                "ccy": sell["sym"], "ref": g["ref"]})
                continue
            if (buy["sym"] in FIAT and sell["sym"] not in FIAT
                    and sell["net"] < 0):
                add(sell["sym"], lots_mod.dispose(
                    day, -sell["net"], proceeds=buy["net"],
                    proceeds_ccy=buy["sym"], ref=g["ref"]))
                continue

        # ④ 质押/Earn 收益：按到账日公允价值确认成本（毛额列报，净额入持仓）
        if typ in staking_types and all(l["net"] > 0 for l in known):
            for l in known:
                if l["sym"] in FIAT:
                    continue
                px = price_fn(l["sym"], day)
                if px is None:
                    gaps.append({"sym": l["sym"], "kind": "缺报价",
                                 "detail": f"{day} 质押收益取不到 {l['sym']}/"
                                           f"{fiat} 报价，成本无法认定",
                                 "qty": l["net"]})
                    continue
                unit = D(str(px)).quantize(QUANT)
                add(l["sym"], lots_mod.acquire(day, l["net"], unit, fiat,
                                               ref=g["ref"]))
                acq_log.append({"day": day, "sym": l["sym"], "kind": "质押收益",
                                "qty": l["net"], "unit_cost": unit,
                                "ccy": fiat, "ref": g["ref"]})
            continue

        # ⑤ 其余（充值/提币/兑换…）：加密腿一律进缺口，绝不当零成本吞掉
        for l in known:
            if l["sym"] in FIAT or not l["net"]:
                continue
            gaps.append({
                "sym": l["sym"], "kind": f"未覆盖流水（{typ}）",
                "detail": f"{day} {typ} {l['asset']} {l['net']}"
                          f"：无对价或对价不可知，成本无法推导",
                "qty": l["net"]})

    symbols = {}
    for sym, evs in sorted(events.items()):
        try:
            book = lots_mod.run(evs, method=method,
                                cost_exp=cost_exp or QUANT)
        except lots_mod.LotError as exc:
            gaps.append({"sym": sym, "kind": "批次引擎拒收",
                         "detail": str(exc), "qty": None})
            continue
        qty, cost = book["ending_qty"], book["ending_cost"]
        symbols[sym] = {
            "qty": qty, "cost": cost, "ccy": book["cost_ccy"],
            "unit_cost": (cost / qty).quantize(QUANT) if qty else None,
            "lots": book["lots"], "disposals": book["disposals"],
            "acquisitions": [a for a in acq_log if a["sym"] == sym],
        }
    return {"as_of": as_of, "method": method, "symbols": symbols,
            "gaps": gaps, "events": acq_log}


def opening_bean(derived, account=CRYPTO_ACCOUNT, on=None, residual=None,
                 fiat_balances=None, equity="Equity:Opening-Balances",
                 narration=None, comment=True) -> str:
    """`derive_lots()` 的结果 → 期初建仓分录文本（**机器产出，杜绝手抄**）。

    `derived`        `derive_lots()` 的返回值
    `on`             分录日期，缺省 `derived["as_of"]`
    `residual`       `{币种: (数量, 单位成本, 说明)}`——推不出取得成本的那部分
                     （如混合 Earn 未定日奖励），**单起一行**按视同成本入账。
                     不许把它摊进可推导的批次里去稀释单价：那样账面上看不出
                     哪部分是推出来的、哪部分是认定的。
    `fiat_balances`  `{币种: 数量}`，法币余额按面值入账（无所谓成本法）

    `derived["gaps"]` 一律进注释——推不出来这件事必须留在账本上看得见。
    """
    day = on or derived.get("as_of")
    if isinstance(day, str):
        day = _date.fromisoformat(day)
    residual = residual or {}
    fiat_balances = fiat_balances or {}
    lines = []
    if comment:
        lines.append("; 本段由 importers/kraken.opening_bean() 产出，未经手抄")
        lines.append(f"; 来源 = Kraken /0/private/Ledgers 全量流水（开户至今，"
                     f"ofs 分页拉齐）按 {derived.get('method')} 成本法推导")
        for sym, r in derived["symbols"].items():
            n_buy = sum(1 for a in r["acquisitions"] if a["kind"] == "买入")
            n_rew = sum(1 for a in r["acquisitions"] if a["kind"] == "质押收益")
            lines.append(f";   {sym}: {r['qty']} = 现货买入 {n_buy} 笔 + "
                         f"质押/Earn 收益 {n_rew} 笔（按到账日公允价值计价）"
                         f"，成本 {r['cost']} {r['ccy']}")
        for sym, (qty, unit, why) in residual.items():
            lines.append(f";   {sym} 另有 {qty} 推不出取得成本，"
                         f"按视同成本 {unit} 入账——{why}")
        for g in derived.get("gaps") or []:
            lines.append(f"; !! 缺口[{g['kind']}] {g['sym']}：{g['detail']}")
    title = narration or "加密资产期初建仓（成本 = Kraken 全量流水推导的实际取得成本）"
    lines.append(f'{day.isoformat()} * "{title}"')
    for sym, r in derived["symbols"].items():
        lines.append(f"  {account:<26} {r['qty']} {sym} "
                     f"{{{r['unit_cost']} {r['ccy']}}}")
        if sym in residual:
            qty, unit, why = residual[sym]
            lines.append(f"  {account:<26} {qty} {sym} {{{unit}}}"
                         f"   ; {why}")
    for ccy, qty in fiat_balances.items():
        lines.append(f"  {account:<26} {qty} {ccy}")
    lines.append(f"  {equity}")
    return "\n".join(lines) + "\n"
