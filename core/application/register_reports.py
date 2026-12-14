"""Project the established register workbook from the selected ledger and month."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from core import register_view
from core.contracts.period import month_last_day
from core.domain import accounting_policy
from core.domain.account_vocabulary import cn_map
from core.domain.market_prices import exchange_rates
from core.domain.policy_catalog import OPTIONS
from core.policy_disclosures import disclosures
from core.report_language import POLICY_VALUES, bilingual


COST_METHOD_CN = {"weighted_average": "加权平均法", "fifo": "先进先出法"}
CCY_CN = {"CNY": "人民币", "HKD": "港币", "USD": "美元", "EUR": "欧元"}
Row = tuple[str | int | float | None, ...]


@dataclass(frozen=True)
class FixedAssets:
    date: date
    subtitle: str
    rows: tuple[Row, ...]
    totals: tuple[Row, ...]


@dataclass(frozen=True)
class InvestmentRegister:
    date: date
    subtitle: str
    cost_method: str
    groups: tuple[tuple[tuple[Row, ...], float | None], ...]
    snapshots: tuple[Row, ...]
    shared_adjustments: tuple[register_view.SharedAdjustment, ...]
    functional_currency: str


@dataclass(frozen=True)
class RegisterWorkbook:
    month: str
    fixed: FixedAssets
    investments: InvestmentRegister
    policy_lines: tuple[str, ...]
    policy_changes: dict


def percent(value):
    if value is None:
        return "—"
    return f"{format((Decimal(str(value)) * 100).normalize(), 'f')}%"


def _depreciation_basis(document, effective, locale):
    configured = document.get("fixed_assets") or {}
    life, rate, method = accounting_policy.depreciation_terms(effective.get("fixed_assets") or {}, fallback=configured)
    # The schedule uses the ledger's start convention, not a time-varying estimate.
    same_month = configured.get("start") == "same_month"
    if locale == "en":
        start = "the acquisition month" if same_month else "the month after acquisition"
        return (f"Depreciation (IAS 16): default method is {POLICY_VALUES.get(method, method).lower()}, "
                f"starting in {start}. Default useful life: {life} months; residual value rate: {percent(rate)}. "
                "An asset may have its own estimates (config/durables.yaml).")
    start = "购置当月起提" if same_month else "购置次月起提"
    return (f"折旧（IAS 16）：默认{OPTIONS.get(method, method)}，{start}；"
            f"默认寿命 {life} 个月、残值率 {percent(rate)}。可逐项覆盖（config/durables.yaml）。")


def _crypto_basis(measurement, locale, base):
    if measurement == "cost":
        return bilingual(locale,
                         "加密资产：按成本计量。市场报价及市值仅供参考，不用于调整账面金额或确认损益。",
                         "Crypto assets: measured at cost. Market quotes and values are indicative only; "
                         "they do not change carrying amounts or profit or loss.")
    return bilingual(locale,
                     f"加密资产：按月末公允价值计量，变动以 {base} 计入损益（FVTPL）。",
                     "Crypto assets: fair value through profit or loss (FVTPL). Measured at closing fair value, "
                     f"with changes recognized in profit or loss ({base}).")


def fixed_assets(root, month, *, files, facts=None, locale="zh-CN"):
    as_of = month_last_day(month)
    if facts is None:
        facts = files.policy_files.pair(root)
    document, changes = facts
    effective = accounting_policy.effective(month, document, changes)
    subtitle = _depreciation_basis(document, effective, locale)
    rows = []
    by_currency = defaultdict(lambda: (Decimal(0), Decimal(0)))
    for item in files.workbook_assets(root):
        if str(item["date"]) > as_of.isoformat():
            continue
        schedule, result = register_view.fixed_asset_value(item, as_of, facts)
        cost, accum, ccy = schedule["cost"], result["accum"], schedule["ccy"]
        terms = accounting_policy.current_segment(schedule, month) or schedule
        monthly = next((amount for _, day, amount in schedule["periods"] if day == as_of), Decimal(0))
        rows.append((schedule["name"], schedule["bought"].isoformat(), float(cost),
                     ccy, terms["life_months"], float(terms["residual_rate"]),
                     float(monthly), result["k"], float(accum), float(cost - accum)))
        total_cost, total_accum = by_currency[ccy]
        by_currency[ccy] = total_cost + cost, total_accum + accum
    label = (bilingual(locale, "小计", "Subtotal") if len(by_currency) > 1
             else bilingual(locale, "合计", "Total"))
    totals = tuple((label, None, float(cost), ccy, None, None, None, None, float(accum), float(cost - accum))
                   for ccy, (cost, accum) in by_currency.items())
    return FixedAssets(as_of, subtitle, tuple(rows), totals)


def investments(entries, names, month, *, document, changes, locale="zh-CN"):
    as_of = month_last_day(month)
    cutoff = as_of + timedelta(days=1)
    from core.reporting_integrity import reporting_currencies
    currencies = reporting_currencies(entries, accounting_policy.currencies(document), cutoff)
    rates = exchange_rates(entries, cutoff, currencies)
    effective = accounting_policy.effective(month, document, changes)
    method = accounting_policy.cost_method(effective)
    crypto = accounting_policy.crypto_measurement(effective)
    subtitle = _crypto_basis(crypto, locale, accounting_policy.functional_currency(effective)) + bilingual(
        locale, " 上市金融资产采用月末行情；净值快照类采用已登记的月末净值。",
        " Listed financial assets use closing quotes; NAV holdings use recorded month-end NAV.")
    groups = []
    positions, shared = register_view.position_register(
        entries, names, as_of, rates, currencies, accounting_policy.unit_cost(document, entries, through=as_of), method)
    for group in positions:
        source = group.label
        if crypto == "cost" and group.account.startswith("Assets:Intangible"):
            source += bilingual(locale, "（按成本计量）", " (measured at cost)")
        rows = tuple(
            (source, item.commodity, float(item.units), float(item.cost),
             item.cost_currency, float(item.price), float(item.market), float(item.market_rate),
             float(item.market_cny), float(item.cost_cny), None,
             float(item.lot_cost) if item.lot_cost is not None else "—",
             float(item.lot_difference) if item.lot_difference is not None else "—")
            for item in group.positions)
        adjustment = group.holding_adjustment
        groups.append((rows, float(adjustment) if adjustment is not None else None))
    snapshots = tuple(
        (label, currency, float(book), latest)
        for label, currency, book, latest in register_view.snapshot_positions(
            entries, names, as_of, accounting_policy.snapshot(document),
            balance_before=cutoff + timedelta(days=6),
        )
    )
    label = POLICY_VALUES.get(method, method) if locale == "en" else COST_METHOD_CN.get(method, method)
    return InvestmentRegister(as_of, subtitle, label, tuple(groups), snapshots, shared, accounting_policy.base_of(currencies))


def policy_lines(month, *, document, changes, locale="zh-CN"):
    effective = accounting_policy.effective(month, document, changes)
    base = accounting_policy.functional_currency(effective)
    depreciation = _depreciation_basis(document, effective, locale)
    crypto = _crypto_basis(accounting_policy.crypto_measurement(effective), locale, base)
    etfs = "/".join(sorted(account.rsplit(":", 1)[-1] for account in accounting_policy.unit_cost(document)
                           if account.startswith("Assets:Invest:")))
    snaps = bilingual(locale, "、", ", ").join(accounting_policy.snapshot(document).values())
    if locale == "en":
        return [
            f"Functional currency: {base}. Transactions are recorded in their original currencies and measured at month-end.",
            depreciation,
            crypto,
            f"Financial assets held for trading: listed holdings ({etfs or 'none specified'}) use closing quoted prices. "
            f"NAV holdings ({snaps or 'none specified'}) use closing NAV snapshots from the reconciliation queue.",
            "Foreign exchange gains and losses use full month-end revaluation. Current-period flows use closing rates; "
            "equity is fixed at the closing rate of the original recognition period.",
            "Month-end measurement sequence, where applicable: depreciation, fair value measurement, and foreign exchange revaluation.",
            "See the Accounting Changes worksheet and the accounting policy and monthly process documentation for further detail.",
        ]
    return [
        f"记账本位币：{CCY_CN.get(base, base)}（{base}）；多币种原币记录，月末计量入账。",
        depreciation,
        crypto,
        "交易性金融资产：已纳入计量的上市持仓采用月末行情；净值类持仓采用已登记的月末净值。"
        + (f" 上市持仓：{etfs}。" if etfs else "")
        + (f" 净值类持仓：{snaps}。" if snaps else ""),
        "汇兑损益：全额重估法月末入账（scripts/fx_reval.py）；当月外币流量视同按月末汇率折算；"
        "权益按各笔入账月的月末汇率固定。",
        "月末凭证顺序（如适用）：折旧 → 公允价值变动 → 汇兑损益（当月最后一张凭证）。",
        "完整会计政策见 docs/accounting-policy.md；流程见 docs/monthly.md；"
        "变更记录见本工作簿「会计政策变更」表。",
    ]


def policy_changes(root, month, *, files, facts, legacy=False, locale="zh-CN"):
    document, changes = facts
    assets = files.register_assets(root)
    result = disclosures(month, changes_document=changes, asset_rows=assets, pol=document, legacy=legacy)
    if locale == "en":
        from core.report_notes_english import register_disclosures

        return register_disclosures(result, changes, assets)
    return result


def build(root, month, entries, *, files, legacy_disclosures=False, locale="zh-CN"):
    facts = files.policy_files.pair(root)
    document, changes = facts
    return RegisterWorkbook(
        month, fixed_assets(root, month, files=files, facts=facts, locale=locale),
        investments(entries, cn_map(entries), month, document=document, changes=changes, locale=locale),
        tuple(policy_lines(month, document=document, changes=changes, locale=locale)),
        policy_changes(root, month, files=files, facts=facts, legacy=legacy_disclosures, locale=locale),
    )
