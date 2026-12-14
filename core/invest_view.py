""























































































from core.domain.accounting_policy import base_of

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Optional

from core.journal.core.data import Balance, Open, Transaction

from core import corporate_actions as ca
from core.domain.account_vocabulary import BS_CASH_L1, CARD_AUTHORIZATIONS, MARKET_ASSET_GROUPS, is_fvadj
from core.domain.accounting_policy import measurement_start
from core.domain.market_prices import dated_price_at as _price_at_dated, listing_registrations, price_at, valuation_price_floor
from core import lots
from core import report_model as rm

__all__ = [
    "CNY", "FV_AUTO_TAG", "SHARE_EXP", "SplitEntryError", "UnallocatedSale",
    "instrument_events", "price_at", "holdings", "lot_costs", "allocation",
    "monthly_returns", "unit_cost_positions",
]

CNY = "CNY"
FV_AUTO_TAG = "fv-auto"
ZERO = Decimal("0")
SHARE_EXP = Decimal("0.000001")  # allocation 占比归一精度（百万分之一）

_CASH_LEAVES = ("Cash", "Receivable")
_LOT_PREFIXES = ("Assets:Invest:", "Assets:Intangible:")


def _is_lot_account(account: str) -> bool:
    """是否是「可持仓」标的科目：投资子树下，排除 FVAdj 兄弟与现金叶子。"""
    if not account.startswith(_LOT_PREFIXES):
        return False
    if is_fvadj(account):
        return False
    leaf = account.rsplit(":", 1)[-1]
    return leaf not in _CASH_LEAVES


def _in_universe(account: str, balance_accounts) -> bool:
    """是否落在"投资科目子树"内（monthly_returns 判定外部现金流用）。

    比 _is_lot_account 宽——含 Cash/Receivable/FVAdj，因为银行转账进 IBKR
    现金、之后再买标的，前者是外部流、后者是子树内部划转，两者的边界是
    "整个投资子树"而不是"可持仓标的科目"。
    """
    return account.startswith(_LOT_PREFIXES) or account in balance_accounts


def _txn_ref(entry) -> str:
    meta = entry.meta or {}
    serial = meta.get("serial")
    if serial:
        return str(serial)
    return f"{entry.date.isoformat()}:{entry.payee or ''}:{entry.narration or ''}"


def _cash_leg(entry, fiat):
    """同一笔交易里的现金腿：Assets:* 且币种属于法币集合、金额为正的
    posting 视为对价（金额相加、要求单一币种）。找不到或币种不唯一，
    按旧口径返回 None；只用于非组合销售路径。

    不按科目名排除"自己"：Kraken 一个账户可能同时记处置腿（BTC 减少）
    与法币入账腿（EUR 增加），两条腿同一账户也该算数——"现金"的判据是
    币种是法币、方向是流入，不是"是不是另一个科目"。真正该排除的是
    Expenses:*/Income:*/Equity:* 一侧（那是消费/收入/权益，不是现金对价，
    对应"以币付费"语义），这里用 startswith("Assets:") 天然做到。
    """
    amount, ccy = None, None
    for p in entry.postings:
        if p.units is None:
            continue
        if not p.account.startswith("Assets:"):
            continue
        if p.units.currency not in fiat or p.units.number <= 0:
            continue
        if ccy is None:
            ccy = p.units.currency
            amount = p.units.number
        elif ccy == p.units.currency:
            amount += p.units.number
        else:
            return None, None  # 混币种现金腿，超出本切片口径
    if ccy is None:
        return None, None
    return amount, ccy


@dataclass(frozen=True)
class UnallocatedSale(lots.Correct):
    """减仓属未配价的销售，不是权益修正，也不是零对价处置。

    借用批次引擎的无损益结转路径，保留数量和成本法；`lots.run` 的已实现
    数字只涵盖可计算的事件。transaction_cash 是**整笔分录**未归属的
    (现金科目, 原币, 净额)，只在首个未配价事件上携带，不能读作该桶收入，
    也不能单凭此字段判断交收款都来自销售。
    """

    reason: str = ""
    transaction_cash: tuple = ()


def _sale_role(account, currency, metadata, position_accounts):
    """Classify settlement legs using the chart before legacy account names."""
    level, label = metadata.get("cn_l1"), metadata.get("cn_l2") or ""
    if account.startswith("Assets:"):
        if account == CARD_AUTHORIZATIONS or is_fvadj(account):
            return None
        if role := metadata.get("own_funds_role"):
            return "cash" if role == "settlement" else None
        if level in BS_CASH_L1 or level == "现金":  # older charts used 现金 for own cash
            return "cash"
        if level in MARKET_ASSET_GROUPS and account in position_accounts:
            return "cash"  # native fiat in the same mixed custody account
        if not level and account.rsplit(":", 1)[-1] != "Receivable":
            return "cash"
    elif account.startswith("Income:"):
        if label in ("证券处置", "已实现损益") and level in (None, "", "投资收益"):
            return "gain"
        if label or (level and level != "投资收益"):
            return None
        if (account in ("Income:Invest:Realized", f"Income:Invest:Realized{currency}")
                or account.startswith("Income:Invest:Realized:")):
            return "gain"
    elif account.startswith("Expenses:"):
        if "佣金" in label and level in (None, "", "金融与投资费用"):
            return "fee"
        if not label and level in (None, "", "金融与投资费用") and (
                account == "Expenses:Invest:Fees" or account.startswith("Expenses:Invest:Fees:")):
            return "fee"
    return None


def _compound_sales(entry, reductions, fiat, ref, chart):
    """Return events and whether the remaining cash is proven sale proceeds."""
    if len(reductions) < 2:
        return {}, False
    groups = defaultdict(list)
    for seq, p in reductions:
        groups[p.account, p.units.currency].append((seq, p))
    position_accounts = {account for account, _ in groups}
    reduction_ids = {id(p) for _, p in reductions}
    cash, debits, other = defaultdict(Decimal), defaultdict(Decimal), []
    has_receipt = has_fx = False
    for p in entry.postings:
        if id(p) in reduction_ids or (p.units is not None and not p.units.number):
            continue
        u = p.units
        role = _sale_role(p.account, u.currency if u is not None else None,
                          chart.get(p.account, {}), position_accounts)
        if u is not None and u.currency in fiat and p.account.startswith("Assets:"):
            has_receipt |= u.number > 0
            if role == "cash" and p.cost is None:
                key = p.account, u.currency
                cash[key] += u.number
                if u.number < 0:
                    debits[key] -= u.number
                has_fx |= p.price is not None
                continue
        other.append((p, role))
    if not has_receipt:
        return {}, False

    remainder = tuple((a, c, n) for (a, c), n in cash.items() if n)
    currencies = {c for _, c in cash}
    currency = next(iter(currencies)) if len(currencies) == 1 else None
    clean = (currency is not None and all(n > 0 for n in cash.values()) and not has_fx
             and all(p.cost is not None and p.cost.currency == currency
                     and (p.price is None or (p.price.currency == currency and p.price.number > 0))
                     for _, p in reductions)
             and all(p.units is not None and p.units.currency == currency
                     and p.cost is None and p.price is None
                     and p.account.startswith(("Income:", "Expenses:")) for p, _ in other))
    amounts, verified = {}, False
    reason = "交收现金与减仓无法按单一原币核对"
    if clean:
        net = sum(cash.values(), ZERO)
        fees = sum((p.units.number for p, role in other if role == "fee" and p.units.number > 0), ZERO)
        has_gain = any(role == "gain" for _, role in other)
        unexplained = [p for p, role in other if role != "gain"
                       and not (role == "fee" and p.units.number > 0)]
        # Beancount normalizes @ and @@ to a unit price. Cost never supplies a price.
        priced, quoted = {}, ZERO
        for key, legs in groups.items():
            values = [-p.units.number * p.price.number for _, p in legs if p.price is not None]
            gross = sum(values, ZERO)
            quoted += gross
            if len(values) == len(legs):
                priced[key] = gross
        missing = groups.keys() - priced.keys()
        expected = net + fees
        # A fully quoted trade can reconcile a lone, otherwise unclassified P&L
        # leg by amount. Never use this shortcut for declared unrelated income
        # or to turn part of a mixed receipt into evidence of an unquoted sale.
        if not missing and len(unexplained) == 1 and not has_gain:
            [p] = unexplained
            meta = chart.get(p.account, {})
            if (p.account.startswith("Income:") and not meta.get("cn_l2")
                    and meta.get("cn_l1") in (None, "", "投资收益")
                    and all(isinstance(getattr(s.cost, "number", None), Decimal) for _, s in reductions)):
                book = sum((-s.units.number * s.cost.number for _, s in reductions), ZERO)
                if p.units.number == book - quoted:
                    unexplained = []
        if unexplained or sum(debits.values(), ZERO) > fees:
            reason = "卖出净额与其它收付无法核对"
        elif not (quoted < expected if missing else quoted == expected):
            reason = "成交额与交收净额不符，差额无法按桶归属"
        else:
            verified = True
            reason = "交收净额缺少可核对的分桶对价"
        if verified and len(cash) == 1:
            if len(groups) == 1:
                amounts[next(iter(groups))] = net
            elif not fees:
                amounts = priced
                if len(missing) == 1:
                    amounts[next(iter(missing))] = net - sum(priced.values(), ZERO)
            left = net - sum(amounts.values(), ZERO)
            account, _ = next(iter(cash))
            remainder = ((account, currency, left),) if left else ()

    events = dict.fromkeys(seq for seq, _ in reductions)
    for key, legs in (groups.items() if clean else ((None, [leg]) for leg in reductions)):
        seq = legs[0][0]
        qty = sum((-p.units.number for _, p in legs), ZERO)
        if key in amounts:
            events[seq] = lots.dispose(entry.date, qty, amounts[key], currency, seq=seq, ref=ref)
        else:
            events[seq] = UnallocatedSale(entry.date, qty, seq=seq, ref=ref,
                                          reason=reason, transaction_cash=remainder)
            remainder = ()
    return events, verified


@dataclass
class _SaleGroup:
    """One scanner-local transaction; cash lives only on its diagnostic event."""

    cash_event: UnallocatedSale
    verified: bool
    allocated_raw: Decimal = ZERO
    allocated_booked: Decimal = ZERO
    unallocated_basis: dict[str | None, Decimal] = field(default_factory=dict)

    def record(self, event, booked, cost_ccy):
        if isinstance(event, UnallocatedSale):
            self.unallocated_basis[cost_ccy] = self.unallocated_basis.get(cost_ccy, ZERO) + booked["cost_basis"]
        else:
            self.allocated_raw += event.proceeds
            self.allocated_booked += booked["proceeds"]

    def realized_increment(self):
        if not self.verified:
            return None
        currency = self.cash_event.transaction_cash[0][1]
        if self.unallocated_basis.keys() != {currency}:
            return None  # lots.run has already checked the allocated disposals' currency
        net = self.allocated_raw + sum((n for _, _, n in self.cash_event.transaction_cash), ZERO)
        # Row subtotals already include rounded allocated sales and their basis.
        # Round the entire settlement once, then remove that accounted share.
        rounded = net.quantize(lots.COST_EXP, rounding=ROUND_HALF_UP)
        return currency, rounded - self.allocated_booked - self.unallocated_basis[currency]


_EQUITY_PREFIX = "Equity:"


class SplitEntryError(Exception):
    """公司行动分录自相矛盾（比例与两条腿的数量不符、腿的形状不对）。

    **刻意报错而不是降级**：这个块是机器产出的（`core/corporate_actions.py`），
    出现矛盾只有两种可能——有人手改过它，或产出器坏了。挑一个信会得到一个
    没人知道是错的市值；按普通处置降级会凭空造一笔已实现损益（正是本次要
    修的那个症状）。两条都比「当场说不对」差。
    """


def _split_of(entry, account, ccy):
    """这笔分录是不是**本桶**的拆股，是则返回 (numerator, denominator)。

    判据分两层，各管一件事：
      语义——分录级 metadata `corporate_action: "split"`（唯一权威的分类
        标记，不认 narration 文案：文案会改版，metadata 是契约）；
      数字——比例从**本科目本币种**的两条腿派生：
        比 = Σ正数量 ÷ |Σ负数量|。账本文本落盘之后它就是账，比例的权威
        在数量上，不在 `split_ratio` metadata 上。

    `split_ratio` metadata 存在时做**交叉校验**，不一致抛 `SplitEntryError`
    （见该异常的文档串）。

    按科目×币种分别派生，是因为一笔分录可以同时处理多个标的的拆股（同日
    多标的拆股，产出器会合成一笔还是多笔属实现自由），两个桶各算各的比，
    互不干扰——与 `_is_equity_correction` 排除兄弟标的腿是同一个理由。
    """
    meta = entry.meta or {}
    if meta.get(ca.SPLIT_META_KEY) != ca.SPLIT_ACTION:
        return None
    pos = neg = ZERO
    for p in entry.postings:
        if p.units is None or p.account != account:
            continue
        if p.units.currency != ccy:
            continue
        if p.units.number > 0:
            pos += p.units.number
        else:
            neg += -p.units.number
    if pos <= 0 or neg <= 0:
        raise SplitEntryError(
            f"{entry.date.isoformat()} {account} 标了 "
            f"{ca.SPLIT_META_KEY}: {ca.SPLIT_ACTION} 但 {ccy} 的腿不成对"
            f"（正 {pos}、负 {neg}）：拆股必须是「关旧批 + 开新批」两侧都在")
    declared = meta.get(ca.RATIO_META_KEY)
    if declared:
        try:
            dn, dd = str(declared).split(":")
            want = ca.ratio_of(dn.strip(), dd.strip())
        except Exception:
            raise SplitEntryError(
                f"{entry.date.isoformat()} {account} 的 "
                f"{ca.RATIO_META_KEY} 不是 N:M 记法：{declared!r}") from None
        with localcontext() as ctx:
            ctx.prec = ca.CALC_PREC
            got = pos / neg
        if got != want:
            raise SplitEntryError(
                f"{entry.date.isoformat()} {account} 的 {ca.RATIO_META_KEY} "
                f"标着 {declared}（比 {want}），但两条腿的数量给出的比是 "
                f"{got}（+{pos} / −{neg}）：分录被手改过或产出器坏了，"
                f"不挑一个信")
    return pos, neg


def _is_equity_correction(entry, is_lot_posting) -> bool:
    ""














    others = [p for p in entry.postings if p.units is not None and not is_lot_posting(p)]
    return bool(others) and all(
        p.account.startswith(_EQUITY_PREFIX) for p in others)


def instrument_events(entries, currencies, *, cutoff=None):
    """entries → {(账户, 标的币种): [lots 事件（含 UnallocatedSale）, ...]}。

    见模块文档串「事件流提取的判据」。`currencies` 是法币集合（policy.currencies()
    的形状），用来把持仓科目里混的法币现金滤掉。事件按扫描到的顺序编号
    （seq），保证同日多笔在 core/lots.py 里按"账本原有顺序"重放，不被
    _order() 的默认排序打乱语义。
    """
    return _scan_events(entries, currencies, cutoff)[0]


def _scan_events(entries, currencies, cutoff=None):
    if isinstance(entries, Iterator):
        entries = tuple(entries)
    fiat = set(currencies)
    custom = listing_registrations(entries)

    def is_lot_posting(posting):
        return (_is_lot_account(posting.account)
                or (posting.account, posting.units.currency) in custom)

    buckets, groups, group_of_event, chart = {}, {}, {}, {}
    seq = 0
    for entry in entries:
        if cutoff is not None and entry.date >= cutoff:
            continue
        if isinstance(entry, Open):
            chart[entry.account] = entry.meta or {}
        if not isinstance(entry, Transaction):
            continue
        if FV_AUTO_TAG in (entry.tags or ()):
            continue




        if (entry.meta or {}).get(ca.SPLIT_META_KEY) == ca.SPLIT_ACTION:
            done = set()
            for posting in entry.postings:
                if posting.units is None:
                    continue
                account = posting.account
                if not is_lot_posting(posting):
                    continue
                ccy = posting.units.currency
                if ccy in fiat or (account, ccy) in done:
                    continue
                done.add((account, ccy))
                ratio = _split_of(entry, account, ccy)
                if ratio is None:
                    continue
                seq += 1
                buckets.setdefault((account, ccy), []).append(
                    lots.split(entry.date, ratio[0], ratio[1], seq=seq,
                               ref=_txn_ref(entry)))
            continue
        legs = []
        for posting in entry.postings:
            units = posting.units
            if (units is not None and units.number and units.currency not in fiat
                    and is_lot_posting(posting)):
                seq += 1
                legs.append((seq, posting))
        if not legs:
            continue
        ref = _txn_ref(entry)
        reductions = [(s, p) for s, p in legs if p.units.number < 0]
        compound, verified = _compound_sales(entry, reductions, fiat, ref, chart)
        carrier = next((event for event in compound.values() if isinstance(event, UnallocatedSale)), None)
        if carrier is not None:
            # The first reduction's seq is unique within this scan, even for
            # identical transactions. ref is for display only.
            group_id = reductions[0][0]
            groups[group_id] = _SaleGroup(carrier, verified)
            group_of_event.update((event.seq, group_id) for event in compound.values() if event is not None)
        proceeds = proceeds_ccy = None
        correction = False
        if reductions and not compound:
            proceeds, proceeds_ccy = _cash_leg(entry, fiat)
            correction = proceeds is None and _is_equity_correction(entry, is_lot_posting)
        for leg_seq, posting in legs:
            num = posting.units.number
            if leg_seq in compound:
                event = compound[leg_seq]
                if event is None:
                    continue
            elif num > 0:
                if posting.cost is None:
                    continue  # 不带成本的正数量：现金/未定性，不是取得
                event = lots.acquire(entry.date, num, posting.cost.number,
                                     posting.cost.currency, seq=leg_seq, ref=ref)
            elif correction:
                event = lots.correct(entry.date, -num, seq=leg_seq, ref=ref)
            else:
                event = lots.dispose(entry.date, -num, proceeds, proceeds_ccy,
                                     seq=leg_seq, ref=ref)
            buckets.setdefault((posting.account, posting.units.currency), []).append(event)
    return buckets, groups, group_of_event, custom


def _last_balance_asof(entries, account, cutoff):
    """账户在 cutoff 之前（不含当日，同本模块口径）最近一条 `balance` 断言
    的日期；无则 None。

    净值快照类持仓（支付宝基金/众安股票……）没有逐笔行情价——它们的
    「市值所用价的日期」就是用户最近一次断言月末净值的那一天
    （core/engines/fair_value.py 的净值快照模式读的是同一类 Balance
    断言，口径同源：那份净值几时被确认过，这里如实点名同一天）。
    """
    best = None
    for e in entries:
        if isinstance(e, Balance) and e.account == account and e.date < cutoff:
            if best is None or e.date > best:
                best = e.date
    return best


def holdings(entries, prices, rates, cutoff, method=lots.WEIGHTED_AVERAGE, *,
            unit_cost_map=None, balance_accounts=None):
    """截至 cutoff（不含当日，与 core/report_model.account_balances 同口径）
    的持仓盈亏明细。

    unit_cost_map: {账户: (报价币, 调整兄弟科目)} —— 形状与
        config/policy.py:unit_cost() 的返回值一致，调用方直接原样传入即可；
        本模块只用第一个元素（报价币）取市值。
    balance_accounts: {账户: 展示名} —— 形状与 config/policy.py:snapshot()
        一致：金额型科目（无单位数量），走余额路径，成本 = 市值（浮盈并入
        账面，不可拆分——这类账户只有净值快照，没有交易明细）。

    返回 [{kind, symbol, account, qty, cost, cost_ccy, market_value,
           unrealized, realized_cumulative, ccy, method}, ...]
    market_value / unrealized 折算成 CNY（ccy 字段标注为 "CNY"，与
    scripts/fair_value.py"计量币 = CNY"同一口径）；qty/cost/cost_ccy/
    realized_cumulative 保持标的原生计量（qty 无单位数量时为 None）。
    有未配价销售的桶附 realized_issues；此时 realized_cumulative_exact 为
    None，旧数字字段 realized_cumulative 仅保留可计算的小计，供仍只接收
    数字的消费者兼容，不能视作完整收益。
    """
    facts = _holding_facts(entries, cutoff, method, tuple(rates), balance_accounts or {})
    return _value_holdings(facts, prices, rates, cutoff, unit_cost_map or {})


@dataclass(frozen=True)
class _HoldingFacts:
    rows: list
    disposed: frozenset[tuple[str, str]]
    listings: dict
    group_realized: tuple[tuple[str, Decimal] | None, ...]  # native increment beyond rows, or unresolved


def _holding_facts(entries, cutoff, method, currencies, balance_accounts):
    """Run each bucket once; keep native facts independent of prices and FX."""
    if isinstance(entries, Iterator):
        entries = tuple(entries)
    events, groups, group_of_event, custom = _scan_events(entries, currencies, cutoff)
    rows, disposed = [], set()
    for key, evs in sorted(events.items()):
        account, symbol = key
        res = lots.run(evs, method)
        if res["disposals"]:
            disposed.add(key)
        if any(ev.seq in group_of_event for ev in evs):
            # The two result streams follow (date, seq), not the display ref.
            corrections, disposals = iter(res["corrections"]), iter(res["disposals"])
            for ev in sorted(evs, key=lambda ev: (ev.date, ev.seq)):
                if isinstance(ev, lots.Correct):
                    booked = next(corrections)
                elif isinstance(ev, lots.Dispose):
                    booked = next(disposals)
                else:
                    continue
                if ev.seq in group_of_event:
                    groups[group_of_event[ev.seq]].record(ev, booked, res["cost_ccy"])
        realized_issues = [{"ref": ev.ref, "reason": ev.reason,
                            "transaction_cash": ev.transaction_cash}
                           for ev in evs if isinstance(ev, UnallocatedSale)]
        rows.append({
            "kind": "lots",
            "symbol": symbol,
            "account": account,
            "qty": res["ending_qty"],
            "cost": res["ending_cost"],
            "cost_ccy": res["cost_ccy"],
            "realized_cumulative": res["realized_pnl"],
            **({"realized_issues": realized_issues, "realized_cumulative_exact": None}
               if realized_issues else {}),
            "method": res["method"],
        })

    bals = rm.account_balances(entries, cutoff, currencies) if balance_accounts else {}
    for account, label in sorted(balance_accounts.items()):
        for ccy, amount in sorted((bals.get(account) or {}).items()):
            if amount == 0:
                continue
            rows.append({
                "kind": "balance",
                "symbol": label,
                "account": account,
                "qty": None,
                "cost": amount,
                "cost_ccy": ccy,
                "realized_cumulative": ZERO,
                "method": None,
                # 快照类没有行情价，「所用价的日期」= 最近一次月末净值断言
                # 的日期（见 _last_balance_asof 文档串）；从没断言过则 None
                "price_date": _last_balance_asof(entries, account, cutoff),
            })
    return _HoldingFacts(rows, frozenset(disposed), custom, tuple(group.realized_increment() for group in groups.values()))


def _value_holdings(facts, prices, rates, cutoff, unit_cost_map):
    day = cutoff - timedelta(days=1)
    valued = []
    for row in facts.rows:
        rate = rates.get(row["cost_ccy"], ZERO)
        if row["kind"] == "balance":
            valued.append(dict(row, ccy=base_of(rates), market_value=row["cost"] * rate, unrealized=ZERO))
            continue
        quote = unit_cost_map.get(row["account"], (None, None))[0]
        binding = facts.listings.get((row["account"], row["symbol"]))
        if binding is not None:
            quote = binding.meta["measurement_currency"] if measurement_start(binding) <= day else None
        price_date, px = _price_at_dated(prices, row["symbol"], quote, day) if quote else (None, None)
        if binding is not None and (price_date is None or price_date < valuation_price_floor(day)
                                    or rates.get(quote, ZERO) <= ZERO):
            price_date, px = None, None
        mv = row["qty"] * px * rates.get(quote, ZERO) if px is not None else None
        unrealized = mv - row["cost"] * rate if mv is not None else None
        valued.append(dict(row, ccy=base_of(rates), market_value=mv, unrealized=unrealized, price_date=price_date))
    return valued


def lot_costs(entries, cutoff, method=lots.WEIGHTED_AVERAGE, *, currencies=()):
    """{(账户, 标的): 批次法期末成本 或 None}——台账「批次法成本」勾稽列的
    唯一实现（`scripts/webapp.py:build_registers` 与
    `scripts/export_registers.py:investments_sheet` 共用同一份，坑 19）。

    与 `holdings()` 走同一条事实流（instrument_events → lots.run），只取
    `ending_cost` 一个数：台账要的是「按政策成本法重放出来的成本」，与账面
    成本（postings 的 qty×cost 加总）之差即勾稽差异。**差异非零不是错误**，
    是数据源结转口径与政策成本法口径的差，见 docs/accounting-policy.md
    「投资成本法」。

    `cutoff` 不含当日（同 `holdings()` / `account_balances` 口径）。
    引擎报错（超卖等）的桶记 None——台账不该因为辅助账算不动就出不了表，
    该行列「—」比整本工作簿崩掉有用。
    """
    events, _, _, _ = _scan_events(entries, currencies, cutoff)
    out = {}
    for key, evs in events.items():
        try:
            out[key] = lots.run(evs, method)["ending_cost"]
        except lots.LotError:
            out[key] = None
    return out


def unit_cost_positions(entries, as_of, account, adjustment_account):
    """Return ((commodity, units, cost, cost_currency), ...) and the adjustment.

    Include postings through as_of, in ledger order, and return nonzero positions
    sorted by commodity. Adjustment amounts are already in the functional currency.
    """
    held = defaultdict(Decimal)
    costs = defaultdict(Decimal)
    cost_currencies = {}
    adjustment = ZERO
    for entry in entries:
        if not isinstance(entry, Transaction) or entry.date > as_of:
            continue
        for posting in entry.postings:
            if posting.account == adjustment_account:
                adjustment += posting.units.number
            if posting.account != account:
                continue
            units = posting.units
            if units.number == 0 and posting.cost is None:
                # Dividend marker legs must not replace an existing cost currency.
                continue
            held[units.currency] += units.number
            currency, cost = rm.cost_ccy_num(posting)
            costs[units.currency] += cost
            cost_currencies[units.currency] = currency
    return tuple(
        (commodity, units, costs[commodity], cost_currencies[commodity])
        for commodity, units in sorted(held.items()) if units != 0
    ), adjustment


def allocation(entries, rates, cutoff):
    """截至 cutoff（不含当日）的资产大类占比。

    分组完全复用 core/report_model.py 的口径原语（bs_asset_group +
    BS_ASSET_ORDER + cn_map + account_balances + to_cny）——不重新发明
    分组规则，这是坑 19「口径唯一实现」纪律的直接应用：report_model 改了
    分组，这里自动跟着改，不会分叉。

    返回 [{group, cny, share}, ...]，share 是 Decimal 且 Σshare 恒等于 1：
    每组先按 cny/total 量化到 SHARE_EXP（百万分之一）精度，量化产生的尾差
    整体并入 **市值最大的组**（不打散到每组，保持可复算）。总资产为 0 时
    （空账本）不做归一，各组 share 原样为 0。
    """
    currencies = tuple(rates)
    cn = rm.cn_map(entries)
    bals = rm.account_balances(entries, cutoff, currencies)

    totals: dict = {}
    for account, bal in bals.items():
        if not account.startswith("Assets") or not any(bal.values()):
            continue
        l1, _l2 = cn.get(account, ("", ""))
        group = rm.bs_asset_group(l1)
        totals[group] = totals.get(group, ZERO) + rm.to_cny(bal, rates, currencies)

    order = [g for g in rm.BS_ASSET_ORDER if g in totals]
    order += sorted(g for g in totals if g not in order)
    groups = [(g, totals[g]) for g in order]
    total = sum((cny for _, cny in groups), ZERO)
    if total == 0 or not groups:
        return [{"group": g, "cny": cny, "share": ZERO} for g, cny in groups]

    shares = []
    with localcontext() as ctx:
        ctx.prec = 60
        for g, cny in groups:
            share = (cny / total).quantize(SHARE_EXP, rounding=ROUND_HALF_UP)
            shares.append([g, cny, share])
    residual = Decimal("1") - sum(s for _, _, s in shares)
    if residual != 0:
        idx_max = max(range(len(shares)), key=lambda i: shares[i][1])
        shares[idx_max][2] += residual
    return [{"group": g, "cny": cny, "share": share} for g, cny, share in shares]


def _month_bounds(month: str):
    y, m = int(month[:4]), int(month[5:7])
    start = date(y, m, 1)
    end = date(y + 1, 1, 1) if m == 12 else date(y, m + 1, 1)
    return start, end


def _external_flow_cny(entry, balance_accounts, month_rates, used_currencies=None, *, excluded=(), custom=()):
    """一笔分录里跨越"投资科目子树"边界的净流入（CNY，折算用当月月末汇率）。

    两端都在子树内（内部买卖/换汇）→ 0；子树外一侧全是 Income/Expenses
    （质押收益、手续费、账户内轧差）→ 0（有机增值，已在市值里）；
    否则子树外有真正的 Assets/Equity 对手方 → 子树内各 posting 按成本归集
    折算 CNY 之和即为本次净流入（银行转入为正、抽离为负）。
    """
    from core.domain.investment_facts import InvestmentSourceError, external_reward_amount
    reward = external_reward_amount(entry)
    if reward is not None:
        amount, ccy = reward
        if used_currencies is not None and amount:
            used_currencies.add(ccy)
        if not month_rates.get(ccy) or month_rates[ccy] <= 0:
            if used_currencies is not None:
                return ZERO  # The covered view suppresses the whole monthly return.
            raise InvestmentSourceError('非现金奖励原币缺少可核验的本位币汇率')
        return amount * month_rates[ccy]
    inside, outside = [], []
    for p in entry.postings:
        if p.units is None:
            continue
        included = _in_universe(p.account, balance_accounts) or (p.account, p.units.currency) in custom
        (inside if p.account not in excluded and included else outside).append(p)
    if not inside or not outside:
        return ZERO
    if all(p.account.startswith(("Income", "Expenses")) for p in outside):
        return ZERO
    total = ZERO
    for p in inside:
        ccy, num = rm.cost_ccy_num(p)
        if used_currencies is not None and num:
            used_currencies.add(ccy)
        total += num * month_rates.get(ccy, ZERO)
    return total


def _portfolio_cash_cny(entries, cutoff, rates, balance_accounts, used_currencies=None):
    """Cash/receivables in the same boundary used for external cash flows.

    Only native fiat units count here, never securities' cost conversions or
    FV adjustment siblings. Snapshot account balances are already in holdings.
    """
    total = ZERO
    native = {}
    for entry in entries:
        if (not isinstance(entry, Transaction) or entry.date >= cutoff
                or FV_AUTO_TAG in (entry.tags or ())):
            continue
        for posting in entry.postings:
            units = posting.units
            if (units is not None and units.currency in rates
                    and _in_universe(posting.account, balance_accounts)
                    and posting.account not in balance_accounts
                    and not is_fvadj(posting.account)):
                total += units.number * rates[units.currency]
                if used_currencies is not None:
                    native[units.currency] = native.get(units.currency, ZERO) + units.number
    if used_currencies is not None:
        used_currencies.update(ccy for ccy, balance in native.items() if balance)
    return total


def _return_month(month, start, end, opening, closing, cash, flows, rate_issue, excluded):
    """Modified Dietz over one matched valuation and external-flow scope."""
    def valuation(rows, cash_value):
        selected = [row for row in rows if row[0] not in excluded]
        value = sum((amount for _, amount, _, _ in selected if amount is not None), ZERO) + cash_value
        notes = dict.fromkeys(issue for _, _, _, issue in selected if issue)
        used = {currency for _, _, currency, _ in selected if currency}
        return value, '；'.join(notes), used

    cash_open, cash_close, cash_currencies = cash
    mv_b, opening_issue, opening_currencies = valuation(opening, cash_open)
    mv_e, closing_issue, closing_currencies = valuation(closing, cash_close)
    flow_sum = sum((value for _, value, _ in flows), ZERO)
    total_days = (end - start).days
    with localcontext() as ctx:
        ctx.prec = 60
        weighted = sum(((Decimal((end - on).days) / Decimal(total_days)) * value
                        for on, value, _ in flows if value), ZERO)
    denom = mv_b + weighted
    issue = '；'.join(filter(None, (f'期初 {opening_issue}' if opening_issue else None,
                                    f'期末 {closing_issue}' if closing_issue else None))) or None
    if not issue and rate_issue is not None:
        used = cash_currencies | opening_currencies | closing_currencies
        used.update(currency for _, _, currencies in flows for currency in currencies)
        issue = rate_issue(month, used)
    r = None
    if not issue:
        if denom <= 0:
            issue = "分母非正（大额抽离），Modified Dietz 不适用"
        else:
            with localcontext() as ctx:
                ctx.prec = 60
                r = (mv_e - mv_b - flow_sum) / denom
    return dict(month=month, start=start, end=end, mv_begin=mv_b, mv_end=mv_e,
                flow=flow_sum, r=r, note=issue)


def monthly_returns(entries, prices, rates, months, method=lots.WEIGHTED_AVERAGE,
                    *, unit_cost_map=None, balance_accounts=None, cutoffs=None,
                    position_coverage=None, rate_coverage=None, holdings_at=None, excluded_nav=(), _facts_at=None):
    """Use one observation series and the same formula for each investment scope."""

    unit_cost_map = unit_cost_map or {}
    balance_accounts = balance_accounts or {}
    transactions = defaultdict(list)
    custom = listing_registrations(entries)
    for entry in entries:
        if isinstance(entry, Transaction) and FV_AUTO_TAG not in (entry.tags or ()):
            transactions[entry.date.strftime('%Y-%m')].append(entry)

    def positions(cutoff, month_rates):
        if holdings_at is not None:
            rows = holdings_at(cutoff)
        elif _facts_at is not None:
            rows = _value_holdings(_facts_at(cutoff, frozenset(month_rates)),
                                   prices, month_rates, cutoff, unit_cost_map)
        else:
            rows = holdings(entries, prices, month_rates, cutoff, method, unit_cost_map=unit_cost_map,
                            balance_accounts=balance_accounts)
        day = cutoff - timedelta(days=1)
        def basis(row):
            if position_coverage:
                return position_coverage(row, day, month_rates)
            missing_custom = ((row['account'], row['symbol']) in custom and row['qty']
                              and row['market_value'] is None)
            return row['market_value'], None, f"{day} {row['symbol']} 缺行情或汇率" if missing_custom else None

        return [(row['account'], *basis(row)) for row in rows]

    def flow(entry, month_rates, excluded=()):
        used = set() if rate_coverage is not None else None
        value = _external_flow_cny(entry, balance_accounts, month_rates, used, excluded=excluded, custom=custom)
        return entry.date, value, used or ()

    full, comparable = [], []
    for month in months:
        start, calendar_end = _month_bounds(month)
        end = cutoffs[month] if cutoffs is not None else calendar_end
        month_rates = rates(month)
        opening, closing = positions(start, month_rates), positions(end, month_rates)
        used_cash = set()
        # All snapshot accounts are valued in holdings. They are already
        # outside the separate brokerage cash and receivables subtotal.
        cash = (_portfolio_cash_cny(entries, start, month_rates, balance_accounts, used_cash if rate_coverage else None),
                _portfolio_cash_cny(entries, end, month_rates, balance_accounts, used_cash if rate_coverage else None),
                used_cash)
        booked = tuple(entry for entry in transactions[month] if entry.date < end)
        full_flows = tuple(flow(entry, month_rates) for entry in booked)
        full.append(_return_month(month, start, end, opening, closing, cash, full_flows, rate_coverage, ()))
        if excluded_nav:
            subset_flows = tuple(flow(entry, month_rates, excluded_nav)
                                 if any(posting.account in excluded_nav for posting in entry.postings) else previous
                                 for entry, previous in zip(booked, full_flows, strict=True))
            comparable.append(_return_month(month, start, end, opening, closing, cash,
                                            subset_flows, rate_coverage, excluded_nav))

    result = {'months': full, 'twr': time_weighted_return(full)}
    if comparable:
        result['comparable'] = {'months': comparable, 'twr': time_weighted_return(comparable)}
    return result


def time_weighted_return(months) -> Optional[Decimal]:
    if not months or any(row["r"] is None for row in months):
        return None
    with localcontext() as ctx:
        ctx.prec = 60
        product = Decimal("1")
        for row in months:
            product *= Decimal("1") + row["r"]
        return product - Decimal("1")
