"""Resolve a statement's settlement currency to one declared ledger account."""
from collections import Counter
from datetime import date

from core.domain.account_vocabulary import CREDIT_CARD, credit_card, is_fvadj, legal_tender


def declarations(rows):
    """Reject repeated open directives instead of silently retaining the last one."""
    rows = list(rows)
    counts = Counter(row['account'] for row in rows)
    return {row['account']: row for row in rows if counts[row['account']] == 1}


def _matches(account, declaration, product):
    if (not declaration or declaration.get('account') != account
            or any(declaration.get(key) for key in (
                'closed', 'closed_date', 'deleted', 'technical', 'structural', 'measured_position',
                'source_owned', 'counterparty_primary', 'counterparty_unified'))
            or is_fvadj(account)):
        return False
    if product == CREDIT_CARD:
        return account.startswith('Liabilities:') and credit_card(declaration)
    return (product == 'deposit' and account.startswith('Assets:') and declaration.get('root') == 'Assets'
            and declaration.get('cn_l1') == '银行存款'
            and declaration.get('account_product') in (None, 'bank', 'deposit'))


def currency_options(row, declared, product='deposit'):
    """Map each usable currency to its only active physical balance in this product."""
    if (row.get('status') != 'active' or row.get('deleting')
            or (row.get('source') or {}).get('kind') != 'manual'
            or product not in ('deposit', CREDIT_CARD)
            or row.get('type') != ('credit' if product == CREDIT_CARD else 'bank')):
        return {}
    accounts = row.get('beancount_accounts')
    if not accounts or len(set(accounts)) != len(accounts):
        return {}
    supported = legal_tender(date.today())
    options = {}
    for account in accounts:
        declaration = declared.get(account)
        if not _matches(account, declaration, product):
            continue
        for unit in declaration.get('currencies') or ():
            if isinstance(unit, str) and unit in supported:
                options[unit] = account if unit not in options else None
    return {unit: account for unit, account in options.items() if account is not None}


def currencies(row, declared, product='deposit'):
    return list(currency_options(row, declared, product))


def resolve(row, declared, product='deposit', currency=None):
    """A selected single-currency account is sufficient for legacy binding requests."""
    options = currency_options(row, declared, product)
    if currency is None and len(options) == 1 and len(row['beancount_accounts']) == 1:
        unit, = options
        if len(declared[options[unit]]['currencies']) == 1:
            currency = unit
    if not isinstance(currency, str) or currency not in options:
        return None
    return options[currency], currency
