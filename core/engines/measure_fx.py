"""Root-bound production FX revaluation."""
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from core.journal.core.data import Transaction
from core.journal.parser.printer import format_entry
from core.domain.accounting_policy import base_of
from core.domain import counterparty_settlement, policy_rules as policy
from core.contracts.period import month_last_day, month_seq
from core.domain.market_prices import exchange_rates as build_rates
from core.domain.report_totals import account_inventory_series, add_inventory_postings
from core.currency_coverage import reporting_currencies
from core.report_model import cost_ccy_num, equity_by_month, pnl_by_month

D01 = Decimal("0.01")


def settings(pol):
    return {
        "base_month": policy.get("fx.base_month", "2026-06", pol),
        "first_month": policy.get("fx.first_month", "2026-07", pol),
        "pnl": policy.get("fx.pnl_account", "Income:FXGainLoss", pol),
        "eq": policy.get("fx.technical_equity", "Equity:FXTranslation", pol),
    }


def config_of(root, *, policy_files, missing_policy=None):
    pol = policy_files.optional_projection(root)
    return missing_policy() if pol is None and missing_policy is not None else settings(pol or {})


def _configuration(root, *, policy_files, missing_policy, missing_currencies):
    pol = policy_files.optional_projection(root)
    if pol is None and missing_policy is not None:
        return missing_policy(), missing_currencies()
    pol = pol or {}
    return settings(pol), policy.currencies(pol)


def positions_at(entries, month_end, ccys):
    """截至 month_end 的资产负债与损益头寸归集（按成本）。

    返回 (al, pnl)：
      al  {ccy: 金额}  资产+负债
      pnl {ccy: 金额}  收入+费用
    自身生成分录按 #fx-auto 标签整笔排除（其两腿恰为技术科目与汇兑损益）；
    人工记入汇兑损益的分录正常计入。权益部分由 report_common.equity_by_month
    提供（与报表同源）。
    """
    al, pnl = {}, {}
    for e in entries:
        if not isinstance(e, Transaction) or e.date > month_end:
            continue
        if "fx-auto" in (e.tags or ()):
            continue
        for p in e.postings:
            acct = p.account
            root = acct.split(":")[0]
            if root == "Equity":
                continue
            ccy, num = cost_ccy_num(p)
            if ccy not in ccys:
                if num:
                    print(f"警告：{acct} 非法币头寸 {num} {ccy}，已跳过", file=sys.stderr)
                continue
            bucket = al if root in ("Assets", "Liabilities") else pnl
            bucket[ccy] = bucket.get(ccy, Decimal("0")) + num
    return al, pnl


def _cumulative(entries, month, ccys, eq_acct, rates, version):
    me=month_last_day(month)
    al,pnl=positions_at(entries,me,ccys)
    eq=equity_by_month(entries,me,eq_acct)
    r = rates(month)
    base = base_of(r)
    total = Decimal(0)
    for c,v in al.items():
        assert r[c]>0,f'{me} 缺 {c}→{base} 汇率'
        total+=v*r[c]
    if version>=2:
        for (mk,c),profit in pnl_by_month(entries,me+timedelta(days=1),exclude_fx_auto=True).items():
            assert c in ccys and rates(mk)[c]>0,f'{mk} 损益缺 {c}→{base} 汇率'
            total-=profit*rates(mk)[c]
    else:
        for c,v in pnl.items():
            assert r[c]>0,f'{me} 缺 {c}→{base} 汇率'
            total+=v*r[c]
    for (mk,c),v in eq.items():
        assert c in ccys,f'{mk} 权益出现非列报币种 {v} {c}——期初/权益腿必须挂法币成本'
        assert rates(mk)[c]>0,f'{mk} 缺权益入账月 {c}→{base} 汇率'
        total+=v*rates(mk)[c]
    return total.quantize(D01),al,pnl


def calculated_targets(root, months, version=None, *, files, missing_policy=None, missing_currencies=None, entries=None):
    """Read-only cumulative targets for reviewed migrations and close guards."""
    root=Path(root)
    if entries is None:
        entries,_=files.ledger(root,tolerate_balance=True)
    cfg,ccys=_configuration(root,policy_files=files.policy_files,missing_policy=missing_policy,
                             missing_currencies=missing_currencies)
    measure, _ = _valuation(entries, ccys, cfg['eq'], files.version(root) if version is None else version)
    return {m: measure(m)[0] for m in months}


def _valuation(entries, configured, eq_account, version):
    """Use each target month's scope for its balance and prior recognition rates."""
    from functools import cache

    @cache
    def scope(month):
        return tuple(reporting_currencies(entries, configured, month_last_day(month) + timedelta(days=1)))

    @cache
    def rates(month, currencies):
        return build_rates(entries, month_last_day(month) + timedelta(days=1), currencies, base_of(configured))

    def measure(month):
        currencies = scope(month)
        return _cumulative(entries, month, currencies, eq_account,
                           lambda rated: rates(rated, currencies), version)

    def period_rates(month, rated_month=None):
        return rates(rated_month or month, scope(month))

    return measure, period_rates


def run(root, month=None, *, files, counterparty_sources, from_month=None, enable_settlement=False,
        missing_policy=None, missing_currencies=None):
    """Measure and write FX revaluation for the explicitly selected ledger."""
    root = Path(root)
    target = month or date.today().isoformat()[:7]
    cfg, ccys = _configuration(root,policy_files=files.policy_files,missing_policy=missing_policy,
                              missing_currencies=missing_currencies)
    base = base_of(ccys)
    base_month, first_month = cfg["base_month"], cfg["first_month"]
    pnl_acct, eq_acct = cfg["pnl"], cfg["eq"]
    version=files.version(root)

    entries, _ = files.ledger(root, tolerate_balance=True)

    requested = from_month or target
    editions = counterparty_settlement.edition_months(entries)
    if enable_settlement and target >= requested >= first_month and not files.is_closed(root, requested):
        editions.add(requested)
    mutable = {month for month in editions if max(requested, first_month) <= month <= target}
    entries = [entry for entry in entries
               if not (counterparty_settlement.is_settlement(entry) and str(entry.date)[:7] in mutable)]
    s_value, period_rates = _valuation(entries, ccys, eq_acct, version)
    if mutable:
        accounts = counterparty_settlement.SettlementAccounts(entries, counterparty_sources(root))
        inventories = account_inventory_series(entries, (month_last_day(month) + timedelta(days=1)
                                               for month in sorted(mutable)), accounts=accounts.accounts)

    lines = [
        ";; 本文件由 scripts/fx_reval.py 自动生成，勿手改",
        f";; 汇兑损益月末确认（全额重估法，{base}）：Equity:FXTranslation ↔ Income:FXGainLoss",
        "",
    ]

    s0, _, _ = s_value(base_month)
    assert s0 == 0, f"开账月 S 应为 0，实际 {s0}（期初权益与外币头寸不对偶）"
    print(f"{month_last_day(base_month)} 开账基准 S = {s0}（校验通过）")

    prev_cum = Decimal("0")
    prev_month = base_month
    for month in month_seq(first_month, target):
        me = month_last_day(month)
        if month in mutable:
            inventory = next(inventories)
            settlement = accounts.settle(inventory, me, period_rates(month))
            add_inventory_postings(inventory, (posting for entry in settlement for posting in entry.postings))
            entries.extend(settlement)
            if settlement:
                print(f"{me} 往来原币冲销：{len(settlement)} 笔")
        cum, al, pnl = s_value(month)
        delta = cum - prev_cum


        r_now, r_prev = period_rates(month), period_rates(month, prev_month)
        prev_al, prev_pnl = positions_at(entries, month_last_day(prev_month), r_now)
        reval_total = Decimal("0")
        detail = []
        for c in r_now:
            if c == base:
                continue
            pos = prev_al.get(c, Decimal("0")) + (prev_pnl.get(c, Decimal("0")) if version==1 else Decimal(0))
            if pos == 0 or r_prev[c] == 0:
                continue
            reval = (pos * (r_now[c] - r_prev[c])).quantize(D01)
            reval_total += reval
            detail.append(f"    {c} 期初头寸 {pos:,.2f} × Δr {r_now[c] - r_prev[c]:+.6f} = {reval:+.2f}")
        rest = (delta - reval_total).quantize(D01)

        prev_cum, prev_month = cum, month
        if delta == 0:
            continue
        lines += [
            f'{me.isoformat()} * "汇兑损益月末确认" '
            f'"外币折算与换汇差额（累计 {cum} {base}）" #fx-auto',
            f"  {eq_acct}   {delta} {base}",
            f"  {pnl_acct}",
            "",
        ]
        print(f"{me} 汇兑损益：累计 {cum} {base}，本月入账 {delta:+} {base}")
        for d in detail:
            print(d)
        print(f"    换汇及本月流量差额 = {rest:+.2f}")

    if editions:
        lines.extend((
            ";; 已采用往来原币冲销的期间与其实际分录",
            *(f'{month_last_day(month)} custom "{counterparty_settlement.EDITION}" 1' for month in sorted(editions)),
            "",
            *(format_entry(entry) for entry in sorted(entries, key=lambda entry: entry.date)
              if counterparty_settlement.is_settlement(entry)),
        ))
    out = files.exchange(root, "\n".join(lines) + "\n")
    # 路径属调试级（任务日志两级，见 core/runs.py「日志两级」）
    from core.contracts.run_logging import debug_lines
    print(debug_lines(f"汇兑损益分录 → {out}"))
    return out
