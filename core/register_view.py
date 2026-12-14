"""Fixed-asset and investment registers, holdings and funding-pool views."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from core.journal.core.data import Balance, Transaction

from core.domain import accounting_policy
from core import invest_view, report_model as rm
from core.contracts.period import month_last_day
from core.domain.market_prices import price_at, price_map
from core.number_codec import num


class RegisterUnavailable(ValueError):
    """An as-of item cannot be uniquely tied to real posted ledger facts."""


def fixed_asset_value(item, as_of, facts):
    document, changes = facts
    schedule = accounting_policy.depreciation_schedule(item, document, changes)
    return schedule, accounting_policy.accum_through(schedule, as_of)


@dataclass(frozen=True)
class Position:
    commodity: str
    units: Decimal
    cost: Decimal
    cost_currency: str
    price: Decimal
    market: Decimal
    market_currency: str
    market_rate: Decimal
    market_cny: Decimal
    cost_cny: Decimal
    lot_cost: Decimal | None
    lot_difference: Decimal | None


@dataclass(frozen=True)
class PositionGroup:
    account: str
    label: str
    adjustment_account: str
    adjustment: Decimal
    shared: bool
    positions: tuple[Position, ...]

    @property
    def holding_adjustment(self) -> Decimal | None:
        return None if self.shared else self.adjustment


@dataclass(frozen=True)
class SharedAdjustment:
    account: str
    label: str
    currency: str
    amount: Decimal


def estimated_positions(entries, names, as_of, rates, currencies, definitions, cost_method):
    prices = price_map(entries)
    lot_costs = invest_view.lot_costs(
        entries, as_of + timedelta(days=1), cost_method, currencies=currencies,
    )
    owners = Counter(destination for _, destination in definitions.values())
    booked = {}
    for account, (quote, adjustment_account) in definitions.items():
        label = names.get(account, ("", ""))[1] or account
        # Reuse the same physical balance even when another holding uses it.
        destination = None if adjustment_account in booked else adjustment_account
        positions, adjustment = invest_view.unit_cost_positions(entries, as_of, account, destination)
        booked.setdefault(adjustment_account, adjustment)
        rows = []
        for commodity, units, cost, cost_currency in positions:
            if commodity in currencies:
                price, market, market_currency = Decimal("1"), units, commodity
            else:
                price = price_at(prices, commodity, quote, as_of) or Decimal("0")
                market, market_currency = units * price, quote
            rate = rates[market_currency]
            lot_cost = lot_costs.get((account, commodity))
            rows.append(Position(
                commodity, units, cost, cost_currency, price, market, market_currency,
                rate, market * rate, cost * rates[cost_currency], lot_cost,
                lot_cost - cost if lot_cost is not None else None,
            ))
        yield PositionGroup(account, label, adjustment_account, booked[adjustment_account],
                            owners[adjustment_account] > 1, tuple(rows))


def position_register(entries, names, as_of, rates, currencies, definitions, cost_method):
    """Collect shared FV adjustments by ledger account, even without ending holdings."""
    groups = tuple(estimated_positions(entries, names, as_of, rates, currencies, definitions, cost_method))
    shared = {}
    for group in groups:
        account = group.adjustment_account
        if group.shared and account not in shared:
            # Unit-cost fair-value adjustments are booked in CNY by the ledger engine.
            shared[account] = SharedAdjustment(account, names.get(account, ("", ""))[1] or account,
                                               accounting_policy.base_of(currencies), group.adjustment)
    return groups, tuple(shared.values())


def snapshot_positions(entries, names, as_of, accounts, *, balance_before=None):
    for account in accounts:
        label = names.get(account, ("", ""))[1] or account
        book = defaultdict(Decimal)
        for entry in entries:
            if isinstance(entry, Transaction) and entry.date <= as_of:
                for posting in entry.postings:
                    if posting.account == account:
                        book[posting.units.currency] += posting.units.number
        dates = [entry.date for entry in entries
                 if isinstance(entry, Balance) and entry.account == account
                 and (balance_before is None or entry.date < balance_before)]
        latest = max(dates).isoformat() if dates else "—"
        for currency, value in sorted(book.items()):
            if value:
                yield label, currency, value, latest


def build_registers(root, entries, cn, month, rates, *, last_closed, files, cutoff=None):
    """Compatibility tuple for existing register clients."""
    data = registers_payload(root, entries, cn, month, rates, last_closed=last_closed, files=files, cutoff=cutoff)
    return data["fixed"], data["unit"], data["snap"]


def registers_payload(root, entries, cn, month, rates, *, last_closed, files, cutoff=None):
    ""

















    root = Path(root)
    me = cutoff-timedelta(days=1) if cutoff is not None else month_last_day(month)
    closed = last_closed
    fixed_asof = month_last_day(min(month, closed or month))
    if cutoff is not None:fixed_asof=min(fixed_asof,me)
    items = files.ledger_assets(root) if cutoff is not None else files.register_assets(root)
    allocation=None
    if cutoff is not None and items:
        from core.period_balances import _allocation
        visible=[it for it in items if str(it['date'])<=me.isoformat()]
        fixed_accounts={a:l1 for a,(l1,_) in cn.items() if l1 in ('固定资产','累计折旧')}
        allocation,leftovers=_allocation(root,[e for e in entries if e.date<cutoff],fixed_accounts,visible,schedule_for=files.asset_schedule,base=accounting_policy.base_of(rates))
        if (any(any(rm.cost_ccy_num(p)[1] for _,p in values) for values in leftovers.values())
                or any(not any(allocation[it['id']].get(a) for a,l1 in fixed_accounts.items() if l1=='固定资产') for it in visible)):
            raise RegisterUnavailable('固定资产逐件金额缺少唯一的实际入账依据')
    facts = files.policy_files.pair(root)
    fixed = []
    for it in items:
        if cutoff is not None and str(it['date'])>me.isoformat():continue





        sched, acc = fixed_asset_value(it, fixed_asof, facts)
        cost, accum = sched["cost"], acc["accum"]
        monthly,life=sched['monthly'],sched['life_months']
        if allocation is not None:
            actual=allocation[it['id']]
            accumulated=[(t,p) for a,values in actual.items() if cn.get(a,('',''))[0]=='累计折旧' for t,p in values]
            accum=-sum((rm.cost_ccy_num(p)[1] for _,p in accumulated),Decimal(0))
            acc={**acc,'k':len({t.date for t,_ in accumulated})}
            segment=accounting_policy.current_segment(sched,me.strftime('%Y-%m'))
            if segment:monthly,life=segment['monthly'],segment['life_months']
        fixed.append({"name": sched["name"], "date": sched["bought"].isoformat(),
                      "cost": num(cost), "ccy": sched["ccy"],
                      "life": life,
                      "monthly": num(monthly), "k": acc["k"],
                      "accum": num(accum), "net": num(cost - accum)})
    # 加密计量方式读**当前工作区**的政策（每请求现读，不用 fair_value 的
    # 模块常量——那是进程启动时按缺省工作区读死的，坑 23 同族问题）
    pol, changes = facts
    crypto_cost = accounting_policy.crypto_measurement(pol) == "cost"
    # 批次法成本勾稽列：按报告月有效的成本法（fair_value.cost_method）
    # 重放事件流。与账面成本的差异是「数据源结转 vs 政策成本法」的口径差，
    # 不是错误——只列示，不影响三大表，也不进任何盈亏口算（split_holdings
    # 一个字节不动）。
    cost_method = accounting_policy.cost_method(accounting_policy.effective(month, pol, changes))
    # 列报币种表同理按当前工作区现读（坑 47 同族，待办 13①）。
    # 变量名避开下面循环体内已占用的局部名 `cc`（cost_ccy 缩写）。
    cc_list = accounting_policy.currencies(pol)
    unit_rows = []
    groups, shared = position_register(entries, cn, me, rates, cc_list,
                                       accounting_policy.unit_cost(pol, entries, through=me), cost_method)
    for group in groups:
        adjustment = group.holding_adjustment
        measured = ("cost" if crypto_cost and group.account.startswith("Assets:Intangible")
                    else "fair")
        for item in group.positions:
            cost_cny = num(item.cost_cny)
            row = {"src": group.label, "account_id": group.account, "cmdty": item.commodity, "qty": str(item.units),
                   "cost": num(item.cost), "cost_ccy": item.cost_currency,
                   "px": num(item.price, 4), "mkt": num(item.market), "mkt_ccy": item.market_currency,
                   "mkt_cny": num(item.market_cny), "cost_cny": cost_cny,
                   "adj": num(adjustment) if adjustment is not None else None, "measured": measured,
                   "cost_method": cost_method,
                   "lot_cost": num(item.lot_cost) if item.lot_cost is not None else None,
                   "lot_diff": num(item.lot_difference) if item.lot_difference is not None else None}
            if measured == "cost":
                row.update({"px": None, "mkt": None, "mkt_ccy": None, "mkt_cny": cost_cny})
            unit_rows.append(row)
    snap_rows = [{"name": name, "ccy": currency, "book": num(book),
                  "mkt_cny": num(book * rates[currency]), "recon": latest}
                 for name, currency, book, latest in snapshot_positions(
                     entries, cn, me, accounting_policy.snapshot(pol), balance_before=cutoff)]
    result = {"unit": unit_rows, "snap": snap_rows, "fixed": fixed}
    if shared:
        result["shared_adjustments"] = [
            {"account": row.account, "label": row.label, "currency": row.currency, "amount": num(row.amount)}
            for row in shared
        ]
    return result


def split_holdings(unit_rows, snap_rows, currencies):
    """行情类（有成本与现价）/ 快照类（无盈亏口径）/ 微额（市值<1 CNY）。
    成本法计量的行没有市值与盈亏口径：mkt 即账面成本，pnl/ret 为 None。"""
    market, dust = [], []
    for r in unit_rows:
        name = f"{r['cmdty']} 现金" if r["cmdty"] in currencies else r["cmdty"]
        if r.get("measured") == "cost":
            row = {"name": name, "src": r["src"], "qty": r["qty"],
                   "mkt": r["mkt_cny"], "pnl": None, "ret": None,
                   "measured": "cost"}
        else:
            pnl = round(r["mkt_cny"] - r["cost_cny"], 2)
            row = {"name": name, "src": r["src"], "qty": r["qty"],
                   "mkt": r["mkt_cny"], "pnl": pnl,
                   "ret": round(pnl / r["cost_cny"] * 100, 2)
                   if r["cost_cny"] else None,
                   "measured": "fair"}
        if r.get("account_id"):
            row["account_id"] = r["account_id"]
        (market if abs(r["mkt_cny"]) >= 1 else dust).append(row)
    snap = [{"name": r["name"], "ccy": r["ccy"], "mkt": r["mkt_cny"],
             "recon": r["recon"]} for r in snap_rows]
    total = sum(r["mkt"] for r in market + dust) + sum(r["mkt"] for r in snap)
    for r in market + snap:
        r["share"] = round(r["mkt"] / total * 100, 1) if total else 0
    market.sort(key=lambda r: -r["mkt"])
    snap.sort(key=lambda r: -r["mkt"])
    return {"market": market, "snapshot": snap,
            "dust_n": len(dust), "dust_v": round(sum(r["mkt"] for r in dust), 2),
            "total": round(total, 2),
            "pnl": round(sum(r["pnl"] for r in market + dust
                             if r["pnl"] is not None), 2),
            "cost_measured_n": sum(1 for r in market
                                   if r.get("measured") == "cost")}


_POOL_COLORS = {
    "货币资金": "cat-2", "交易性金融资产": "cat-1", "其他应收款": "cat-3",
    "预付账款": "cat-5", "固定资产": "forest", "无形资产": "cat-4",
}


def build_pools(bs, unit_rows):
    """Use the balance sheet's full scope and account membership, including small positions."""
    gains = defaultdict(Decimal)
    for item in unit_rows:
        if item.get("account_id") and item.get("measured") == "fair":
            gains[item["account_id"]] += Decimal(str(item["mkt_cny"])) - Decimal(str(item["cost_cny"]))
    pools = []
    for group in bs.assets:
        if not group.cny:
            continue
        accounts = {account for row in group.rows for account in (row.source_accounts or (row.account,))}
        valued = accounts.intersection(gains)
        pools.append({
            "name": group.name, "color": _POOL_COLORS.get(group.name, "cat-6"),
            "v": num(group.cny),
            "pnl": num(sum(gains[account] for account in valued)) if valued else None,
            "share": num(group.cny * 100 / bs.assets_cny, 1) if bs.assets_cny > 0 else None,
        })
    return pools
