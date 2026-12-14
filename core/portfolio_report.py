"""Single-period and comparative investment projections over supplied accounting facts."""
from core.domain.accounting_policy import base_of
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from functools import cache

from core.journal.core.data import Balance

from core import chart_semantic, invest_view, report_model as rm
from core.chart_geometry import dual_linechart
from core.contracts.errors import IncompleteReporting
from core.contracts.period import month_last_day
from core.domain import accounting_policy
from core.domain.market_prices import (
    benchmark_returns, dated_price_at, exchange_paths, month_end_fx_floor,
    month_end_rates, price_map, valuation_price_floor,
)
from core.number_codec import num
from core.reporting_integrity import ensure as ensure_reporting, inspect as inspect_reporting


@dataclass(frozen=True)
class PortfolioOptions:
    unit_cost: dict
    snapshot_accounts: dict
    cost_method: str
    benchmark: str | None
    snapshot_window_days: int

    @classmethod
    def from_policy(cls, policy, month, changes):
        effective = accounting_policy.effective(month, policy, changes)
        return cls(accounting_policy.unit_cost(policy), accounting_policy.snapshot(policy),
                   accounting_policy.cost_method(effective),
                   accounting_policy.scheduled_setting("invest.benchmark", month, policy, changes) or None,
                   accounting_policy.setting(policy, "fair_value.snapshot_window_days", 5))


    def unit_cost_on(self, entries, day):
        return accounting_policy.unit_cost({'fair_value': {'unit_cost': self.unit_cost}}, entries, through=day)


def _snapshot_index(entries):
    snapshots = defaultdict(list)
    for entry in entries:
        if isinstance(entry, Balance):
            snapshots[entry.account, entry.amount.currency].append((entry.date, entry.amount.number))
    for observations in snapshots.values():
        observations.sort()
    return snapshots


def _facts_reader(entries, options):
    @cache
    def read(cutoff, fiat):
        return invest_view._holding_facts(entries, cutoff, options.cost_method, fiat, options.snapshot_accounts)

    return read


def _returns(entries, prices, month_rates, months, options, charts, *, coverage=None, excluded=(), facts_at=None):
    mr = invest_view.monthly_returns(entries, prices, month_rates, months,
                                     options.cost_method,
                                     unit_cost_map=options.unit_cost,
                                     balance_accounts=options.snapshot_accounts, _facts_at=facts_at,
                                     **(coverage or {})) \
        if months else {"months": [], "twr": None}
    benchmark = found = None
    sym = options.benchmark
    if sym and mr["months"]:
        found = benchmark_returns(prices, sym, mr["months"], require_recent=coverage is not None)
        if found is not None:
            benchmark = {
                "symbol": sym,
                "months": [{
                    "month": row["month"],
                    "r": num(row["r"] * 100) if row["r"] is not None else None,
                } for row in found["rows"]],
                "twr": num(found["twr"] * 100) if found["twr"] is not None else None,
            }

    def encode(raw, *, label="组合收益率"):
        port_rows = [{"month": row["month"], "r": num(row["r"] * 100) if row["r"] is not None else None,
                      "note": row["note"]} for row in raw["months"]]
        chart = (chart_semantic.returns(charts, raw["months"], found, portfolio_label=label) if charts else
                 dual_linechart([(row["month"][2:], row["r"]) for row in port_rows],
                                [(row["month"][2:], row["r"]) for row in benchmark["months"]]
                                if benchmark else []))
        return dict(months=port_rows, twr=num(raw["twr"] * 100) if raw["twr"] is not None else None, chart=chart)

    result = encode(mr)
    alternate = mr.get('comparable')
    if alternate and any(row['r'] is not None for row in alternate['months']):
        result['comparable'] = {**encode(alternate, label="可比范围收益率"), 'excluded': excluded}
    return result, benchmark


def _realized_fields(row, exact, known=None):
    fields = {'realized_cumulative': num(exact) if exact is not None else None}
    if known is not None:
        fields['known_realized_cumulative'] = num(known)
    if row.get('realized_issues'):
        fields['realized_issues'] = [
            {**issue, 'transaction_cash': [(account, currency, str(amount))
                                          for account, currency, amount in issue['transaction_cash']]}
            for issue in row['realized_issues']
        ]
    return fields


def _realized_at(facts, rates, fx_issue):
    """Convert and sum verified native row and group amounts, without replaying lots."""
    known = Decimal(0)
    complete, has_known = True, False
    fields = []

    def add(value, currency):
        nonlocal known, complete, has_known
        if value and fx_issue(currency):
            complete = False
            return
        known += value * rates[currency] if value else Decimal(0)
        has_known = True

    for row in facts.rows:
        subtotal = row['realized_cumulative']
        exact = row.get('realized_cumulative_exact', subtotal)


        known_row = subtotal if exact is None else exact
        if known_row or (facts.group_realized and (row['account'], row['symbol']) in facts.disposed):
            add(known_row, row['cost_ccy'])
            fields.append(_realized_fields(row, exact, known=known_row if exact is None else None))
        else:
            fields.append(_realized_fields(row, exact))
    for group in facts.group_realized:
        if group is None:
            complete = False
        else:
            currency, amount = group
            add(amount, currency)
    return fields, {
        'realized': num(known) if complete else None,
        **({'known_realized': num(known) if has_known else None} if not complete else {}),
    }


def at_cutoff(entries, cutoff, months, options, currencies, rates, charts=None, *,
              period=None, today=None, issued_inputs=None):
    if not period:
        ensure_reporting(entries, currencies, cutoff, rates)
    cn = rm.cn_map(entries)
    prices = price_map(entries)
    month_rates = month_end_rates(entries, currencies)
    facts_at = _facts_reader(entries, options)
    valuation = None
    if period:
        periods = [period if month == period["m"] else {"m": month}
                   for month in sorted(set(months) | {period["m"]})]
        valuation = _in_range(entries, periods, options, currencies, today, charts, facts_at, issued_inputs)
    by_position = {(row['kind'], row['account_id'], row['symbol'], row['cost_ccy'] if row['kind'] == 'balance' else None):
                   row['months'][period['m']] for row in valuation['holdings']['rows']
                   if row['months'][period['m']] is not None} if valuation else {}

    # ---- 持仓盈亏明细 ----
    total_mv = Decimal("0")
    total_unrealized = Decimal("0")
    facts = facts_at(cutoff, frozenset(rates))
    positions = invest_view._value_holdings(facts, prices, rates, cutoff,
                                            options.unit_cost_on(entries, cutoff - timedelta(days=1)))
    if valuation:
        realized_total = valuation['holdings']['totals'][period['m']]
    else:
        realized_rows, realized_total = _realized_at(facts, rates, lambda c: not rates.get(c))
    hold_rows = []
    # 逐行「市值实际用的哪天的价」（F-31）：lots 行是价格库里那笔价自己的
    # 日期，balance 行是净值核对日。语义单月逐行展示依据，旧载荷仍可用全局日期。
    price_dates = []
    for index, r in enumerate(positions):
        mv, un = r["market_value"], r["unrealized"]
        pd = r["price_date"]
        key = (r['kind'], r['account'], r['symbol'], r['cost_ccy'] if r['kind'] == 'balance' else None)
        if key in by_position:
            value = by_position[key]
            mv = Decimal(str(value['market_value'])) if value['market_value'] is not None else None
            un = Decimal(str(value['unrealized'])) if value['unrealized'] is not None else None
            pd = date.fromisoformat(value['price_as_of']) if mv is not None and value['price_as_of'] else None
            realized = {field: value[field] for field in
                        ('realized_cumulative', 'known_realized_cumulative', 'realized_issues') if field in value}
        elif valuation:
            realized = _realized_fields(r, r.get('realized_cumulative_exact', r['realized_cumulative']))
        else:
            realized = realized_rows[index]
        if mv is not None:
            total_mv += mv
        if un is not None:
            total_unrealized += un
        if pd is not None:
            price_dates.append(pd)
        hold_rows.append({
            "kind": r["kind"],
            "symbol": r["symbol"],
            "account_id": r["account"],
            "account": cn.get(r["account"], ("", ""))[1] or r["account"],
            "qty": str(r["qty"]) if r["qty"] is not None else None,
            "cost": num(r["cost"]),
            "cost_ccy": r["cost_ccy"],
            "market_value": num(mv) if mv is not None else None,
            "unrealized": num(un) if un is not None else None,
            **realized,
            "method": r["method"],
            "_price_date": pd,   # 中间字段，出 JSON 前替换成 price_asof（见下）
        })
    hold_rows.sort(key=lambda r: -(r["market_value"] or 0))
    prices_as_of = max(price_dates).isoformat() if price_dates else None
    for r in hold_rows:
        pd = r.pop("_price_date")
        if pd is not None and (period is not None and charts is not None or pd.isoformat() != prices_as_of):
            r["price_asof"] = pd.isoformat()

    # ---- 资产配置 ----
    alloc_rows = invest_view.allocation(entries, rates, cutoff)
    allocation = [{
        "group": a["group"],
        "cny": num(a["cny"]),
        # 占比条宽度 = 占比百分数本身（0-100），前端零口算
        "share": num(a["share"] * 100),
    } for a in alloc_rows if a["cny"] != 0]

    if valuation:
        returns, benchmark = valuation['returns'], valuation['benchmark']
        selected = dict(period_totals=realized_total,
                        valuation_gaps=[gap for gap in valuation['holdings']['valuation_gaps'] if gap['month'] == period['m']],
                        selected_return=next(row for row in returns['months'] if row['month'] == period['m']))
    else:
        returns, benchmark = _returns(entries, prices, month_rates, months, options, charts, facts_at=facts_at)
        selected = {}
    return {
        "as_of": (cutoff - timedelta(days=1)).isoformat(),
        # 全局「行情截至」（F-31）：各持仓行实际所用价（lots 行的行情价、
        # balance 行的净值断言）里最大的日期。空组合/一行都没有可用日期时
        # 为 null——前端据此判断要不要出「行情截至」这行小字。
        "prices_as_of": prices_as_of,
        "holdings": {
            "rows": hold_rows,
            "total_market_value": num(total_mv),
            "total_unrealized": num(total_unrealized),
            "total_realized": realized_total['realized'],
            **({'known_realized': realized_total['known_realized']} if 'known_realized' in realized_total else {}),
        },
        "allocation": allocation,
        "returns": returns,
        "benchmark": benchmark,
        **selected,
    }


# ---------- API ----------

def _price_basis(row, day, prices, snapshots, unit_cost, options, today):
    if row["qty"] == 0:
        return None, row["cost_ccy"], Decimal(0), None
    if row["kind"] == "balance":
        currency = row["cost_ccy"]
        observations = snapshots.get((row["account"], currency), ())
        # The close engine reads the earliest balance assertion after month end.
        # Only identify it as the basis if the included ledger actually reflects it.
        window = min(today, day + timedelta(days=options.snapshot_window_days))
        following = next(((when, amount) for when, amount in observations
                          if day < when <= window), None) if day == month_last_day(day.strftime("%Y-%m")) else None
        if following is not None and abs(following[1] - row["cost"]) < Decimal("0.005"):
            return following[0], currency, row["cost"], None
        prior = next(((when, amount) for when, amount in reversed(observations) if when <= day), None)
        if prior is None:
            return None, currency, None, "missing_snapshot"
        if prior[0] < valuation_price_floor(day) or prior[1] != row["cost"]:
            return prior[0], currency, None, "old_snapshot"
        return prior[0], currency, row["cost"], None
    currency = unit_cost.get(row["account"], (None, None))[0]
    observed, price = dated_price_at(prices, row["symbol"], currency, day)
    if observed is None or not price.is_finite() or price <= 0:
        return observed, currency, None, "missing_price"
    if observed < valuation_price_floor(day, continuous=row["account"].startswith("Assets:Intangible:")):
        return observed, currency, None, "old_price"
    return observed, currency, row["qty"] * price, None


def _fx_basis(paths, currency, day):
    rate, legs = paths.get(currency, (None, ()))
    if rate == 1 and not legs:
        return None, None
    observed = min((price.date for price in legs), default=None)
    if not rate or not rate.is_finite() or rate <= 0 or observed is None:
        return observed, "missing_fx"
    if observed < month_end_fx_floor(day):
        return observed, "old_fx"
    return observed, None


def _iso_day(day):
    return day.isoformat() if day is not None else None


def in_range(entries, periods, options, currencies, today, charts=None, *, issued_inputs=None):
    """Use month-specific valuation evidence without replaying live edits into an archive."""
    return _in_range(entries, periods, options, currencies, today, charts,
                     _facts_reader(entries, options), issued_inputs)


def _in_range(entries, periods, options, currencies, today, charts, facts_at, issued_inputs):
    cn = rm.cn_map(entries)
    prices = price_map(entries)
    months = [period["m"] for period in periods]
    cutoffs = {month: min(month_last_day(month), today) + timedelta(days=1) for month in months}
    issued_inputs = issued_inputs or {}
    frozen = {}
    for month, (frozen_entries, frozen_policy) in issued_inputs.items():
        through = month_last_day(month)
        frozen[month] = (price_map(frozen_entries), _snapshot_index(frozen_entries),
                         accounting_policy.unit_cost(frozen_policy, frozen_entries, through=through))
    rate_paths = {}
    for month, cutoff in cutoffs.items():
        paths = exchange_paths(entries, cutoff, currencies)
        if month in issued_inputs:
            day = cutoff - timedelta(days=1)
            formal_paths = exchange_paths(issued_inputs[month][0], cutoff, currencies)
            paths.update({currency: value for currency, value in formal_paths.items()
                          if _fx_basis(formal_paths, currency, day)[1] is None})
        rate_paths[month] = paths
    rates = {month: {currency: rate or Decimal(0) for currency, (rate, _) in paths.items()}
             for month, paths in rate_paths.items()}
    snapshots = _snapshot_index(entries)
    active_units = {}

    def position_basis(row, day):
        month = day.strftime("%Y-%m")
        official = None
        if day == month_last_day(month) and month in frozen:
            observed, balances, units = frozen[month]
            official = _price_basis(row, day, observed, balances, units, options, today)
            if official[3] is None:
                return official
        if day not in active_units:
            active_units[day] = options.unit_cost_on(entries, day)
        live = _price_basis(row, day, prices, snapshots, active_units[day], options, today)
        if live[3] is None or official is None:
            return live
        return official if official[0] and (not live[0] or official[0] > live[0]) else live

    fiat = frozenset(currencies)

    def holdings_at(cutoff):
        return facts_at(cutoff, fiat).rows

    @cache
    def valued_at(cutoff):
        day = cutoff - timedelta(days=1)
        return {id(row): position_basis(row, day) for row in holdings_at(cutoff)}

    def return_position(row, day, month_rates):
        _, currency, native, issue = valued_at(day + timedelta(days=1))[id(row)]
        if native is None:
            reason = "缺净值快照" if issue in {"missing_snapshot", "old_snapshot"} else "缺行情"
            return None, currency, f"{day.isoformat()} {row['symbol']} {reason}"
        return native * month_rates.get(currency, Decimal(0)), currency if native else None, None

    def return_rates(month, used):
        day = cutoffs[month] - timedelta(days=1)
        if any(_fx_basis(rate_paths[month], currency, day)[1] for currency in used):
            return "汇率未覆盖本期"

    rows = {}
    totals, gaps = {}, []
    for period in periods:
        month = period["m"]
        cutoff = cutoffs[month]
        day = cutoff - timedelta(days=1)
        mr = rates[month]
        # An absent fixing is represented in the comparative readings. Preserve
        # the reporting guard for amounts outside the authorised currency scope.
        issues = [item for item in inspect_reporting(entries, currencies, cutoff, mr)
                  if item["code"] != "missing_exchange_rate"]
        if issues:
            raise IncompleteReporting(issues)
        total_mv = total_unrealized = Decimal(0)
        known_mv = known_unrealized = Decimal(0)
        valued = unvalued = pnl_valued = 0
        facts = facts_at(cutoff, fiat)
        realized_rows, realized_total = _realized_at(facts, mr, lambda c: _fx_basis(rate_paths[month], c, day)[1])
        for r, realized in zip(facts.rows, realized_rows):
            key = (r["kind"], r["account"], r["symbol"], r["cost_ccy"] if r["kind"] == "balance" else None)
            row = rows.setdefault(key, {
                "kind": r["kind"], "symbol": r["symbol"], "account_id": r["account"],
                "account": cn.get(r["account"], ("", ""))[1] or r["account"],
                "cost_ccy": r["cost_ccy"], "method": r["method"], "months": {},
            })
            price_day, quote, native, price_issue = valued_at(cutoff)[id(r)]
            quote_day, quote_issue = _fx_basis(rate_paths[month], quote, day) if native else (None, None)
            cost_fx_day, cost_issue = _fx_basis(rate_paths[month], r["cost_ccy"], day) \
                if r["cost"] and r["kind"] != "balance" else (None, None)
            mv = native * mr.get(quote, Decimal(0)) if native is not None and quote_issue is None else None
            un = None
            if mv is not None and not cost_issue:
                un = Decimal(0) if r["kind"] == "balance" else mv - r["cost"] * mr.get(r["cost_ccy"], Decimal(0))
            if mv is None:
                unvalued += 1
            else:
                valued += 1
                known_mv += mv
            if un is not None:
                pnl_valued += 1
                known_unrealized += un
            issue = price_issue or quote_issue or cost_issue
            if issue:
                gaps.append(dict(month=month, symbol=row['symbol'], account=row['account'], account_id=r['account'],
                                 valuation_issue=issue, currency=r['cost_ccy'] if cost_issue and not (price_issue or quote_issue) else quote,
                                 as_of=day.isoformat(), observation=_iso_day(price_day if price_issue else quote_day if quote_issue else cost_fx_day),
                                 issued=period.get('issued', False)))
            total_mv = total_mv + mv if total_mv is not None and mv is not None else None
            total_unrealized = total_unrealized + un if total_unrealized is not None and un is not None else None
            row["months"][month] = {
                "qty": str(r["qty"]) if r["qty"] is not None else None,
                "cost": num(r["cost"]),
                "market_value": num(mv) if mv is not None else None,
                "unrealized": num(un) if un is not None else None,
                **realized,
                "price_as_of": _iso_day(price_day),
                "fx_as_of": _iso_day(min((date for date in (quote_day, cost_fx_day) if date), default=None)),
                "valuation_issue": issue,
            }
        totals[month] = {
            "market_value": num(total_mv) if total_mv is not None else None,
            "unrealized": num(total_unrealized) if total_unrealized is not None else None,
            **realized_total,
            "unvalued": unvalued,
            "known_market_value": num(known_mv) if valued else None,
            "known_unrealized": num(known_unrealized) if pnl_valued else None,
        }
    out_rows = list(rows.values())
    for row in out_rows:
        row["months"] = {month: row["months"].get(month) for month in months}
    out_rows.sort(key=lambda row: -((row["months"][months[-1]] or {}).get("market_value") or 0))

    endpoints = set(cutoffs.values()) | {date.fromisoformat(month + "-01") for month in months}
    excluded = [dict(account_id=row["account"], account=cn.get(row["account"], ("", ""))[1] or row["account"],
                     symbol=row["symbol"], valuation_issue=issue, as_of=_iso_day(cutoff - timedelta(days=1)),
                     currency=currency, observation=_iso_day(observed))
                for cutoff in sorted(endpoints) for row in holdings_at(cutoff) if row["kind"] == "balance"
                for observed, currency, _, issue in (valued_at(cutoff)[id(row)],)
                if issue in ("missing_snapshot", "old_snapshot")]
    returns, benchmark = _returns(entries, prices, rates.__getitem__, months, options, charts,
                                  coverage={"cutoffs": cutoffs, "position_coverage": return_position,
                                            "rate_coverage": return_rates, "holdings_at": holdings_at,
                                            "excluded_nav": {row["account_id"] for row in excluded}},
                                  excluded=excluded)
    return {
        "from": months[0], "to": months[-1],
        "months": [{**period, "as_of": _iso_day(cutoffs[period["m"]] - timedelta(days=1))}
                   for period in periods],
        "holdings": {"rows": out_rows, "totals": totals, "valuation_gaps": gaps},
        "returns": returns,
        "benchmark": benchmark,
    }
