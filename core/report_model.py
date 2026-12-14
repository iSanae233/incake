""























from core.domain.accounting_policy import base_of

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from typing import Optional

from core.journal.core.data import Open, Transaction
from core.domain.report_totals import account_balances
from core.domain.voucher_transaction import AUTO_TXN_RANK, journal_sort_key

from core.domain.account_vocabulary import (
    BS_CASH_L1, cn_map, ACCUM_DEP_L1, CN_L1_ASSETS, CN_L1_BY_ROOT, CN_L1_EQUITY, CN_L1_EXPENSES,
    CN_L1_INCOME, CN_L1_LIABILITIES, CN_L1_ORDER, CN_L1_USER_CREATABLE,
    CN_L1_VOCAB, PAYABLE_CN_L1, RECEIVABLE_CN_L1, ROOT_CN, SIDE_ROOT, counterparty_identities, is_fvadj,
)

# ── 分组序与标签（口径常量，勿在渲染器里复制） ──────────────────











BS_ASSET_ORDER = ["货币资金", "交易性金融资产", "其他应收款", "预付账款", "固定资产",
                  "无形资产", "其他资产"]
BS_LIAB_ORDER = ["其他应付款", "长期借款", "其他负债"]
# 利润表分组（由 cn_l1 派生）
IS_INCOME_ORDER = list(CN_L1_INCOME)
IS_EXPENSE_ORDER = list(CN_L1_EXPENSES)

ACCUM_DEP_LABEL = "减：累计折旧"

CF_CATEGORIES = ["经营活动", "投资活动", "筹资活动",
                 "现金内部划转与换汇", "其他（权益等）"]

# 现金流量表六种行的固定标签（`cashflow()` 唯一产出这些字面量）。
# 抽成常量是为了**区间聚合**（`scripts/report_range.py`）能按行的性质
# 决定累计口径：流量行相加，期初取区间首月、期末取区间末月——把期初
# 期末也一起相加得到的是一个没有会计意义的数（三个月的期初余额之和）。
# JSON 载荷里的 cf 行只有 label/ccy/cny（`kind` 是模型内部字段，没下发），
# 归档件更是早就落盘、加不了字段，所以只能按标签回认。这张表与
# `cashflow()` 的行序、字面量必须同进同出——改那边就得改这边。
CF_ROW_KIND = dict(
    [("期初现金及等价物", "opening")]
    + [(f"{cat}现金流量净额", "flow") for cat in CF_CATEGORIES]
    + [("现金净变动", "net"),
       ("汇率变动对现金及现金等价物的影响", "fx"),
       ("期末现金及等价物", "closing"),
       ("（核对：账面期末）", "check")]
)

# 区间累计的三类口径（见 CF_ROW_KIND）
CF_ADDITIVE = ("flow", "net", "fx")   # 各月相加
CF_FIRST = ("opening",)               # 取区间首月
CF_LAST = ("closing", "check")        # 取区间末月

# 外币折算对冲：技术科目，不列报、不参与权益估值
DEFAULT_EQ_TECH = "Equity:FXTranslation"


# ── 模型形状 ────────────────────────────────────────────────────

@dataclass(frozen=True)
class Row:
    """一个行项目。ccy 是原币金额表（列报符号，负债已取正），cny 是折算值。"""
    label: str
    account: str
    ccy: dict
    cny: Decimal
    source_accounts: tuple = ()


@dataclass(frozen=True)
class Group:
    """一个分组（资产负债表的组 / 利润表的一级科目）。

    `detail` 为空表示该组不展开明细——单一成员且标签与组名相同时，
    再列一行就是把同一个数字写两遍。
    """
    name: str
    rows: tuple
    ccy: dict
    cny: Decimal
    detail: tuple = ()


@dataclass(frozen=True)
class Equity:
    """所有者权益段。

    期初权益按**各笔权益入账月的月末汇率**固定折算（`fixed_cny`），
    不随期末折算率假设漂移——与 fx_reval.py 的全额重估公式同源。
    """
    by_ccy: dict
    fixed_cny: Decimal
    hist_month: Optional[str]
    hist_rates: dict
    noncny_months: tuple           # 非 CNY 权益涉及的入账月（>1 个则 F 列退化）
    pnl_ccy: dict
    pnl_cny: Decimal
    total_cny: Decimal
    pnl_fixed: bool = False


@dataclass(frozen=True)
class BalanceSheet:
    end: object
    rates: dict
    currencies: tuple
    assets: tuple
    assets_ccy: dict
    assets_cny: Decimal
    liabs: tuple
    liabs_ccy: dict
    liabs_cny: Decimal
    equity: Equity
    check_cny: Decimal
    warnings: tuple = ()
    counterparty_presentation: int = 0


@dataclass(frozen=True)
class IncomeStatement:
    start: object
    end: object
    rates: dict
    currencies: tuple
    income: tuple
    income_cny: Decimal
    expense: tuple
    expense_cny: Decimal
    net_cny: Decimal
    warnings: tuple = ()


@dataclass(frozen=True)
class CashflowRow:
    """kind：opening / flow / net / fx / closing / check——渲染器据此决定
    写常数还是写公式（Excel 的净变动是 SUM、期末是 期初+净变动+汇率影响）。"""
    label: str
    ccy: dict
    cny: Decimal
    kind: str


@dataclass(frozen=True)
class Cashflow:
    start: object
    end: object
    rates: dict
    rates_open: dict
    currencies: tuple
    rows: tuple
    cashflow_presentation: int = 0


@dataclass(frozen=True)
class JournalLine:
    """一行分录。**全量原始值**：payee/narration 不截断，渲染器自己裁。"""
    voucher: str
    line: int
    date: object
    channel: str
    payee: str
    narration: str
    root_cn: str
    l1: str
    l2: str
    detail_account: str            # 完整科目去掉前两段（明细科目列）
    account: str
    debit: Optional[Decimal]
    credit: Optional[Decimal]
    ccy: str
    tags: str














    entry_id: Optional[str] = None
    voucher_ref: object = None
    editable: bool = False









    reversal_pair: Optional[str] = None
    # Display provenance only. Unary Decimal negation may round at context
    # precision; retain the original units without changing legacy dr/cr.
    units_number: Optional[Decimal] = None


@dataclass(frozen=True)
class Journal:
    start: object
    end: object
    lines: tuple
    warnings: tuple = ()
    currencies: Optional[tuple] = field(default=None, compare=False, repr=False)
    functional_currency: str = "CNY"


# ── 底层原语 ────────────────────────────────────────────────────

def cost_ccy_num(posting):
    """posting 按成本归集为 (币种, 金额)：有成本用成本币，否则用原币面值"""
    if posting.cost is not None:
        return posting.cost.currency, posting.units.number * posting.cost.number
    return posting.units.currency, posting.units.number


def equity_by_month(entries, month_end, eq_tech=DEFAULT_EQ_TECH):
    """权益 postings（不含技术科目 Equity:FXTranslation）按入账月分组。

    返回 {(入账月 "YYYY-MM", 币种): 金额}。权益按各自入账月的月末汇率固定折算，
    是"期初权益不随汇率漂移"与 fx_reval.py 全额重估公式共同依赖的口径，
    两处必须同源（勿各自实现）。
    """
    eq = {}
    for e in entries:
        if not isinstance(e, Transaction) or e.date > month_end:
            continue
        for p in e.postings:
            if not p.account.startswith("Equity") or p.account == eq_tech:
                continue
            ccy, num = cost_ccy_num(p)
            mk = f"{e.date.year:04d}-{e.date.month:02d}"
            eq[(mk, ccy)] = eq.get((mk, ccy), Decimal("0")) + num
    return eq


def pnl_by_month(entries, cutoff, *, exclude_fx_auto=False):
    """Positive profits, by recognition month and original cost currency."""
    result = {}
    for e in entries:
        if not isinstance(e, Transaction) or e.date >= cutoff:
            continue
        if exclude_fx_auto and 'fx-auto' in (e.tags or ()):
            continue
        month = e.date.strftime('%Y-%m')
        for p in e.postings:
            if not p.units or not p.account.startswith(('Income:', 'Expenses:')):
                continue
            ccy, amount = cost_ccy_num(p)
            key = (month, ccy)
            result[key] = result.get(key, Decimal(0)) - amount
    return result


def bs_asset_group(l1):
    if l1 in BS_CASH_L1:
        return "货币资金"
    if l1 in ("固定资产", ACCUM_DEP_L1):
        return "固定资产"
    if l1 in BS_ASSET_ORDER:
        return l1
    return "其他资产"


def to_cny(vals, rates, currencies):
    """原币表 → 折算 CNY。非 currencies 币种不折算（坑 18 的同一条口径）。"""
    ccys = set(currencies)
    return sum((Decimal(v) * rates[c] for c, v in vals.items() if c in ccys),
               Decimal("0"))


def _row_sort_key(row):
    """组内顺序：备抵行（减：累计折旧）永远排最后，其余按完整科目名。

    坑 36：AccumDep 按科目名字典序会跑到原值前面，读序颠倒；
    而检验行只对总量负责，行项目错位一个数字都不会变——测不出来。
    """
    return (row.label == ACCUM_DEP_LABEL, row.account)


# ── 资产负债表 ──────────────────────────────────────────────────

# Archives without a marker use physical sides. Version 1 chooses a side per currency;
# version 2 chooses a side after translation; version 3 uses the primary account.
COUNTERPARTY_NET_PRESENTATION = 2
COUNTERPARTY_ACCOUNT_PRESENTATION = 3
COUNTERPARTY_PRESENTATIONS = (0, 1, COUNTERPARTY_NET_PRESENTATION, COUNTERPARTY_ACCOUNT_PRESENTATION)


def _counterparty_rows(entries, balances, end, rates, currencies, assets, liabilities, version):
    declarations = {entry.account: entry.meta or {} for entry in entries
                    if isinstance(entry, Open) and entry.date < end}
    if not any(meta.get("counterparty_unified") is True for meta in declarations.values()):
        return set()
    parents = {account.rsplit(":", depth)[0] for account in declarations
               for depth in range(1, account.count(":"))}
    identities = counterparty_identities({
        account: {**meta, "account": account, "structural": account in parents or meta.get("structural"),
                  "technical": is_fvadj(account) or meta.get("technical")}
        for account, meta in declarations.items()
    })
    identities = {key: value for key, value in identities.items() if value["counter_origin"] == "unified"}
    if not identities:
        return set()


    nonmonetary = {identities[p.account]["account"] for entry in entries
                   if isinstance(entry, Transaction) and entry.date < end
                   for p in entry.postings if p.cost is not None and p.account in identities}
    totals = defaultdict(lambda: defaultdict(Decimal))
    members = defaultdict(list)
    for account, identity in sorted(identities.items()):
        canonical = identity["account"]
        if canonical in nonmonetary:
            continue
        members[canonical].append(account)
        for currency, amount in balances.get(account, {}).items():
            totals[canonical][currency] += amount

    for account, original in members.items():
        balance = {ccy: amount for ccy, amount in totals[account].items() if amount}
        if version == COUNTERPARTY_ACCOUNT_PRESENTATION:
            if balance:
                label = identities[account]["counter_label" if declarations[account].get("counterparty_detail") else "name"]
                sources = tuple(original)
                if account.startswith("Liabilities:"):
                    balance = {currency: -amount for currency, amount in balance.items()}
                    liabilities[PAYABLE_CN_L1].append(Row(label, account, balance, to_cny(balance, rates, currencies), sources))
                else:
                    assets[RECEIVABLE_CN_L1].append(Row(label, account, balance, to_cny(balance, rates, currencies), sources))
            continue
        if version == COUNTERPARTY_NET_PRESENTATION:
            net = to_cny(balance, rates, currencies)
            if net > 0:
                assets[RECEIVABLE_CN_L1].append(Row(identities[account]["name"], account, balance, net, tuple(original)))
            elif net < 0:
                credits = {currency: -amount for currency, amount in balance.items()}
                liabilities[PAYABLE_CN_L1].append(Row(identities[account]["name"], account, credits, -net, tuple(original)))
            continue
        debits = {currency: amount for currency, amount in balance.items() if amount > 0}
        credits = {currency: -amount for currency, amount in balance.items() if amount < 0}
        label = identities[account]["name"]
        sources = tuple(original)
        if debits:
            assets[RECEIVABLE_CN_L1].append(Row(label, account, debits, to_cny(debits, rates, currencies), sources))
        if credits:
            liabilities[PAYABLE_CN_L1].append(Row(label, account, credits, to_cny(credits, rates, currencies), sources))
    return {account for accounts in members.values() for account in accounts}


def balance_sheet_sections(entries, cn, end, rates, currencies, bals, *, counterparty_presentation=None):
    """Group account balances using the report's asset and liability presentation."""
    warnings = []
    a_groups, l_groups = defaultdict(list), defaultdict(list)
    mode = COUNTERPARTY_ACCOUNT_PRESENTATION if counterparty_presentation is None else int(counterparty_presentation)
    if mode not in COUNTERPARTY_PRESENTATIONS:
        raise ValueError("不支持该报表的往来列报版本")
    presented = (_counterparty_rows(entries, bals, end, rates, currencies, a_groups, l_groups, mode)
                 if mode else set())

    for acct in sorted(bals):
        b = bals[acct]
        if acct in presented or not any(b.values()):
            continue
        l1, l2 = cn.get(acct, ("", ""))
        if acct.startswith("Assets"):
            g = bs_asset_group(l1)
            if g == "其他资产" and l1 not in ("", "其他资产"):
                warnings.append(f"{acct}（cn_l1={l1}）未映射资产组，归入其他资产")
            label = ACCUM_DEP_LABEL if l1 == ACCUM_DEP_L1 else (l2 or l1 or acct)
            a_groups[g].append(
                Row(label, acct, dict(b), to_cny(b, rates, currencies)))
        elif acct.startswith("Liabilities"):
            g = l1 if l1 in BS_LIAB_ORDER else "其他负债"
            if g == "其他负债" and l1 not in ("", "其他负债"):
                warnings.append(f"{acct}（cn_l1={l1}）未映射负债组，归入其他负债")
            nb = {c: -v for c, v in b.items()}
            l_groups[g].append(
                Row(l2 or l1 or acct, acct, nb, to_cny(nb, rates, currencies)))

    def section(groups, order):
        out, total_ccy, total_cny = [], defaultdict(Decimal), Decimal("0")
        for g in order:
            rows = sorted(groups.get(g, []), key=_row_sort_key)
            if not rows:
                continue
            sub_ccy, sub_cny = defaultdict(Decimal), Decimal("0")
            for row in rows:
                for c, v in row.ccy.items():
                    sub_ccy[c] += v
                    total_ccy[c] += v
                sub_cny += row.cny
                total_cny += row.cny
            out.append(Group(g, tuple(rows), dict(sub_ccy), sub_cny))
        return tuple(out), dict(total_ccy), total_cny

    return (section(a_groups, BS_ASSET_ORDER), section(l_groups, BS_LIAB_ORDER),
            warnings, mode if presented else 0)


def balance_sheet(entries, cn, end, rates, currencies, rates_of,
                  eq_tech=DEFAULT_EQ_TECH, accounting_version=1, *, counterparty_presentation=None):
    ""




    currencies = tuple(currencies)
    bals = account_balances(entries, end, currencies)
    assets_side, liabilities_side, warnings, presentation = balance_sheet_sections(
        entries, cn, end, rates, currencies, bals, counterparty_presentation=counterparty_presentation,
    )
    assets, a_ccy, a_cny = assets_side
    liabs, l_ccy, l_cny = liabilities_side

    # ---- 所有者权益 ----
    eq = equity_by_month(entries, end - timedelta(days=1), eq_tech)
    eq_ccy, fixed = defaultdict(Decimal), Decimal("0")
    ccy_set = set(currencies)
    for (mk, c), v in sorted(eq.items()):
        if c not in ccy_set:
            # 坑 18/111 的权益侧镜像：期初/权益腿没挂法币成本时，
            # cost_ccy_num()（core/report_model.equity_by_month）会拿商品码
            # 本身当币种——SPY/QQQM 这类美股标的期初建仓一旦漏挂 {…USD}
            # 成本，eq 里就会出现 (月份, "SPY") 这种键。rates_of(mk) 只按
            # currencies_of(root) 建表（build_rates 同一份口径），indexing
            # rates_of(mk)["SPY"] 当场 KeyError，整个 /api/summary 五百
            # （core/engines/fx_reval.py:s_value 对同一现象选择硬 assert
            # 停更；这里是只读展示接口，跟 account_balances()/to_cny() 一样
            # 按「非列报币种静默丢弃」处理，只留痕迹到 warnings，不让用户
            # 看报表看到一半崩掉）。
            warnings.append(
                f"{mk} 权益出现非列报币种 {c}（{v}）：期初/权益腿未挂法币成本，"
                "已按坑 18 口径从权益折算中剔除——检验行可能因此不为零")
            continue
        eq_ccy[c] += -v
        fixed += -v * rates_of(mk)[c]
    hist_month = min((mk for (mk, _) in eq), default=None)
    hist_rates = rates_of(hist_month) if hist_month else rates
    noncny_months = tuple(sorted({mk for (mk, c) in eq if c != base_of(rates)}))
    if len(noncny_months) > 1:
        warnings.append("外币权益跨多个入账月，期初权益按各月汇率折算")

    pnl = defaultdict(Decimal)
    for a, b in bals.items():
        if a.startswith(("Income", "Expenses")):
            for c, v in b.items():
                pnl[c] -= v
    pnl_cny = to_cny(pnl, rates, currencies)
    if accounting_version >= 2:
        pnl_cny = sum((v * (rates[c] if mk == (end-timedelta(days=1)).strftime('%Y-%m')
                           else rates_of(mk)[c])
                       for (mk,c),v in pnl_by_month(entries,end).items() if c in ccy_set),Decimal(0))

    equity = Equity(dict(eq_ccy), fixed, hist_month, hist_rates, noncny_months,
                    dict(pnl), pnl_cny, fixed + pnl_cny, accounting_version >= 2)
    return BalanceSheet(
        end=end, rates=rates, currencies=currencies,
        assets=assets, assets_ccy=a_ccy, assets_cny=a_cny,
        liabs=liabs, liabs_ccy=l_ccy, liabs_cny=l_cny,
        equity=equity,
        # 检验：资产 − 负债 − 权益（入账汇率下应为 0）
        check_cny=a_cny - l_cny - fixed - pnl_cny,
        warnings=tuple(warnings), counterparty_presentation=presentation)


# ── 利润表 ──────────────────────────────────────────────────────

def income_statement(entries, cn, start, end, rates, currencies, accounting_version=1):
    """[start, end) 期间的利润表模型。"""
    currencies = tuple(currencies)
    inc = defaultdict(lambda: defaultdict(Decimal))
    exp = defaultdict(lambda: defaultdict(Decimal))
    for e in entries:
        if isinstance(e, Transaction) and start <= e.date < end:
            for p in e.postings:
                if p.units is None:
                    continue
                ccy,amount=cost_ccy_num(p) if accounting_version>=2 else (p.units.currency,p.units.number)
                if p.account.startswith("Income"):
                    inc[p.account][ccy] -= amount
                elif p.account.startswith("Expenses"):
                    exp[p.account][ccy] += amount
    warnings = []

    def build(accts, order):
        grouped = defaultdict(list)
        for acct in sorted(accts):
            l1, l2 = cn.get(acct, ("", ""))
            if l1 not in order:
                warnings.append(f"{acct}（cn_l1={l1}）不在利润表分组序中，追加列示")
                l1 = l1 or acct
            grouped[l1].append(
                Row(l2 or l1 or acct, acct, dict(accts[acct]),
                    to_cny(accts[acct], rates, currencies)))
        seq = [g for g in order if g in grouped]
        seq += [g for g in grouped if g not in seq]
        out, total = [], Decimal("0")
        for g in seq:
            rows = grouped[g]
            g_ccy, g_cny = defaultdict(Decimal), Decimal("0")
            for row in rows:
                for c, v in row.ccy.items():
                    g_ccy[c] += v
                g_cny += row.cny
            total += g_cny
            # 明细展开：多于一行，或唯一那行的标签与组名不同（否则重复列示）
            detail = tuple(rows) if (len(rows) > 1 or rows[0].label != g) else ()
            out.append(Group(g, tuple(rows), dict(g_ccy), g_cny, detail))
        return tuple(out), total

    income, inc_total = build(inc, IS_INCOME_ORDER)
    expense, exp_total = build(exp, IS_EXPENSE_ORDER)
    return IncomeStatement(
        start=start, end=end, rates=rates, currencies=currencies,
        income=income, income_cny=inc_total,
        expense=expense, expense_cny=exp_total,
        net_cny=inc_total - exp_total, warnings=tuple(warnings))


# ── 现金流量表 ──────────────────────────────────────────────────

def cashflow(flows, opening, closing, start, end, rates, rates_open, currencies):
    """现金流量表模型（直接法）。

    入参是 `scripts/cashflow.compute_cashflow` 的三元组——**分类引擎**在
    那边（现金科目判定与活动归类），本模块只负责**列报口径**：行序、
    汇率影响行的公式、期末与账面期末的核对行。
    """
    currencies = tuple(currencies)
    rows = []
    op = {c: Decimal(str(opening.get(c, 0))) for c in currencies}
    rows.append(CashflowRow("期初现金及等价物", op,
                            to_cny(op, rates_open, currencies), "opening"))
    net_ccy, net_cny = defaultdict(Decimal), Decimal("0")
    for cat in CF_CATEGORIES:
        vals = {c: Decimal(str(flows[c].get(cat, 0))) for c in currencies}
        f = to_cny(vals, rates, currencies)
        net_cny += f
        for c, v in vals.items():
            net_ccy[c] += v
        rows.append(CashflowRow(f"{cat}现金流量净额", vals, f, "flow"))
    rows.append(CashflowRow("现金净变动", dict(net_ccy), net_cny, "net"))
    # = Σ 期初现金 ×（期末汇率 − 期初汇率）；仅在折算 CNY 列有值
    fx = sum((op[c] * (rates[c] - rates_open[c]) for c in currencies),
             Decimal("0"))
    rows.append(CashflowRow("汇率变动对现金及现金等价物的影响", {}, fx, "fx"))
    closing_ccy = {c: op[c] + net_ccy[c] for c in currencies}
    rows.append(CashflowRow(
        "期末现金及等价物", closing_ccy,
        to_cny(op, rates_open, currencies) + net_cny + fx, "closing"))
    book = {c: Decimal(str(closing.get(c, 0))) for c in currencies}
    rows.append(CashflowRow("（核对：账面期末）", book,
                            to_cny(book, rates, currencies), "check"))
    return Cashflow(start=start, end=end, rates=rates, rates_open=rates_open,
                    currencies=currencies, rows=tuple(rows))


# ── 序时账 ──────────────────────────────────────────────────────

def journal(entries, cn, start, end, ids=None, *, include=None):
    """[start, end) 期间的序时账模型。主键 = 凭证号 + 行次。

    凭证号按「日期升序 + 月末计量凭证排到当日最后」的顺序派生，
    非持久（坑 13）——同一个月重跑得到同样的号，跨月不保证。

    `ids`：`{id(分录对象): {"id", "source", "month"}}`，即
    `core/entries.classify()` 的结果。**从参数进来**而不是在这里现算：
    本模块的纪律是纯函数（不读文件、不看环境变量），而 classify 要扫
    月文件找 auto-import 块的行号区间。不给就是全部 `entry_id=None`
    ——归档重放与老调用方因此逐字段兼容，只是那份序时账全部只读。
    """
    # 冲正配对键的**唯一实现**在 `core/matching`。函数内 import 是因为
    # 依赖方向是反的（matching → engines.cashflow → 本模块），顶层 import
    # 会成环；抄一份字符串字面量则是给同一个键开第二份真相。
    from core.matching_facts import REVERSAL_PAIR_KEY

    txns = [e for e in entries
            if isinstance(e, Transaction) and start <= e.date < end]

    txns.sort(key=journal_sort_key)
    ids = ids or {}
    lines, warnings = [], []
    for seq, e in enumerate(txns, 1):
        if include is not None and not include(e):
            continue
        voucher = f"{start.year}{start.month:02d}-{seq:04d}"
        entry_id = (ids.get(id(e)) or {}).get("id")
        pair = (e.meta or {}).get(REVERSAL_PAIR_KEY)
        for line_no, p in enumerate(e.postings, 1):
            if p.units is None:
                continue
            parts = p.account.split(":")
            l1, l2 = cn.get(p.account, ("", ""))
            if not l1:
                warnings.append(f"{p.account} 缺 cn_l1，一级科目留空")
            n = p.units.number
            lines.append(JournalLine(
                voucher=voucher, line=line_no, date=e.date,
                channel=e.meta.get("payment_method", ""),
                payee=e.payee or "", narration=e.narration or "",
                root_cn=ROOT_CN.get(parts[0], parts[0]), l1=l1, l2=l2,
                detail_account=":".join(parts[2:]), account=p.account,
                debit=n if n > 0 else None, credit=-n if n < 0 else None,
                ccy=p.units.currency,
                tags=" ".join(sorted(e.tags)) if e.tags else "",
                entry_id=entry_id, editable=bool(entry_id),
                reversal_pair=pair, units_number=n,
                voucher_ref=((ids or {}).get(id(e)) or {}).get('voucher_ref')))
    return Journal(start=start, end=end, lines=tuple(lines),
                   warnings=tuple(warnings))
