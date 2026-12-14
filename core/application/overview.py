"""Build the overview for a single workspace, reporting day and currency policy."""
from core.domain.accounting_policy import base_of, currency_metadata
from datetime import timedelta
from decimal import Decimal

from core.journal.core.data import Transaction
from core import accounting_audit as audit, chart_semantic, daily_view, register_view
from core import statement_models as models
from core.chart_geometry import diverging, linechart
from core.contracts.period import month_last_day, month_window
from core.daily_view import build_sankey_data
from core.domain.account_vocabulary import cn_map
from core.number_codec import num
from core.statement_payloads import cutoff_of
from core.reporting_integrity import ensure as ensure_reporting


def net_worth_at(entries, cutoff, cached, currencies):
    def build():
        bals = models.balances_at(entries, cutoff, cached, currencies)
        r = models.rates_at(entries, cutoff, cached, currencies)
        a = l = Decimal("0")
        for acct, b in bals.items():
            for c, v in b.items():
                if acct.startswith("Assets"):
                    a += v * r[c]
                elif acct.startswith("Liabilities"):
                    l += -v * r[c]
        return a - l
    return cached(("net_worth", cutoff, tuple(currencies), base_of(currencies)), build)


def recon_status(root, entries, cn, month, today, *, policy_files):
    me = month_last_day(month)
    month_over = me < today
    through = min(me, today)
    pol, changes = policy_files.pair(root)
    nonnegative=audit.negative_diagnostics(entries,through,root=root,pol=pol,cn=cn,policy_files=policy_files)
    gaps = audit.coverage_gaps(entries, month, pol=pol, changes=changes) if month_over else []
    return {**nonnegative,'month_over':month_over,
            'gaps':[cn.get(a,('',''))[1] or a for a in gaps]}


def daily_income(entries, cn, start, cutoff, cached, currencies):
    return cached(("daily_is", start, cutoff, tuple(currencies), base_of(currencies)), lambda: daily_view.income_statement(
        entries, cn, start, cutoff, models.rates_at(entries, cutoff, cached, currencies), currencies))


def snapshot(root, entries, bal_errs, ms, asked, today, currencies, technical_equity, version, cached, charts, *, last_closed, files):
    from core.currency_coverage import reporting_currencies

    cn = cn_map(entries)
    now_month = f"{today:%Y-%m}"
    if asked:
        month = flow_month = asked
        cutoff = cutoff_of(asked, today)
    else:
        month = now_month
        cutoff = today + timedelta(days=1)
        # 流量类指标的数据期间：当月账单未导入时回退到最近有交易的月份
        flow_month = ms[-1] if ms else now_month
    configured = currencies
    currencies = reporting_currencies(entries, configured, cutoff)
    rates = models.rates_at(entries, cutoff, cached, currencies)

    f_start, _ = month_window(flow_month)
    f_cutoff = cutoff_of(flow_month, today)

    ensure_reporting(entries, currencies, cutoff, rates)

    bs = models.bs_model(entries, cn, cutoff, cached, currencies, technical_equity, version)
    flow_currencies = reporting_currencies(entries, configured, f_cutoff)
    isd = models.is_model(entries, cn, f_start, f_cutoff, cached, flow_currencies, version)
    daily_isd = daily_income(entries, cn, f_start, f_cutoff, cached, flow_currencies)
    cf = models.cf_model(entries, f_start, f_cutoff, cached, flow_currencies)
    registers = register_view.registers_payload(root, entries, cn, month, rates, last_closed=last_closed, files=files)
    holdings = register_view.split_holdings(registers["unit"], registers["snap"], currencies)
    pools = register_view.build_pools(bs, registers["unit"])

    net_now = net_worth_at(entries, cutoff, cached, currencies)


    observed_months = {entry.date.isoformat()[:7] for entry in entries
                       if isinstance(entry, Transaction) and entry.date < cutoff}
    trend = []
    previous = None
    if observed_months:
        first = min(observed_months)
        for historic_month in sorted(observed_months.union(m for m in ms if first <= m <= month)):
            end = cutoff_of(historic_month, today)
            value = net_now
            if end < cutoff:
                scope = reporting_currencies(entries, configured, end)
                value = previous = net_worth_at(entries, end, cached, scope)
            trend.append((historic_month, value))
    delta = net_now - previous if previous is not None else Decimal("0")

    real_income = daily_isd.income_cny
    cash_exp = daily_isd.expense_cny
    fx_cny = sum(g.cny for g in isd.income if g.name == "汇兑损益")
    fv_cny = sum(g.cny for g in isd.income if g.name == "公允价值变动损益")
    days_n = (min(month_last_day(flow_month), today) - f_start).days + 1

    as_of = (cutoff - timedelta(days=1)).isoformat()
    positions = chart_semantic.currency_positions(bs, currencies, rates, observed_only=bool(charts))
    if charts:
        expo = chart_semantic.exposure(charts, positions, month, as_of, base=base_of(currencies))
        flow_sources, flow_sinks = daily_view.cash_flow_totals(daily_isd, cf)
        sankey_chart = chart_semantic.flow(charts, flow_sources, flow_sinks, flow_month,
                                          (f_cutoff - timedelta(days=1)).isoformat(), '本月资金总额', base=base_of(currencies))
        trend_chart = chart_semantic.trend(charts, [(key, key, value) for key, value in trend],
            chart_semantic.period_key(trend[0][0], trend[-1][0]) if trend else None,
            (cutoff_of(trend[-1][0], today) - timedelta(days=1)).isoformat() if trend else None, base=base_of(currencies))
    else:
        expo = diverging([(currency, value) for currency, value in positions if value])
        sankey_chart = build_sankey_data(daily_isd, cf)
        trend_chart = linechart([(key[2:], value) for key, value in trend])



    remeasure_mag = max(abs(fv_cny), abs(fx_cny), abs(fv_cny + fx_cny))
    remeasure_bars = {
        "fv": num(abs(fv_cny) / remeasure_mag * 100) if remeasure_mag else 0,
        "fx": num(abs(fx_cny) / remeasure_mag * 100) if remeasure_mag else 0,
        "remeasure": num(abs(fv_cny + fx_cny) / remeasure_mag * 100)
        if remeasure_mag else 0,
    }

    spend_cats = [{"name": g.name, "v": num(g.cny),
                   "children": [{"name": r.label, "v": num(r.cny)}
                                for r in g.detail if r.cny]}
                  for g in daily_isd.expense
                  if g.name != "折旧费用" and g.cny > 0]
    income_cats = [{"name": g.name, "v": num(g.cny)}
                   for g in daily_isd.income
                   if g.name not in daily_view.NONCASH_INCOME_GROUPS and g.cny]

    # 带 month 参数时才多出来的两个键（不带参 = 键序与键集逐字节不变）
    asked_keys = {"requested_month": asked,
                  "closed": month_last_day(month) < today} if asked else {}
    return {
        # `as_of` = 截止日的前一天（不带参时就是 today，逐字节不变）
        "as_of": as_of, "month": month, **currency_metadata(currencies),
        "bal_errs": bal_errs,
        "flow_month": flow_month, "flow_live": flow_month == now_month,
        "hero": {"net": num(net_now), "delta": num(delta),
                 "trend": trend_chart},
        "pools": pools,
        "pulse": {"net": num(isd.net_cny), "fv": num(fv_cny), "fx": num(fx_cny),
                  "income": num(real_income), "expense": num(cash_exp),
                  # 结余与重计量合计原先在前端 JS 里算（income−expense、fv+fx）。
                  # 口径值一律服务端算、前端零口算——坑 19 的教训是界面自己
                  # 算一遍就会与 Excel 交付件对不上，且两边都不报错。
                  "surplus": num(real_income - cash_exp),
                  "remeasure": num(fv_cny + fx_cny),
                  "bars": remeasure_bars,
                  "saving": num((real_income - cash_exp) / real_income * 100)
                  if real_income else None,
                  "daily": num(cash_exp / days_n) if days_n else 0,
                  "debt": num(bs.liabs_cny / bs.assets_cny * 100)
                  if bs.assets_cny else 0,
                  "check": num(bs.check_cny)},
        "recon": recon_status(root, entries, cn, flow_month, today, policy_files=files.policy_files),
        "sankey": sankey_chart,
        "expo": expo,
        "spend_cats": spend_cats, "income_cats": income_cats,
        "holdings": holdings,
        "registers": registers,
        **asked_keys,
    }
