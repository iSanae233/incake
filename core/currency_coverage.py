"""Common monetary-currency coverage gates; commodities are not fiat columns."""
import calendar
from collections import Counter, defaultdict
from datetime import date, timedelta
from fractions import Fraction
import os
from pathlib import Path
from decimal import Decimal
import re

from core.journal.core import data
from core.domain import market_prices, policy_rules as policy
from core.domain.accounting_policy import base_of
from core import prices_refresh
from core.reporting_integrity import (
    NATIVE_FUNDING_META, _posted_funding, dated_monetary_legs, legal_tender, monetary_legs, reporting_currencies, required,
)


class CurrencyCoverageError(ValueError):
    pass


def monetary_currencies(txn):
    return required((txn,), ())


def _cash_postings(txn, accounts):
    return tuple(p for p in txn.postings if p.account in accounts and getattr(p.units, "currency", None))


def _cash_amounts(postings):
    totals = defaultdict(Fraction)
    for posting in postings:
        totals[(posting.account, posting.units.currency)] += Fraction(posting.units.number)
    return dict(totals)


def _cash_exchange(txn, cash):
    from core.journal.core import interpolate
    from core.journal.parser.options import OPTIONS_DEFAULTS

    if len(cash) != len(txn.postings) or len(cash) != 2:
        return False
    left, right = cash
    priced = [p for p in cash if p.price is not None]
    if (left.account != right.account or left.units.currency == right.units.currency
            or (left.units.number < 0) == (right.units.number < 0) or len(priced) != 1):
        return False
    payer = priced[0]
    other = next(p for p in cash if p is not payer)
    if (payer.price.currency != other.units.currency or not payer.price.number.is_finite()
            or payer.price.number <= 0):
        return False
    residual = interpolate.compute_residual(txn.postings)
    return residual.is_small(interpolate.infer_tolerances(txn.postings, OPTIONS_DEFAULTS))


def _statement_exchange(txn, wallet):
    ""
    cash = _cash_postings(txn, {wallet})
    if _cash_exchange(txn, cash):
        return True
    fees = [p for p in txn.postings if p.account != wallet]
    if len(cash) != 3 or len(fees) != 1:
        return False
    fee = fees[0]
    if (not fee.account.startswith("Expenses:") or fee.cost is not None or fee.price is not None
            or not getattr(fee.units, "currency", None) or fee.units.number <= 0):
        return False
    matches = [p for p in cash if p.price is None and p.cost is None
               and p.units.currency == fee.units.currency and p.units.number == -fee.units.number]
    if not matches:
        return False
    exchange = tuple(p for p in cash if p is not matches[0])
    payment = next((p for p in exchange if p.units.currency == fee.units.currency), None)
    return (payment is not None and payment.units.number < 0
            and _cash_exchange(txn._replace(postings=exchange), exchange))


def _statement_sources(bundle, month, wallets):
    """Read the bound source rows and their period closing receipts together."""
    from core.journal.parser import parser
    from core.contracts.period import month_last_day
    from core.contracts.source_formats import BALANCE_BASIS_META, BALANCE_WISE_STATEMENT
    from core.domain.wise_funding_facts import statement_purchase_evidence, statement_refund_evidence, statement_rows

    start = date.fromisoformat(f"{month}-01")
    cutoff = month_last_day(month) + timedelta(days=1)
    result = {}
    for group in bundle["groups"]:
        if group["channel"] != "wise":
            continue
        captures = []
        receipts = {}
        for record, text in zip(group["identity_records"], group["entries"], strict=True):
            entries, errors, _ = parser.parse_string(text)
            if errors or len(entries) != 1:
                continue
            entry = entries[0]
            meta = entry.meta or {}
            if (record and isinstance(entry, data.Transaction) and start <= entry.date < cutoff
                    and (rows := statement_rows(entry))):
                captures.append((record, entry, rows))
            if (isinstance(entry, data.Balance) and entry.date == cutoff
                    and meta.get(BALANCE_BASIS_META) == BALANCE_WISE_STATEMENT
                    and re.fullmatch("[0-9a-f]{64}", str(meta.get("wise_statement_receipt") or ""))):
                key = (entry.account, entry.amount.currency)
                opening = meta.get("wise_statement_opening")
                if getattr(opening, "currency", None) == entry.amount.currency:
                    receipts.setdefault(key, []).append(entry.amount.number - opening.number)
        if not receipts:
            continue
        row_uses = Counter(row for _, _, rows in captures for row in rows)
        covered = defaultdict(Fraction)
        purchases, refunds = defaultdict(list), Counter()
        for _, entry, _ in captures:
            for key, amount in _cash_amounts(_cash_postings(entry, {account for account, _ in receipts})).items():
                covered[key] += amount
            meta = entry.meta
            if meta.get("wise_statement_event") == "purchase":
                purchases[meta.get("wise_statement_ref")].append(entry)
            if meta.get("wise_statement_event") == "full_refund":
                refunds[meta.get("wise_refund_of")] += 1
        for record, entry, rows in captures:
            meta = entry.meta
            event = meta.get("wise_statement_event")
            if event not in ("purchase", "full_refund", "conversion"):
                continue
            result[record] = None
            if any(row_uses[row] != 1 for row in rows):
                continue
            if event == "conversion":
                candidates = [wallet for wallet in wallets if _statement_exchange(entry, wallet)]
                if len(candidates) != 1:
                    continue
                account = candidates[0]
            elif event == "full_refund":
                reference = meta.get("wise_refund_of")
                candidates = purchases.get(reference, ())
                if len(candidates) != 1 or refunds[reference] != 1:
                    continue
                original = candidates[0]
                if (not statement_refund_evidence(entry, original)
                        or any(row_uses[row] != 1 for row in statement_rows(original))):
                    continue
                account = original.meta["wise_funding_account"]
            else:
                if not statement_purchase_evidence(entry):
                    continue
                account = meta["wise_funding_account"]
            vector = _cash_amounts(_cash_postings(entry, {account}))
            if account in wallets and vector and all(receipts.get(key) == [covered[key]] for key in vector):
                result[record] = (entry.date, event, meta.get("wise_statement_ref"), rows, vector)
    return result


def source_funding(root, txns, index, *, currencies, policy_files):
    """Find proved cash in v2 captures for amounts outside the report domain."""
    if not index or index["version"] != 2:
        return {}
    from core.account_identity import generate
    from core.domain import decision_rules
    from core.domain.wise_funding_facts import projection, statement_purchase_evidence, statement_rows
    from core.review_inputs import account_catalog
    from core.source_membership import members

    declared = account_catalog(root, policy_files=policy_files)
    registered = {row["id"]: row for row in generate(root) if row["status"] == "active"
                  and row["source"]["kind"] == "channel"}
    tools, statement_sources = {}, {}
    for identity, bundle in index["sources"].items():
        descriptor = bundle["descriptor"]
        record = registered.get(descriptor.get("account_id"))
        if record is not None and record["source"]["channel"] == descriptor.get("channel_id"):
            tools[identity] = {account for account in record["beancount_accounts"]
                               if account in declared and declared[account]["available"]
                               and not declared[account]["technical"] and not declared[account]["structural"]
                               and declared[account]["role"] == "asset"
                               and declared[account]["transfer_currencies"] != []}
            if tools[identity] and descriptor["channel_id"] == "wise":
                statement_sources.update(_statement_sources(bundle, index["month"], tools[identity]))
    by_member = {record["record_id"]: tools.get(record["source_instance_id"], set())
                 for record in index["identity_manifest"]["source_records"]}
    reporting = set(currencies)
    admitted = {}
    for txn in txns:
        population = members(txn)
        if not population or not set(population) <= by_member.keys():
            continue
        outside = monetary_currencies(txn) - reporting
        if not outside or not outside <= legal_tender(txn.date):
            continue
        accounts = set().union(*(by_member[key] for key in population))
        cash = _cash_postings(txn, accounts)
        if not cash or any(
            p.cost is not None or not isinstance(p.units.number, Decimal) or not p.units.number.is_finite()
            or not p.units.number or p.units.currency not in legal_tender(txn.date)
            or str(txn.date) < declared[p.account].get("date", "")
            or declared[p.account]["currencies"] and p.units.currency not in declared[p.account]["currencies"]
            or declared[p.account]["transfer_currencies"] is not None
            and p.units.currency not in declared[p.account]["transfer_currencies"]
            for p in cash
        ):
            continue
        if not outside <= {p.units.currency for p in cash}:
            continue
        meta = txn.meta or {}
        vector = _cash_amounts(cash)
        event = meta.get("wise_statement_event")
        if (event in ("purchase", "full_refund", "conversion")
                or meta.get("wise_funding_source") == "period_statement"
                or any(member in statement_sources for member in population)):
            proof = statement_sources.get(population[0]) if len(population) == 1 else None
            if (proof == (txn.date, event, meta.get("wise_statement_ref"), statement_rows(txn), vector)
                    and (event == "full_refund"
                         or event == "purchase" and statement_purchase_evidence(txn)
                         or event == "conversion" and _statement_exchange(txn, cash[0].account))):
                admitted[population] = (outside, vector)
            continue
        facts = decision_rules.item_of(txn)
        context = decision_rules.context(facts, txn)
        payment = (len(cash) == 1 and cash[0].account == facts["account"]
                   and facts["counter_account"].startswith(("Income:", "Expenses:"))
                   and (context["safe_counter"] or context.get("_separate_fee")))
        split = (all(p.account == meta.get("wise_funding_account") for p in cash)
                 and bool(projection(txn)))
        if payment or split or _cash_exchange(txn, cash):
            admitted[population] = (outside, vector)
    return admitted


def native_funding_matches(txn, proof, reporting):
    """Retain only the original funded amounts and the proved outside currencies."""
    currencies, original = proof
    accounts = {account for account, _ in original}
    cash = _cash_postings(txn, accounts)
    return (monetary_currencies(txn) - set(reporting) <= currencies
            and all(p.cost is None and isinstance(p.units.number, Decimal) and p.units.number.is_finite()
                    for p in cash)
            and _cash_amounts(cash) == original)


def native_balance_basis(entries, cutoff):
    """Let the account book retain proved units when formal reports cannot convert them."""
    from core.domain.cashflow import cash_accounts
    cash = cash_accounts(entries)
    supported = set()
    retained = []
    for entry in entries:
        if not isinstance(entry, data.Transaction) or entry.date >= cutoff:
            retained.append(entry)
            continue
        funding = _posted_funding(entry, cash)
        if funding:
            supported.update(funding)
        else:
            retained.append(entry)
    from core.contracts.source_formats import BALANCE_BASIS_META, BALANCE_DERIVED
    return [entry for entry in retained if not (
        isinstance(entry, data.Balance)
        and (entry.meta or {}).get(BALANCE_BASIS_META) == BALANCE_DERIVED
        and (entry.account, entry.amount.currency) in supported
    )]


def missing_market_quotes(root, entries, month_end, *, policy_files, include_cost_holdings=False):
    """Monthly security and crypto price gaps on the supplied ledger snapshot."""
    from core.domain import accounting_policy, market_prices

    document = policy_files.optional_projection(root) or {}
    if month_end.strftime("%Y-%m") < accounting_policy.setting(document, "fair_value.first_month", "2026-07"):
        return ()
    currencies = reporting_currencies(entries, policy_files.currencies(root), month_end + timedelta(days=1))
    pairs = market_prices.valuation_pairs(entries, month_end, currencies,
                                         accounting_policy.unit_cost(document, entries, through=month_end),
                                         accounting_policy.crypto_measurement(document),
                                         include_cost_holdings=include_cost_holdings)
    return market_prices.missing_valuation_pairs(entries, month_end, pairs)


def valuation_currencies(entries, cutoff, currencies, document):
    """Include the quote units of measured positions and the selected NAV observations."""
    from core.domain import accounting_policy
    from core.domain.market_prices import valuation_pairs

    day = cutoff - timedelta(days=1)
    first_month = policy.get("fair_value.first_month", "2026-07", document)
    if day.strftime("%Y-%m") < first_month:
        return set()
    unit_cost = accounting_policy.unit_cost(document, entries, through=day)
    held = valuation_pairs(entries, day, currencies, unit_cost, accounting_policy.crypto_measurement(document))
    snapshot = accounting_policy.snapshot(document)
    window = day + timedelta(days=policy.get("fair_value.snapshot_window_days", 5, document))
    # The engine chooses the earliest observation for each account and currency.
    observations = {}
    for entry in sorted(entries, key=lambda entry: entry.date):
        if isinstance(entry, data.Balance) and entry.account in snapshot and day < entry.date <= window:
            observations.setdefault((entry.account, entry.amount.currency), entry.amount.number)
    return {quote for _, quote in held} | {currency for (_, currency), value in observations.items() if value}


def require_supported(root,entries,cutoff=None,*,currencies,additional=()):
    from core.matching_rules import cash_of
    available=set(currencies)
    needed=required(entries,cash_of(root),cutoff) | set(additional)
    missing=needed-available
    if missing:
        raise CurrencyCoverageError('实际资金或计价使用的币种尚未纳入列报范围：'
            +'、'.join(sorted(missing))+'；请由账本维护者在专业配置中补齐列报币种，再继续入账。')
    return needed


def require_rates(root,entries,cutoff,*,currencies,document=None):
    from core.domain.market_prices import exchange_rates
    configured = currencies
    currencies = reporting_currencies(entries, configured, cutoff)
    needed=require_supported(root,entries,cutoff,currencies=currencies,
                             additional=valuation_currencies(entries, cutoff, currencies, document or {}))
    rates=exchange_rates(entries,cutoff,currencies)
    missing=sorted(ccy for ccy in needed if not rates[ccy].is_finite() or rates[ccy]<=0)
    if missing:
        raise CurrencyCoverageError('缺少可核验的本位币汇率：'+'、'.join(missing)
            +'；本月报表尚未生成，请补齐正规行情来源后重出报表。')
    missing_fixings = missing_fixings_through(entries, configured, cutoff, document or {})
    if missing_fixings:
        day, codes = next(iter(missing_fixings.items()))
        raise CurrencyCoverageError(f"缺少 {day} 的{'、'.join(codes)}月末汇率，本月报表尚未生成。")
    return rates


def missing_native_fixings(entries, configured, cutoff):
    """New fiat needs a fixing in a month of activity or a carried position."""
    from core.contracts.period import month_last_day, month_seq
    from core.domain.cashflow import cash_accounts
    from core.report_model import cost_ccy_num

    scope = reporting_currencies(entries, configured, cutoff)
    added = set(scope) - set(configured)
    if not added:
        return {}
    cash = cash_accounts(entries)
    activity = defaultdict(set)
    changes = defaultdict(lambda: defaultdict(Decimal))
    for entry in entries:
        if entry.date >= cutoff:
            continue
        month = entry.date.strftime("%Y-%m")
        affected = {currency for _, currency, _ in monetary_legs((entry,), cash)} & added
        if affected:
            activity[month].update(affected)
        if isinstance(entry, data.Transaction):
            for posting in entry.postings:
                if (not posting.account.startswith(("Assets:", "Liabilities:"))
                        or not getattr(posting.units, "currency", None)):
                    continue
                currency, value = cost_ccy_num(posting)
                if currency in added and value:
                    changes[month][posting.account, currency] += value
    if not activity:
        return {}
    issues = {}
    positions = defaultdict(Decimal)
    through = (cutoff - timedelta(days=1)).strftime("%Y-%m")
    for month in month_seq(min(activity), through):
        day = month_last_day(month)
        if day >= cutoff:
            break
        for account_currency, value in changes.get(month, {}).items():
            positions[account_currency] += value
        wanted = activity[month] | {ccy for (_, ccy), amount in positions.items() if amount}
        missing = sorted(market_prices.missing_month_end_rates(entries, day, wanted, base_of(configured)))
        if missing:
            issues[day.isoformat()] = missing
    return issues


def missing_fixings_through(entries, configured, cutoff, document):
    from core.contracts.period import month_last_day
    from core.domain.cashflow import cash_accounts

    issues = missing_native_fixings(entries, configured, cutoff)
    opening = policy.get('fx.base_month', None, document)
    if opening and (day := month_last_day(opening)) < cutoff:
        currencies = required(entries, cash_accounts(entries), day + timedelta(days=1)) & set(configured)
        missing = market_prices.missing_month_end_rates(entries, day, currencies, base_of(configured))
        if missing:
            key = day.isoformat()
            issues[key] = sorted(missing | set(issues.get(key, ())))
    return issues


def ensure_historical_rates(root, entries, through, fetch, *, write_scope, files, policy_files, has_issued=None):
    ""
    root = Path(root)
    with write_scope(root):
        previous = files.read_prices(root)
        document = policy_files.optional_projection(root) or {}
        protected = (lambda month: has_issued(root, month)) if has_issued else (lambda month: False)
        added, text = _missing_historical_rates(root, entries, through, fetch, previous, document, protected)
        if added:
            updated = (previous or b"") + text.replace("\n", os.linesep).encode("utf-8")
            files.replace_prices_locked(root, previous, updated)
    return added


def _missing_historical_rates(root, entries, through, fetch, previous, pol, protected):
    cutoff = date(int(through[:4]) + (through[5:7] == '12'), int(through[5:7]) % 12 + 1, 1)
    configured = policy.currencies(pol)
    currencies = reporting_currencies(entries, configured, cutoff)
    valued = valuation_currencies(entries, cutoff, currencies, pol)
    base = base_of(configured)
    needed = require_supported(root, entries, cutoff, currencies=currencies, additional=valued) - {base}
    start = policy.get('fx.base_month', through, pol) or through
    if not isinstance(start, str) or len(start) != 7 or start > through:
        start = through
    native = missing_fixings_through(entries, configured, cutoff, pol)
    valuation_only = valued - set(configured)
    if valuation_only:
        day = cutoff - timedelta(days=1)
        missing = market_prices.missing_month_end_rates(entries, day, valuation_only, base)
        if missing:
            key = day.isoformat()
            native[key] = sorted(set(native.get(key, ())) | missing)
    from core.domain.cashflow import cash_accounts
    first_needed = {ccy: through for ccy in needed & set(configured)}
    for day, _, currency, _ in dated_monetary_legs(entries, cash_accounts(entries), cutoff):
        if currency in first_needed:
            first_needed[currency] = max(start, min(first_needed[currency], day.isoformat()[:7]))
    earliest_new = min(native, default=start)[:7]
    start = min(start, earliest_new)
    year, month = map(int, start.split('-'))
    existing = prices_refresh.parse_existing((previous or b"").decode("utf-8"))
    prices = [entry for entry in entries if isinstance(entry, data.Price)]
    prices.extend(market_prices.quote_entries(existing))
    added, groups = [], []
    while f'{year:04d}-{month:02d}' <= through:
        day = date(year, month, calendar.monthrange(year, month)[1])
        key = day.isoformat()
        wanted = {ccy for ccy, earliest in first_needed.items() if key[:7] >= earliest}
        wanted.update(native.get(key, ()))
        missing = sorted(market_prices.missing_month_end_rates(prices, day, wanted, base))
        if missing and key[:7] != through and protected(key[:7]):
            codes = "、".join(missing)
            raise CurrencyCoverageError(f"{key} 已发行期间缺少{codes}月末汇率，请先走更正流程。")
        if missing:
            if any(e.date == day and e.currency in missing and e.amount.currency == base for e in prices):
                raise CurrencyCoverageError(f"{key} 的月末汇率无效或互相冲突，请核对价格记录。")
            quotes = fetch(key, currencies=market_prices.reference_symbols(missing, base))
            try:
                rates = market_prices.fiat_quotes(quotes, missing, base)
            except ValueError as error:
                raise CurrencyCoverageError(f"{key} {error}，本月不能出表") from error
            rows = []
            for (ccy, quote), rate in rates.items():
                value = rate.quantize(Decimal("0.00000001"))
                if value <= 0:
                    raise CurrencyCoverageError(f"{day} {ccy}/{quote} 汇率超出支持的精度。")
                rows.append(f'{day} price {ccy}  {value:f} {quote}  ; auto historical FX\n')
                added.append((key, ccy))
            groups.append('\n' + ''.join(rows))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return added, ''.join(groups)
