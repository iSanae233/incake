""
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation

from core.journal.core import convert
from core.journal.core.data import Transaction

from core.domain.actual_cash import AUTHORIZATION, INVESTMENT_PRINCIPAL, paired_authorizations, project
from core.domain.cashflow import own_funds
from core.domain.daily_activity import aggregate as accounting_activity
from core.number_codec import num
from core.presentation_amounts import cash_amount

ZERO = Decimal(0)
BASIS = 'actual_cash'
VERSION = 7


def counterparty_labels(catalog):
    """Reuse registered identities, with display qualifiers only for distinct homonyms."""
    parties = {account: (row.get('counter_primary', account), row['name'])
               for account, row in catalog.items() if row.get('counter_origin')}
    owners = {owner: (name, owner.rsplit(':', 1)[-1]) for owner, name in parties.values()}
    name_count = Counter(name for name, _ in owners.values())
    short_count = Counter(owners.values())

    def label(owner):
        primary = catalog.get(owner) or {}
        if primary.get("counterparty_detail"):
            return primary["counter_label"]
        name, short = owners[owner]
        if name_count[name] == 1:
            return name
        return f"{name}（{short if short_count[name, short] == 1 else owner}）"

    return {account: (owner, label(owner)) for account, (owner, _) in parties.items()}


def durable_payment_labels(entries, names, cards, sources, base="CNY"):
    """Attach register names to cost postings, preferring acquisition identity over value."""
    if not cards:
        return {}
    by_id, by_source, by_value = (defaultdict(list) for _ in range(3))
    for card in cards:
        if card.get('id'):
            by_id[card['id']].append(card)
        if card.get('source_month') and card.get('source_item'):
            by_source[card['source_month'], card['source_item']].append(card)
        try:
            cost = Decimal(str(card.get('cost')))
        except InvalidOperation:
            continue
        if card.get('date') and cost.is_finite():
            key = (str(card['date']), card.get('currency', card.get('ccy', base)), cost)
            by_value[key].append(card)
    targets = defaultdict(list)
    labels = {}
    for txn in entries:
        if not isinstance(txn, Transaction):
            continue
        costs = [p for p in txn.postings if p.units and (
            names.get(p.account, ('', ''))[0] == '固定资产' or p.account == 'Assets:FixedAssets:Cost')]
        for p in costs:
            cost = convert.get_cost(p)
            value = (txn.date.isoformat(), cost.currency, cost.number)
            targets[value].append(p)
            meta = txn.meta or {}
            explicit = (p.meta or {}).get('durable_id') or (p.meta or {}).get('fa_id')
            source = sources.get(id(txn), {})
            if not explicit and len(costs) == 1:
                explicit = meta.get('durable_id') or meta.get('fa_id')
            if explicit:
                linked = by_id.get(explicit, ())
            elif len(costs) == 1:
                linked = by_source.get((source.get('source_month') or source.get('month'), source.get('id')), ())
            else:
                linked = ()
            if len(linked) == 1 and linked[0].get('name'):
                labels[id(p)] = linked[0]['name']
            elif explicit or linked:
                # Conflicting source references must not fall back to a value match.
                labels[id(p)] = None
    for key, postings in targets.items():
        matches = by_value.get(key, ())
        if len(postings) == len(matches) == 1 and not matches[0].get('source_item'):
            labels.setdefault(id(postings[0]), matches[0].get('name'))
    return labels


def aggregate(entries, names, start, end, configured, version, *, identities=(), asset_labels=None, counterparties=None):
    accounting = accounting_activity(entries, names, start, end, configured, version)
    rates_by_month = accounting['rates']
    cash = own_funds(entries, identities)
    counterparties = counterparties or {}
    authorizations = paired_authorizations(entries, cash)
    by_side = {1: defaultdict(lambda: defaultdict(Decimal)),
               -1: defaultdict(lambda: defaultdict(Decimal))}
    native = defaultdict(lambda: dict(income=ZERO, expense=ZERO, raw=ZERO, formal_raw=ZERO,
                                      opening=ZERO, authorization=ZERO, internal=ZERO, unresolved=ZERO, investment=ZERO))
    reconciliation = dict(raw=ZERO, opening=ZERO, authorization=ZERO, internal=ZERO, unresolved=ZERO, investment=ZERO)
    results = {}
    scope_adjustment = ZERO
    ambiguous_count = 0
    for txn in entries:
        if not isinstance(txn, Transaction) or not start <= txn.date < end:
            continue
        actual = authorizations.get(id(txn)) or project(txn, cash, names, asset_labels, counterparties)
        rates = rates_by_month[txn.date.strftime('%Y-%m')]
        funds, formal = defaultdict(Decimal), defaultdict(Decimal)
        for posting in txn.postings:
            if getattr(posting.units, 'number', ZERO) and cash.includes(posting, txn.date):
                funds[posting.units.currency] += posting.units.number
                if posting.account in cash.formal:
                    formal[posting.units.currency] += posting.units.number
        if not funds:
            continue
        ambiguous_count += actual.unresolved
        counted = defaultdict(Decimal)
        opening = defaultdict(Decimal, funds if actual.opening else ())
        authorization = defaultdict(Decimal)
        investment = defaultdict(Decimal)
        pending = dict(actual.pending)
        row = dict(income=ZERO, expense=ZERO, opening=actual.opening,
                   unresolved=actual.unresolved, pending=[
                       dict(currency=currency, amount=format(amount, 'f'))
                       for currency, amount in actual.pending], movements=[])
        counterparties_in_payment = set()
        for item in actual.movements:
            if actual.opening:
                break
            if item.category == '期初':
                opening[item.currency] += item.amount
                continue
            if item.category == AUTHORIZATION:
                authorization[item.currency] += item.amount
                continue
            if item.category == INVESTMENT_PRINCIPAL:
                investment[item.currency] += item.amount
                continue
            direction = 1 if item.amount > 0 else -1
            converted = item.amount * rates[item.currency]
            side = 'income' if direction > 0 else 'expense'
            row[side] += abs(converted)
            key = (item.label, item.counterparty) if item.counterparty else item.label
            by_side[direction][item.category][key] += abs(converted)
            native[item.currency][side] += abs(item.amount)
            counted[item.currency] += item.amount
            known_party = item.counterparty in counterparties
            counterparties_in_payment.add((item.counterparty, item.label) if known_party else None)
            row['movements'].append(dict(account=item.account,
                account_cn=next((x for x in reversed(names.get(item.account, ('', ''))) if x), ''),
                currency=item.currency, amount=format(item.amount, 'f'), amount_cny=num(cash_amount(converted)),
                amount_cny_raw=format(converted, 'f'), category=item.category,
                **(dict(counterparty_name=item.label, counterparty_account=item.counterparty)
                   if known_party else {})))
        if len(counterparties_in_payment) == 1 and None not in counterparties_in_payment:
            _, row['counterparty_title'] = next(iter(counterparties_in_payment))
        row['investment_exchange'] = bool(investment)
        row['authorization_only'] = bool(authorization and not row['movements'] and not actual.unresolved)
        for currency, raw in funds.items():
            unsettled = pending.get(currency, ZERO)
            internal = raw - opening[currency] - authorization[currency] - counted[currency] - unsettled - investment[currency]
            native[currency]['raw'] += raw
            native[currency]['formal_raw'] += formal[currency]
            native[currency]['investment'] += investment[currency]
            native[currency]['opening'] += opening[currency]
            native[currency]['authorization'] += authorization[currency]
            native[currency]['internal'] += internal
            native[currency]['unresolved'] += unsettled
            reconciliation['raw'] += raw * rates[currency]
            reconciliation['investment'] += investment[currency] * rates[currency]
            reconciliation['opening'] += opening[currency] * rates[currency]
            reconciliation['authorization'] += authorization[currency] * rates[currency]
            reconciliation['internal'] += internal * rates[currency]
            reconciliation['unresolved'] += unsettled * rates[currency]
            scope_adjustment += (raw - formal[currency]) * rates[currency]
        results[id(txn)] = row
    income = sum((row['income'] for row in results.values()), ZERO)
    expense = sum((row['expense'] for row in results.values()), ZERO)
    return {**accounting, 'income': income, 'expense': expense, 'surplus': income - expense,
            'basis': BASIS, 'transactions': results, 'categories': by_side, 'native': native,
            'reconciliation': reconciliation, 'ambiguous_count': ambiguous_count,
            'own_funds': cash, 'scope_adjustment': scope_adjustment}


def categories(flow, side):
    groups = flow['categories'][side]

    def child(row):
        key, amount = row
        if isinstance(key, tuple):
            name, account = key
            return dict(name=name, account=account, v=num(cash_amount(amount)))
        return dict(name=key, v=num(cash_amount(amount)))

    return [dict(name=name, v=num(cash_amount(sum(values.values(), ZERO))),
                 **({'children': sorted(map(child, values.items()), key=lambda row: (row['name'], row.get('account', '')))}
                    if side < 0 or name == '个人往来' else {}))
            for name, values in sorted(groups.items(), key=lambda item: (-sum(item[1].values(), ZERO), item[0]))]


def chart_totals(flow):
    source = [(name, sum(parts.values(), ZERO)) for name, parts in flow['categories'][1].items()]
    sink = [(name, sum(parts.values(), ZERO)) for name, parts in flow['categories'][-1].items()]
    if flow['surplus'] > 0:
        sink.append(('结余留存', flow['surplus']))
    elif flow['surplus'] < 0:
        source.append(('动用存量资金', -flow['surplus']))
    return source, sink


def display_totals(flow):
    """Three headline amounts agree in the precision the reader can see."""
    income, expense = cash_amount(flow['income']), cash_amount(flow['expense'])
    return dict(income=income, expense=expense, surplus=income - expense)


def evidence(flow):
    reconciliation = flow['reconciliation']
    return dict(basis=BASIS, actual_cash_complete=not flow['ambiguous_count'],
                exact_cny={key: format(flow[key], 'f') for key in ('income', 'expense', 'surplus')},
                by_currency={currency: {**{key: format(value, 'f') for key, value in amounts.items()},
                                        'scope_adjustment': format(amounts['raw'] - amounts['formal_raw'], 'f'),
                                        'net': format(amounts['income'] - amounts['expense'], 'f')}
                             for currency, amounts in sorted(flow['native'].items())},
                reconciliation=dict(cashflow_net=num(sum(flow['cashflow'].values(), ZERO)),
                                    scope_adjustment=num(flow['scope_adjustment']),
                                    opening_excluded=num(reconciliation['opening']),
                                    authorization_net=num(reconciliation['authorization']),
                                    investment_principal_net=num(reconciliation['investment']),
                                    internal_exchange_net=num(reconciliation['internal']),
                                    unresolved_net=num(reconciliation['unresolved']),
                                    display_net_rounding=num(display_totals(flow)['surplus'] - cash_amount(flow['surplus'])),
                                    unresolved_transactions=flow['ambiguous_count']))
