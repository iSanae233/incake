"""Read-only presentation facts and supported partitions at a reporting date."""
from core.domain.accounting_policy import base_of
from datetime import date, timedelta
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from collections import defaultdict, Counter



from core.domain import prepayments
from core.domain.reporting_basis import applicable, twelve_month_end


def prepaid_service_parts(entries, cutoff, rates):
    """Remaining service value by benefit period from the posted contract."""
    from core.journal.core.data import Transaction

    horizon = twelve_month_end(cutoff - timedelta(days=1))
    recognized = Counter(
        (entry.meta.get("prepaid_source"), entry.date, posting.units.currency, -posting.units.number)
        for entry in entries if isinstance(entry, Transaction) and entry.date < cutoff
        and prepayments.EXPENSE_TAG in (entry.tags or ())
        for posting in entry.postings if posting.account == prepayments.ACCOUNT and posting.units.number < 0)
    parts = defaultdict(Decimal)
    for entry in entries:
        if not isinstance(entry, Transaction) or entry.date >= cutoff:
            continue
        for day, _, amount, terms in prepayments.releases(entry, date.max):
            key = (f"{terms['source_month']}/{terms['source_item']}", day, terms["currency"], amount)
            if recognized[key]:
                recognized[key] -= 1
                continue
            rate = rates.get(terms["currency"])
            if not rate:
                return {}
            parts["current" if day <= horizon else "noncurrent"] += amount * rate
    return parts


@dataclass(frozen=True)
class ValuationAdjustment:
    owners: tuple
    automatic: bool
    positions: dict | None
    held: tuple
    traded: tuple


def portfolio_components(entries, cutoff, currencies, rates, unit_cost, *, adjustments=None):
    """Compare cumulative engine amounts with booked adjustments; never allocate by weight."""
    from core.journal.core.data import Open, Transaction
    from core.domain.account_vocabulary import is_fvadj
    from core.domain.market_prices import price_at, price_map
    from core import report_model as rm

    zero = Decimal(0)
    cent = Decimal(".01")
    day = cutoff - timedelta(days=1)
    ccys = set(currencies)
    prices = price_map(entries)
    owners = defaultdict(list)
    for base, (_, adjustment) in unit_cost.items():
        owners[adjustment].append(base)
    postings = defaultdict(list)
    declared = set()
    for entry in entries:
        if entry.date >= cutoff:
            continue
        if isinstance(entry, Open):
            declared.add(entry.account)
            if is_fvadj(entry.account) or (entry.meta or {}).get("measured_position"):
                owners.setdefault(entry.account, [])
        if isinstance(entry, Transaction):
            for posting in entry.postings:
                if posting.units and posting.units.number:
                    postings[posting.account].append((entry, posting))
                    if is_fvadj(posting.account):
                        owners.setdefault(posting.account, [])

    out, values, held, traded = {}, {}, {}, {}
    for base, (quote, _) in unit_cost.items():
        quantities, costs, cash = (defaultdict(Decimal) for _ in range(3))
        for _, posting in postings[base]:
            ccy, value = rm.cost_ccy_num(posting)
            if ccy not in rates or rates[ccy] <= 0:
                break
            if posting.cost and posting.units.currency not in ccys:
                quantities[posting.units.currency] += posting.units.number
                costs[posting.units.currency] += value * rates[ccy]
            elif posting.cost is None and posting.units.currency in ccys:
                cash[posting.units.currency] += value * rates[ccy]
            else:
                break
        else:
            held[base] = tuple(symbol for symbol in costs if quantities[symbol] or costs[symbol])
            traded[base] = tuple(costs)
            if costs or cash:
                out[base] = dict(symbols=dict(costs), currencies=dict(cash))
            if base not in declared and not postings[base]:
                continue
            portfolio = {}
            for symbol, cost in costs.items():
                qty = quantities[symbol]
                price = price_at(prices, symbol, quote, day) if qty else zero
                if qty and (price is None or not rates.get(quote)):
                    break
                portfolio[symbol] = (qty * price * rates[quote] if qty else zero) - cost
            else:
                values[base] = portfolio

    for adjustment, bases in owners.items():
        recorded = postings[adjustment]
        automatic = (bool(bases) and all(
            "fv-auto" in (txn.tags or ()) and posting.cost is None and posting.price is None
            and posting.units.currency == base_of(currencies) for txn, posting in recorded))
        parts = None
        if automatic and all(base in values for base in bases):
            # The engine rounds cumulative value per owner, then writes the
            # monthly differences. Shared accounts add those booked totals.
            expected = sum((sum(values[base].values(), zero).quantize(cent) for base in bases), zero)
            actual = sum((posting.units.number for _, posting in recorded), zero)
            if expected == actual:
                parts = {}
                for base in bases:
                    amounts = values[base]
                    if amounts:
                        amounts = dict(amounts)
                        raw = sum(amounts.values(), zero)
                        largest = max(amounts, key=lambda symbol: (abs(amounts[symbol]), symbol))
                        amounts[largest] += raw.quantize(cent) - raw
                    parts.update({(base, symbol): amount for symbol, amount in amounts.items() if amount})
                combined = defaultdict(Decimal)
                for (_, symbol), amount in parts.items():
                    combined[symbol] += amount
                out[adjustment] = dict(symbols=dict(combined), currencies={})
        if adjustments is not None:
            adjustments[adjustment] = ValuationAdjustment(
                tuple(bases), automatic, parts,
                tuple((base, symbol) for base in bases for symbol in held.get(base, ())),
                tuple((base, symbol) for base in bases for symbol in traded.get(base, ())),
            )
    return out


def _scope_classification(scoped, field, key, default):
    matched = next((row["classification"] for row in scoped if row.get(field) == key
                    or not (row.get("symbol") or row.get("currency") or row.get("remainder"))), default)
    if matched == "unknown":
        return next((row["classification"] for row in scoped if row.get("remainder")), matched)
    return matched


def component_members(components, scoped, report_group=None):
    """Shared classification keys before grouping; values remain exact Decimal."""
    result = []
    for field, scope, default in (("symbols", "symbol", "unknown"), ("currencies", "currency", "current")):
        for key, value in components[field].items():
            kind = _scope_classification(scoped, scope, key, default)
            group = "其他应收款" if report_group and field == "currencies" else report_group
            result.append(dict(field=field, key=key, classification=kind, group=group, value=value))
    return result


def valuation_members(adjustment, actual, scopes):
    ""
    if adjustment.positions:
        members = [dict(account=base, symbol=symbol, value=amount,
                        classification=_scope_classification(scopes.get(base, ()), "symbol", symbol, "unknown"))
                   for (base, symbol), amount in adjustment.positions.items()]
        if sum((member["value"] for member in members), Decimal(0)).quantize(Decimal(".01")) == actual:
            return members

    # A dedicated adjustment with one continuously identifiable instrument
    # is fully attributable even when today's quote differs from the last
    # booked measurement. Its amount still comes from the ledger.
    if adjustment.automatic and len(adjustment.owners) == 1 and adjustment.held == adjustment.traded and len(adjustment.held) == 1:
        ((base, symbol),) = adjustment.held
        return [dict(account=base, symbol=symbol, value=actual,
                     classification=_scope_classification(scopes.get(base, ()), "symbol", symbol, "unknown"))]

    # Before the current month has been measured, a dedicated automatic pool
    # may still carry last month's total. A common proven holding purpose
    # can classify that real amount without inventing per-symbol amounts.
    if adjustment.automatic and len(adjustment.owners) == 1 and adjustment.held:
        classes = {_scope_classification(scopes.get(base, ()), "symbol", symbol, "unknown")
                   for base, symbol in adjustment.traded}
        if len(classes) == 1 and "unknown" not in classes:
            return [dict(account=adjustment.owners[0], symbol=None, value=actual, classification=classes.pop())]
    return []


def fiat_claim_group(l1,components,rates):
    return bool(l1=='无形资产' and components is not None and components.get('currencies')
                and all(ccy in rates and rates[ccy]>0 and value>=0
                        for ccy,value in components['currencies'].items()))


def _component_parts(components, cny, scoped, report_group=None):
    totals = defaultdict(Decimal)
    for member in component_members(components,scoped,report_group):
        bucket=(member['classification'],member['group']) if report_group else member['classification']
        totals[bucket] += member['value']
    return _rounded_parts(totals, cny)


def valuation_parts(members, cny, group):
    totals = defaultdict(Decimal)
    for member in members:
        totals[member["classification"]] += member["value"]
    return [(kind, group, value) for kind, value in _rounded_parts(totals, cny) or [("unknown", cny)]]


def _rounded_parts(totals, cny):
    zero=Decimal(0);cent=Decimal('.01')
    if not totals or sum(totals.values(),zero).quantize(cent,rounding=ROUND_HALF_UP)!=cny:
        return None
    # Only proven sub-cent display rounding, not an unverified valuation residual.
    rounded={k:v.quantize(cent,rounding=ROUND_HALF_UP) for k,v in totals.items()}
    tail=cny-sum(rounded.values(),zero)
    if abs(tail)>cent*max(0,len(rounded)-1):return None
    if tail:
        largest=max(totals,key=lambda k:(abs(totals[k]),k))
        rounded[largest]+=tail
    return list(rounded.items())


def presentation_parts(account,l1,vals,cny,as_of,facts,rates,instrument_values=None,components=None,report_group=None):
    """Separate proved platform fiat claims without changing ledger or cash scope.

    A report-group split uses the same component reconciliation and single
    rounding pass as the liquidity split. Unknown units and unproved component
    totals retain the existing group and classification rules.
    """
    group=report_group or l1
    if fiat_claim_group(l1,components,rates):
        scoped=[r for r in applicable(facts,'liquidity',as_of) if r['account']==account]
        parts=_component_parts(components,cny,scoped,report_group=group)
        if parts is not None:
            remainder = next((row['classification'] for row in scoped if row.get('remainder')), 'unknown')
            return [(remainder if kind == 'unknown' else kind, name, value) for (kind, name), value in parts]
    return [(kind,group,value) for kind,value in partition(account,l1,vals,cny,as_of,facts,rates,
                                                        instrument_values,components)]


def partition(account, l1, vals, cny, as_of, facts, rates, instrument_values=None, components=None):
    ""
    liquidity = [row for row in applicable(facts, 'liquidity', as_of) if row['account'] == account]
    remainder = next((row['classification'] for row in liquidity if row.get('remainder')), 'unknown')
    parts = _partition(account, l1, vals, cny, as_of, facts, rates, liquidity, instrument_values, components)
    return [(remainder if kind == 'unknown' else kind, value) for kind, value in parts]


def supported_maturities(account, balances, as_of, facts, rates):
    current = {}
    for row in applicable(facts, 'maturities', as_of):
        if row['account'] != account:
            continue
        ccy = row['currency']
        principal = Decimal(str(row['current_principal']))
        outstanding = Decimal(str(balances.get(ccy, 0)))
        if outstanding > 0 and principal <= outstanding and rates.get(ccy, 0) > 0:
            current[ccy] = principal
    return current


def _partition(account, l1, vals, cny, as_of, facts, rates, liquidity, instrument_values, components):
    default=('current' if l1 in ('银行存款','其他货币资金','库存现金') else
             'noncurrent' if l1 in ('固定资产','累计折旧') else 'unknown')
    for row in liquidity:
        if not row.get('symbol') and not row.get('currency') and not row.get('remainder'):
            return [(row['classification'], cny)]
    if components is not None:
        parts=_component_parts(components,cny,liquidity)
        if parts is not None:return parts
    scoped=[r for r in liquidity if r.get('currency')]
    if scoped:
        assigned=[(r['classification'],Decimal(str(vals[r['currency']]))*rates[r['currency']])
                  for r in scoped if r['currency'] in vals]
        if assigned:return assigned+[(default,cny-sum((v for _,v in assigned),Decimal(0)))]
    targeted=[r for r in liquidity if r.get('symbol')]
    if targeted:
        assigned=[]
        for row in targeted:
            value=(instrument_values or {}).get(row['symbol'])
            if value is not None and value>0:assigned.append((row['classification'],value))
        if assigned:return assigned+[('unknown',cny-sum((v for _,v in assigned),Decimal(0)))]
    maturities = supported_maturities(account, vals, as_of, facts, rates)
    if maturities:
        current = sum(amount * rates[ccy] for ccy, amount in maturities.items())
        if set(maturities) == {ccy for ccy, amount in vals.items() if amount}:
            return [('current', current), ('noncurrent', cny - current)]
        noncurrent = sum((Decimal(str(vals[ccy])) - amount) * rates[ccy]
                         for ccy, amount in maturities.items())
        return [('current', current), ('noncurrent', noncurrent), ('unknown', cny - current - noncurrent)]
    # Nature is the approved accounting metadata, never an account-name token.
    return [(default,cny)]


def presentation_scopes(account, l1, values, amount, as_of, facts, rates, components, group):
    """The editable causes of an unresolved row, in their original units."""
    if l1 == '长期借款':
        known = supported_maturities(account, values, as_of, facts, rates)
        return [dict(kind='maturity', currency=currency, amount=Decimal(str(value)))
                for currency, value in values.items() if value > 0 and currency not in known]
    if components is None:
        return []
    liquidity = [row for row in applicable(facts, 'liquidity', as_of) if row['account'] == account]
    if any(not (row.get('currency') or row.get('symbol') or row.get('remainder')) for row in liquidity):
        return []
    if not components['currencies'] and len(components['symbols']) <= 1:
        return []
    separate_cash = fiat_claim_group(l1, components, rates)
    report_group = group if separate_cash else None
    if _component_parts(components, amount, liquidity, report_group=report_group) is None:
        return []
    scopes = {'currencies': 'currency', 'symbols': 'symbol'}
    return [dict(kind='liquidity', **{scopes[row['field']]: row['key']}, amount=row['value'])
            for row in component_members(components, liquidity, report_group)
            if row['classification'] == 'unknown' and row['value']]
