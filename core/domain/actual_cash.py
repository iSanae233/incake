"""Daily receipts/payments from booked monetary cash legs and their counterlegs."""
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from core.journal.core import convert
from core.journal.core.data import Transaction

from core.contracts.queue_identity import txn_id
from core.contracts.source_formats import source_file_basename
from core.domain.account_vocabulary import (
    CARD_AUTHORIZATIONS, MARKET_ASSET_GROUPS, UNCATEGORIZED, legal_tender, ordinary_counter_group,
)
from core.domain.cashflow import classify, repayment_interest
from core.domain.prepayments import ACCOUNT as PREPAYMENT
from core.matching_facts import REVERSAL_PAIR_KEY, REVERSAL_TAG

ZERO = Decimal(0)
OPENING_ACCOUNT = 'Equity:Opening-Balances'
AUTHORIZATION = '银行卡暂扣'
INVESTMENT_PRINCIPAL = '投资资产转换'
PENDING = '待核用途'


@dataclass(frozen=True)
class CashMovement:
    account: str
    currency: str
    amount: Decimal
    category: str
    label: str
    counterparty: str | None = None


@dataclass(frozen=True)
class CashTransaction:
    movements: tuple = ()
    opening: bool = False
    unresolved: bool = False
    pending: tuple = ()


def paired_authorizations(entries, cash):
    """Recognize booked, reciprocal reversals even if their old category was left open."""
    candidates = [txn for txn in entries if isinstance(txn, Transaction)
                  and REVERSAL_TAG in (txn.tags or ()) and (txn.meta or {}).get(REVERSAL_PAIR_KEY)]
    if not candidates:
        return {}
    identities = defaultdict(list)
    months = {(txn.date.year, txn.date.month) for txn in candidates}
    for txn in entries:
        if isinstance(txn, Transaction) and (txn.date.year, txn.date.month) in months:
            identities[(txn.date.year, txn.date.month, txn_id(txn))].append(txn)
    pairs = {}
    for txn in candidates:
        year, month = txn.date.year, txn.date.month
        key = txn_id(txn)
        peers = identities.get((year, month, txn.meta[REVERSAL_PAIR_KEY]), ())
        if len(identities[year, month, key]) != 1 or len(peers) != 1:
            continue
        other = peers[0]
        if (REVERSAL_TAG not in (other.tags or ()) or (other.meta or {}).get(REVERSAL_PAIR_KEY) != key
                or len(txn.postings) != 2 or len(other.postings) != 2):
            continue
        payer, counter = txn.postings
        returned, offset = other.postings
        if (payer.account != returned.account or counter.account != offset.account
                or counter.account not in UNCATEGORIZED or not cash.includes(payer, txn.date)
                or not cash.includes(returned, other.date) or not payer.units.number
                or any(p.cost or p.price for p in (payer, counter, returned, offset))
                or payer.units != -returned.units or counter.units != -offset.units
                or payer.units != -counter.units):
            continue
        movement = CashMovement(counter.account, payer.units.currency, payer.units.number, AUTHORIZATION, AUTHORIZATION)
        pairs[id(txn)] = CashTransaction(movements=(movement,))
    return pairs


def _category(posting, txn, names, direction, asset_labels):
    account = posting.account
    level, name = names.get(account, ('', ''))
    label = name or level
    meta = txn.meta or {}
    if account == OPENING_ACCOUNT:
        return '期初', '期初余额'
    if account == CARD_AUTHORIZATIONS:
        return AUTHORIZATION, AUTHORIZATION
    if account in UNCATEGORIZED:
        return PENDING, PENDING
    if account.startswith('Expenses:'):
        if direction > 0:
            return '退款', label or '退回支出'
        if repayment_interest(posting, txn):
            return '还款利息', label or '利息'
        if account in ('Expenses:Fees', 'Expenses:Invest:Fees') or account == meta.get('wise_funding_fee_account') or '手续费' in label:
            return '手续费', label or '手续费'
        return level or '生活支出', label or '其他支出'
    if account.startswith('Income:'):
        return ((level or '业务收入') if direction > 0 else '收入退回', label or '其他收入')
    if level == '固定资产' or account.startswith('Assets:FixedAssets:'):
        return '固定资产', asset_labels.get(id(posting)) or ('资产收回' if direction > 0 else '购置付款')
    if account == PREPAYMENT:
        return '预付服务', label or '服务费用'
    cash_category = classify(account, txn, level=level)
    if cash_category == '筹资活动':
        return '借还本金', label or ('借款到账' if direction > 0 else '归还本金')
    if ordinary_counter_group(account, level):
        return '个人往来', label or '个人往来'
    if account.startswith('Liabilities:'):
        return '账款结算', label or '信用或应付款'
    if cash_category == '投资活动' or level in MARKET_ASSET_GROUPS:
        return '投资', label or ('投资收回' if direction > 0 else '投资付款')
    if account.startswith('Equity:'):
        return '权益资金', label or '权益资金'
    return '其他收付', label or '其他收付'


def _purpose(posting, txn, names, direction, asset_labels, counterparties):
    category, label = _category(posting, txn, names, direction, asset_labels)
    if category != '个人往来':
        return category, label, None
    account, name = counterparties.get(posting.account, (posting.account, label))
    return category, name, account


def _near(left, right, group):
    # Rounded booked FX rates can leave a sub-minor-unit residual. Only
    # explicitly priced/costed legs supply this conversion tolerance.
    precision = sum((abs(p.units.number) * Decimal(1).scaleb(rate.as_tuple().exponent) / 2
                     for p in group if (rate := getattr(p.cost or p.price, 'number', None)) is not None), ZERO)
    return abs(left - right) <= min(Decimal('0.01'), precision)


def _funds(legs):
    pools = defaultdict(lambda: [ZERO, defaultdict(set)])
    for posting, weight in legs:
        units = posting.units
        rate = abs(weight / units.number)
        pool = pools[units.currency, rate]
        pool[0] += units.number
        pool[1][units.number > 0].add(posting.account)
    return [(currency, rate, amount, next(iter(accounts[amount > 0])) if len(accounts[amount > 0]) == 1 else '')
            for (currency, rate), (amount, accounts) in pools.items() if amount]


def _labelled(pools, pairs, direction, priced):
    labelled = defaultdict(Decimal)
    for purpose, weight in pairs:
        labelled[purpose] += weight
    native_total = sum((pool[2] * pool[1] for pool in pools), ZERO)
    known = _near(abs(native_total), sum(labelled.values(), ZERO), priced)
    if len(pools) == 1 and known:
        currency, rate, remaining, account = pools[0]
        pieces = []
        for index, ((category, label, counterparty), weight) in enumerate(labelled.items(), 1):
            amount = remaining if index == len(labelled) else direction * weight / rate
            if (remaining - amount) * direction < 0:
                break
            remaining -= amount
            if amount:
                pieces.append(CashMovement(account, currency, amount, category, label, counterparty))
        else:
            return pieces
    category, label, counterparty = next(iter(labelled)) if len(labelled) == 1 else ('其他收付', '组合收付', None)
    return [CashMovement(account, currency, amount, category, label, counterparty) for currency, _, amount, account in pools]


def _market_holding(posting, names, when):
    level, _ = names.get(posting.account, ('', ''))
    basis = posting.cost or posting.price
    return (level in MARKET_ASSET_GROUPS and basis is not None
            and posting.units.currency not in legal_tender(when) and basis.currency in legal_tender(when))


def _trade_movements(pools, holdings, others, txn, names, asset_labels, counterparties):
    """Split the broker cash settlement in its paid currency, including fees withheld on sale."""
    remaining = [pool[2] for pool in pools]
    movements = []
    # Beancount balances a disposal at book cost. The difference between
    # that cost and an explicit execution price is a noncash gain or loss.
    gain_weight = sum((p.units.number * p.price.number - weight for p, weight in holdings
                       if p.units.number < 0 and p.cost and p.price and p.price.currency == p.cost.currency), ZERO)
    gain_posts = [(p, w) for p, w in others if p.account.startswith(('Income:', 'Expenses:'))
                  and w == gain_weight and gain_weight]
    if gain_weight and len(gain_posts) != 1:
        return [], True
    buying = all(p.units.number > 0 for p, _ in holdings) and all(pool[2] < 0 for pool in pools)
    unpriced_sale = any(p.units.number < 0 and p.cost
                        and (not p.price or p.price.currency != p.cost.currency) for p, _ in holdings)
    unresolved = False
    for posting, weight in others:
        if gain_posts and posting is gain_posts[0][0]:
            continue
        if posting.account in UNCATEGORIZED:
            return [], True


        if buying and weight < 0:
            continue
        # With multiple funding currencies a native charge can be attributed
        # only to an evidenced currency pool. Never distribute it pro rata.
        candidates = [i for i, pool in enumerate(pools) if pool[0] == posting.units.currency]
        if len(pools) == 1:
            i = 0
        elif len(candidates) == 1:
            i = candidates[0]
        else:
            return [], True
        currency, rate, _, account = pools[i]
        amount = -weight / rate
        if unpriced_sale and posting.account.startswith("Income:"):
            # Without execution value an income line may be a balancing
            # gain rather than a cash distribution. Retain just that amount
            # for review, leaving the evidenced cost and paid fees separate.
            remaining[i] -= amount
            unresolved = True
            continue
        category, label, counterparty = _purpose(posting, txn, names, 1 if amount > 0 else -1, asset_labels, counterparties)
        movements.append(CashMovement(account, currency, amount, category, label, counterparty))
        remaining[i] -= amount


    movements.extend(CashMovement(account, currency, amount, INVESTMENT_PRINCIPAL, INVESTMENT_PRINCIPAL)
                     for (currency, _, _, account), amount in zip(pools, remaining) if amount)
    return movements, unresolved


def _project_group(funds, counters, txn, names, asset_labels, counterparties):
    pools = _funds(funds)
    if not pools or not counters:
        return [], False
    holdings, others = [], []
    for posting, weight in counters:
        bucket = holdings if _market_holding(posting, names, txn.date) else others
        bucket.append((posting, weight))
    if holdings:
        return _trade_movements(pools, holdings, others, txn, names, asset_labels, counterparties)
    priced = [p for p, _ in (*funds, *counters)]
    net_weight = sum((weight for _, weight in funds), ZERO)
    incoming = [p for p in pools if p[2] > 0]
    outgoing = [p for p in pools if p[2] < 0]

    def purposes(direction):
        return [(_purpose(p, txn, names, direction, asset_labels, counterparties), abs(weight))
                for p, weight in counters if weight * direction < 0]

    if not incoming or not outgoing:
        direction = 1 if incoming else -1
        return _labelled(pools, purposes(direction), direction, priced), False

    # A split booking can contain separately supported cash receipts and
    # payments. Only classify both gross sides if both are fully evidenced.
    positive, negative = purposes(1), purposes(-1)
    if (positive and negative
            and _near(sum(p[2] * p[1] for p in incoming), sum(weight for _, weight in positive), priced)
            and _near(-sum(p[2] * p[1] for p in outgoing), sum(weight for _, weight in negative), priced)):
        return _labelled(incoming, positive, 1, priced) + _labelled(outgoing, negative, -1, priced), False

    # Multi-currency transfers remove principal at the booked conversion.
    # Keep a fee or other proven cash residual in its original currency only
    # when there is one possible funding pool for that residual.
    external = -sum((weight for _, weight in counters), ZERO)
    if not external and _near(net_weight, ZERO, priced):
        return [], False
    direction = 1 if external > 0 else -1
    eligible = incoming if direction > 0 else outgoing
    if not external or len(eligible) != 1 or not _near(net_weight, external, priced):
        return [], True
    currency, rate, available, account = eligible[0]
    amount = external / rate
    if abs(amount) > abs(available):
        return [], True
    return _labelled([(currency, rate, amount, account)], purposes(direction), direction, priced), False


def project(txn, cash, names, asset_labels=None, counterparties=None):
    """Count the supplied booked cash, never an obligation or remeasurement alone."""
    filename = (txn.meta or {}).get('filename') or ''
    if txn.flag == 'P' or source_file_basename(filename) == 'opening.bean':
        return CashTransaction(opening=True)
    funds, counters = defaultdict(list), defaultdict(list)
    for posting in txn.postings:
        if not getattr(posting.units, 'number', ZERO):
            continue
        weight = convert.get_weight(posting)
        if weight.number or _market_holding(posting, names, txn.date):
            target = funds if cash.includes(posting, txn.date) else counters
            target[weight.currency].append((posting, weight.number))
    movements = []
    unresolved = False
    pending = defaultdict(Decimal)
    for currency, legs in funds.items():
        items, ambiguous = _project_group(legs, counters[currency], txn, names, asset_labels or {}, counterparties or {})
        if any(posting.account in UNCATEGORIZED for posting, _ in counters[currency]):
            proven = [item for item in items if item.category != PENDING]
            ambiguous = True


            items = proven if len(proven) != len(items) else []
        if ambiguous:
            for posting, _ in legs:
                pending[posting.units.currency] += posting.units.number
            for item in items:
                pending[item.currency] -= item.amount
        movements.extend(items)
        unresolved |= ambiguous
    opening = bool(movements) and not unresolved and all(item.category == '期初' for item in movements)
    return CashTransaction(tuple(movements), opening, unresolved,
                           tuple(sorted((currency, amount) for currency, amount in pending.items() if amount)))
