"""Root-bound production fair-value measurement."""
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path

from core.journal.core.data import Balance, Open, Transaction
from core.domain import policy_rules as policy
from core.domain import accounting_policy
from core.contracts.period import month_last_day, month_seq
from core.domain.market_prices import exchange_rates as build_rates, price_at, price_map

AUTO_TAG = "fv-auto"
POSITION_FIELD = "valuation_position"
SYMBOL_FIELD = "valuation_symbol"
D01 = Decimal("0.01")
CRYPTO_PREFIX = "Assets:Intangible"


def settings(pol):
    return {
        "first_month": policy.get("fair_value.first_month", "2026-07", pol),
        "pnl": policy.get("fair_value.pnl_account", "Income:FairValueChange", pol),
        "unit_cost": accounting_policy.unit_cost(pol),
        "snapshot": accounting_policy.snapshot(pol),
        "window_days": policy.get("fair_value.snapshot_window_days", 5, pol),
        "crypto_measurement": accounting_policy.crypto_measurement(pol),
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


def _generated(entry):
    return isinstance(entry, Transaction) and AUTO_TAG in (entry.tags or ())


def _entry_identity(entry):
    from core.journal.parser import printer

    return printer.format_entry(entry).strip()


def _check_prior_editions(root, anchor, starts, *, files):
    """A later edition cannot absorb a missing already-issued adjustment."""
    if anchor is None:
        return
    anchor_month, recent = anchor
    boundaries = {day.strftime('%Y-%m') for day in starts.values() if day.strftime('%Y-%m') <= anchor_month}
    earlier = {month: files.previous_fair_value(root, month) for month in boundaries}
    for account, day in starts.items():
        prior = earlier.get(day.strftime('%Y-%m'))
        if prior is None:
            continue
        prior_month, book = prior
        through = month_last_day(prior_month)
        def records(book):
            return Counter(_entry_identity(entry) for entry, _ in book.records
                           if _generated(entry) and entry.date <= through
                           and any(posting.account == account for posting in entry.postings))
        if records(book) - records(recent):
            raise ValueError(f'{anchor_month} 的 {account} 未承接 {prior_month} 原发行公允价值调整，请先更正后续报表。')


def _carry_forward(current, anchor, scope, starts, accounts):
    """Keep booked history and restore only an identified pre-registration omission."""
    kept, historical, carry = [], [], defaultdict(Decimal)
    for entry, original in current.records:
        if not _generated(entry) or entry.date < scope:
            kept.append(original)
        if _generated(entry) and entry.date < scope:
            historical.append(entry)
    if anchor is not None:
        month, frozen = anchor
        end = month_last_day(month)
        frozen_by_account = defaultdict(list)
        live_by_account = defaultdict(list)
        for entry, original in frozen.records:
            if _generated(entry) and entry.date <= end:
                for posting in entry.postings:
                    if posting.account in accounts:
                        frozen_by_account[posting.account].append((entry, original))
        for entry in historical:
            if entry.date <= end:
                for posting in entry.postings:
                    if posting.account in accounts:
                        live_by_account[posting.account].append(entry)
        for account, records in frozen_by_account.items():
            present = Counter(map(_entry_identity, live_by_account[account]))
            expected = Counter(_entry_identity(entry) for entry, _ in records)
            if present - expected:
                raise ValueError(f'{month} 的 {account} 历史计量分录与正式发行不一致，请先核对原期间。')
            missing = expected - present
            for entry, original in records:
                identity = _entry_identity(entry)
                if not missing[identity]:
                    continue
                if (missing[identity] != 1 or expected[identity] != 1 or account not in starts
                        or entry.date >= starts[account] or any(other.date == entry.date for other in live_by_account[account])
                        or len(entry.postings) != 2):
                    raise ValueError(f'{month} 的 {account} 缺少可唯一恢复的原发行计量分录。')
                historical.append(entry)
                kept.append(original)
                missing[identity] -= 1
    for entry in historical:
        for posting in entry.postings:
            if posting.account in accounts and hasattr(posting.units, 'number'):
                carry[(posting.account, posting.units.currency)] += posting.units.number
    return kept, carry, historical


def _shared_owner_carry(historical, entries, anchor, owners, scope, functional):
    """Recognize opening components only when their retained vouchers prove ownership."""
    if anchor is None or not owners:
        return {}
    through = month_last_day(anchor[0])
    frozen_accounts = {posting.account for entry, _ in anchor[1].records
                       if _generated(entry) and entry.date <= through for posting in entry.postings}
    unproved = {posting.account for entry in entries
                if isinstance(entry, Transaction) and entry.date < scope and not _generated(entry)
                for posting in entry.postings if posting.account in owners}
    result = defaultdict(lambda: defaultdict(Decimal))
    for entry in historical:
        position = (entry.meta or {}).get(POSITION_FIELD)
        for posting in entry.postings:
            account = posting.account
            if account not in owners:
                continue
            if (entry.date > through or not isinstance(position, str) or position not in owners[account]
                    or posting.units.currency != functional or posting.cost is not None or posting.price is not None
                    or len(entry.postings) != 2):
                unproved.add(account)
            else:
                result[account][position] += posting.units.number
    return {account: amounts for account, amounts in result.items()
            if account in frozen_accounts and account not in unproved}


def _append_unit_cost_entry(lines, day, adjustment, pnl, name, cumulative, delta, functional, *, position=None, symbol=None):
    if not delta:
        return
    lines.append(
        f'{day.isoformat()} * "公允价值变动确认" '
        f'"{name} FVTPL 月末计量（累计调整 {cumulative} {functional}）" #fv-auto'
    )
    if position is not None:
        lines.append(f"  {POSITION_FIELD}: {json.dumps(position)}")
    if symbol is not None:
        lines.append(f"  {SYMBOL_FIELD}: {json.dumps(symbol)}")
    lines.extend([
        f"  {adjustment}   {delta} {functional}",
        f"  {pnl}",
        "",
    ])
    print(f"{day} {name}: 累计调整 {cumulative} {functional}，本月计提 {delta} {functional}")


def run(root, month=None, *, files, from_month=None, history_root=None,
        missing_policy=None, missing_currencies=None):
    """Measure and write fair value for the explicitly selected ledger."""
    root = Path(root)
    target = month or date.today().isoformat()[:7]
    cfg, ccys = _configuration(root,policy_files=files.policy_files,missing_policy=missing_policy,
                              missing_currencies=missing_currencies)
    functional = accounting_policy.base_of(ccys)
    first_month = cfg["first_month"]
    pnl_acct = cfg["pnl"]
    unit_cost = cfg["unit_cost"]
    snapshot = cfg["snapshot"]
    window_days = cfg["window_days"]
    crypto_measurement = cfg["crypto_measurement"]

    entries, _ = files.ledger(root, tolerate_balance=True)
    requested = from_month or target
    authority = root if history_root is None else history_root
    entries = files.valuation_entries(authority, requested, entries, files.policy_files.optional_projection(root) or {})
    declared = accounting_policy.unit_cost({}, entries)
    dynamic_starts = {entry.account: accounting_policy.measurement_start(entry) for entry in entries
                      if isinstance(entry, Open) and (entry.meta or {}).get('measured_position')}
    starts = {base: dynamic_starts[adj] for base, (_, adj) in declared.items() if base not in unit_cost}
    unit_cost = {**declared, **unit_cost}
    prices = price_map(entries)
    previous_adjustments = {adj: starts[base] for base, (_, adj) in unit_cost.items() if base in starts}
    owners = defaultdict(set)
    for base, (_, adjustment) in unit_cost.items():
        owners[adjustment].add(base)
    shared_owners = {account: bases for account, bases in owners.items() if len(bases) > 1}
    adjusted_accounts = owners.keys() | set(snapshot)
    anchor = files.previous_fair_value(authority, requested) if adjusted_accounts else None
    mutable = requested if anchor is not None else first_month
    months = list(month_seq(max(first_month, mutable), target))
    mutable_day = date.fromisoformat(mutable + '-01')
    _check_prior_editions(authority, anchor, previous_adjustments, files=files)
    # A later owner's start cannot prove a missing shared voucher was omitted
    # before registration: the voucher may have belonged to another owner.
    restorable = {adj: start for adj, start in previous_adjustments.items() if adj not in shared_owners}
    current = files.current_fair_value(root)
    kept, carry, historical = _carry_forward(current, anchor, mutable_day, restorable, adjusted_accounts)
    shared_carry = _shared_owner_carry(historical, entries, anchor, shared_owners, mutable_day, functional)
    rates_cache = {}

    def rates(month):
        if month not in rates_cache:
            end = month_last_day(month) + timedelta(days=1)
            from core.currency_coverage import reporting_currencies
            rates_cache[month] = build_rates(entries, end, reporting_currencies(entries, ccys, end))
        return rates_cache[month]

    lines = [
        ";; 本文件由 scripts/fair_value.py 自动生成，勿手改",
        f";; FVTPL 月末公允价值确认（{functional} 计量）：",
        ";;   单位成本模式 → FVAdj 兄弟科目 ↔ 公允价值变动损益",
        ";;   净值快照模式 → 持仓账户自身 ↔ 公允价值变动损益",
        "",
    ]

    if current.header:
        lines = [current.header, ""]
    for original in kept:
        lines.extend((original, ""))

    # ---- 单位成本模式 ----
    # A pool with unattributed history has one opening balance, even when zero.
    pooled_targets = {account: defaultdict(Decimal) for account in shared_owners
                      if (account, functional) in carry and account not in shared_carry}
    shared_vouchers = defaultdict(list)
    for base, (quote, adj_acct) in unit_cost.items():
        if crypto_measurement == "cost" and base.startswith(CRYPTO_PREFIX):
            print(f"跳过 {base}：加密资产按成本法计量，不做月末重计量")
            continue
        name = base.split(":")[-1]
        pool = pooled_targets.get(adj_acct)
        prev = (shared_carry.get(adj_acct, {}).get(base, Decimal(0)) if adj_acct in shared_owners
                else carry.get((adj_acct, functional), Decimal(0)))
        for month in months:
            me = month_last_day(month)
            if base in starts and me < starts[base]:
                continue
            r = rates(month)
            held = {}      # 商品/币种 → 单位数
            cost_ccy = {}  # 币种 → 成本金额
            for e in entries:
                if not isinstance(e, Transaction) or e.date > me:
                    continue
                for p in e.postings:
                    if p.account != base:  # FVAdj 是兄弟科目，天然排除
                        continue
                    u = p.units
                    if u.number == 0 and p.cost is None:
                        continue
                    held[u.currency] = held.get(u.currency, Decimal("0")) + u.number
                    if p.cost is not None:
                        cost_ccy[p.cost.currency] = (
                            cost_ccy.get(p.cost.currency, Decimal("0"))
                            + u.number * p.cost.number
                        )
                    else:
                        cost_ccy[u.currency] = (
                            cost_ccy.get(u.currency, Decimal("0")) + u.number
                        )
            market_ccy = {}  # 币种 → 市值金额
            for c, units in held.items():
                if units == 0:
                    continue
                if c in r:
                    market_ccy[c] = market_ccy.get(c, Decimal("0")) + units
                else:
                    px = price_at(prices, c, quote, me)
                    assert px is not None, f"{me} 缺 {c}/{quote} 价格"
                    market_ccy[quote] = market_ccy.get(quote, Decimal("0")) + units * px

            def converted(amounts, r=r, me=me):
                total = Decimal("0")
                for c, v in amounts.items():
                    assert r.get(c, 0) > 0, f"{me} 缺 {c}→{functional} 汇率"
                    total += v * r[c]
                return total

            cum = (converted(market_ccy) - converted(cost_ccy)).quantize(D01)
            if pool is not None:
                # Sum the cent-rounded owner targets, as in the report proof.
                pool[me] += cum
            else:
                if adj_acct in shared_owners:
                    symbols = [symbol for symbol in held if symbol not in r]
                    shared_vouchers[me].append((adj_acct, name, cum, cum - prev, base,
                                                symbols[0] if len(symbols) == 1 else None))
                else:
                    _append_unit_cost_entry(lines, me, adj_acct, pnl_acct, name, cum, cum - prev, functional)
                prev = cum

    for adj_acct, targets in pooled_targets.items():
        name = adj_acct.split(":")[-1] + " 共享"
        prev = carry[(adj_acct, functional)]
        for me, cum in sorted(targets.items()):
            shared_vouchers[me].append((adj_acct, name, cum, cum - prev, None, None))
            prev = cum
    for me, vouchers in sorted(shared_vouchers.items()):
        for adjustment, label, cumulative, delta, position, symbol in vouchers:
            _append_unit_cost_entry(lines, me, adjustment, pnl_acct, label, cumulative, delta, functional,
                                    position=position, symbol=symbol)

    # ---- 净值快照模式 ----
    snaps = {}
    for e in entries:
        if isinstance(e, Balance) and e.account in snapshot:
            snaps.setdefault(e.account, []).append(
                (e.date, e.amount.currency, e.amount.number)
            )
    for acct, cname in snapshot.items():
        cum = {ccy: amount for (account, ccy), amount in carry.items() if account == acct}
        for month in months:
            me = month_last_day(month)
            window = sorted(
                (d, c, n)
                for (d, c, n) in snaps.get(acct, [])
                if me < d <= me + timedelta(days=window_days)
            )
            if not window:
                continue
            book = {}  # 调整前账面值（剔除自身生成分录）
            for e in entries:
                if not isinstance(e, Transaction) or e.date > me:
                    continue
                if AUTO_TAG in (e.tags or ()):
                    continue
                for p in e.postings:
                    if p.account != acct:
                        continue
                    book[p.units.currency] = (
                        book.get(p.units.currency, Decimal("0")) + p.units.number
                    )
            seen = {}  # 每币种取窗口内最早一条快照
            for d, c, n in window:
                seen.setdefault(c, n)
            for c, snap in seen.items():
                carrying = book.get(c, Decimal("0")) + cum.get(c, Decimal("0"))
                delta = (snap - carrying).quantize(D01)
                if delta == 0:
                    continue
                cum[c] = cum.get(c, Decimal("0")) + delta
                lines += [
                    f'{me.isoformat()} * "公允价值变动确认" '
                    f'"{cname} 月末净值快照计量（快照 {snap} {c}）" #fv-auto',
                    f"  {acct}   {delta} {c}",
                    f"  {pnl_acct}",
                    "",
                ]
                print(f"{me} {cname}: 快照 {snap} {c} − 账面 {carrying} = 计提 {delta} {c}")

    out = files.fair_value(root, "\n".join(lines) + "\n")
    # 路径属调试级（任务日志两级，见 core/runs.py「日志两级」）
    from core.contracts.run_logging import debug_lines
    print(debug_lines(f"公允价值分录 → {out}"))
    return out
