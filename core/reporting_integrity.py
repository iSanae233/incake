"""Shared reporting currency completeness; never expands a ledger's policy."""
from core.domain.accounting_policy import CurrencyScope, base_of
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
import re

from core.journal.core import data
from core.journal.core.data import Transaction

from core.contracts.errors import IncompleteReporting
from core.domain.account_vocabulary import designated_counter_account, legal_tender as legal_tender
from core.contracts.source_formats import BALANCE_BASIS_META, BALANCE_WISE_STATEMENT, source_file_basename


NATIVE_FUNDING_META = "ledger_native_funding_currencies"


def _posted_funding(txn, cash):
    """Identify native units certified by ordinary posting, excluding price and merchant fields."""
    marker = (txn.meta or {}).get(NATIVE_FUNDING_META)
    if isinstance(marker, str):
        currencies = frozenset(marker.split(","))
        funding = {(p.account, p.units.currency) for p in txn.postings
                   if p.account in cash and getattr(p.units, "currency", None) in currencies and p.cost is None and p.units.number}
        if currencies and currencies <= {currency for _, currency in funding} and currencies <= legal_tender(txn.date):
            return funding
    target = designated_counter_account(txn)
    if target is not None:


        posted = {p.units.currency for p in txn.postings if p.account == target
                  and p.cost is None and getattr(p.units, "currency", None) and p.units.number}
        tender = legal_tender(txn.date)
        return {(p.account, p.units.currency) for p in txn.postings
                if p.account != target and (p.account in cash or p.account.startswith("Liabilities:"))
                and p.cost is None and getattr(p.units, "currency", None) in posted & tender
                and p.units.number}
    return set()


def _wise_statement_assertion(meta):
    receipt = meta.get('wise_statement_receipt')
    return (meta.get(BALANCE_BASIS_META) == BALANCE_WISE_STATEMENT and isinstance(receipt, str)
            and re.fullmatch('[0-9a-f]{64}', receipt) is not None)


def _checked_assertion(entry, cutoff, configured):
    if not isinstance(entry, data.Balance) or entry.date > cutoff or entry.diff_amount is not None:
        return False
    amount, meta = entry.amount, entry.meta or {}
    return (bool(amount.number) and amount.number.is_finite() and amount.currency not in configured
            and (_wise_statement_assertion(meta) or source_file_basename(meta.get('filename', '')) == 'opening.bean'))


def _independently_checked_cash(entries, balances, cash, cutoff, observed):
    """Recover legacy native cash from statement or opening balance assertions."""
    declarations = {entry.account: Path((entry.meta or {}).get('filename', ''))
                    for entry in entries if isinstance(entry, data.Open) and entry.account in cash}
    assertions = defaultdict(list)
    for entry in balances:
        account, amount, meta = entry.account, entry.amount, entry.meta or {}
        if (account not in cash or not account.startswith('Assets:') or amount.currency in observed
                or amount.currency not in legal_tender(entry.date)):
            continue
        if not _wise_statement_assertion(meta):
            account_file = declarations[account]
            opening_file = Path(meta.get('filename', ''))
            if not (account_file.name == 'accounts.bean' and account_file.parent == opening_file.parent):
                continue
        assertions[account, amount.currency].append((entry.date, amount.number))
    if not assertions:
        return set()

    movements = defaultdict(lambda: defaultdict(Decimal))
    for entry in entries:
        if isinstance(entry, Transaction) and entry.date < cutoff:
            for p in entry.postings:
                key = p.account, getattr(p.units, 'currency', None)
                if key in assertions and p.cost is None:
                    movements[key][entry.date] += p.units.number
    return {key[1] for key in movements
            if any(sum(amount for day, amount in movements[key].items() if day < as_of) == balance
                   for as_of, balance in assertions[key])}


def reporting_currencies(entries, configured, cutoff):
    """Keep policy order and extend only by authenticated, already booked fiat before cutoff."""
    from core.domain.cashflow import cash_accounts
    configured = CurrencyScope(configured, base_of(configured))
    known = set(configured)
    issued, balances = [], []
    for entry in entries:
        if isinstance(entry, Transaction):
            meta = entry.meta or {}
            if entry.date < cutoff and (NATIVE_FUNDING_META in meta or 'user_counter_account' in meta):
                issued.append(entry)
        elif _checked_assertion(entry, cutoff, known):
            balances.append(entry)
    if not issued and not balances:
        return configured
    cash = cash_accounts(entries)
    observed = {currency for entry in issued for _, currency in _posted_funding(entry, cash)}
    observed.update(_independently_checked_cash(entries, balances, cash, cutoff, observed))
    configured.extend(sorted(observed - known))
    return configured


def monetary_legs(entries, cash, cutoff=None):
    """One enumeration for source gates and all reporting completeness views."""
    for _, account, currency, kind in dated_monetary_legs(entries, cash, cutoff):
        yield account, currency, kind


def dated_monetary_legs(entries, cash, cutoff=None):
    for entry in entries:
        if cutoff is not None and entry.date>=cutoff:continue
        if isinstance(entry,data.Transaction):
            for posting in entry.postings:
                units=posting.units
                if units is None or not getattr(units,'currency',None) or not units.number:continue
                if posting.cost is not None and getattr(posting.cost,'currency',None):
                    yield entry.date, posting.account, posting.cost.currency, 'cost'
                if posting.cost is None or posting.account in cash or posting.account.startswith('Liabilities:'):
                    yield entry.date, posting.account, units.currency, 'units'
                if getattr(posting.price, 'currency', None):
                    yield entry.date, posting.account, posting.price.currency, 'quote'
        elif isinstance(entry, data.Balance) and entry.amount.number:
            currency = entry.amount.currency
            if (entry.account in cash or entry.account.startswith("Liabilities:")
                    or entry.account.startswith("Assets:") and currency in legal_tender(entry.date)):
                yield entry.date, entry.account, currency, "balance"


def required(entries,cash,cutoff=None):
    return {ccy for _,ccy,_ in monetary_legs(entries,cash,cutoff)}


def inspect(entries, currencies, cutoff, rates, *, evidence=False):
    """Inspect every monetary/cost leg visible at cutoff, not just net balances.

    Security quantities with a valid monetary cost are inspected in cost
    currency. A bare security used as money is an unvalued commodity, not an
    instruction to add that symbol to the ledger's fiat policy.
    """
    currencies = set(currencies)
    securities = {p.units.currency for e in entries if isinstance(e, Transaction)
                  and e.date < cutoff for p in e.postings if p.units and p.cost}
    omitted, missing, unvalued = (defaultdict(set) for _ in range(3))
    from core.domain.cashflow import cash_accounts
    for day, account, ccy, kind in dated_monetary_legs(entries, cash_accounts(entries), cutoff):
        if ccy not in currencies:
            dest = unvalued if kind == 'units' and (ccy in securities or ccy not in legal_tender(day)) else omitted
        else:
            rate = Decimal(str(rates.get(ccy, 0)))
            if rate.is_finite() and rate > 0:
                continue
            dest = missing
        dest[ccy].add((account, kind, day) if evidence else (account, None, None))
    out = []
    for code, source, message in (
        ('unconfigured_currency', omitted, '来源成本币种未纳入本口径的列报范围'),
        ('unvalued_commodity', unvalued, '存在未按货币成本计价的商品，不能当作法币汇总'),
        ('missing_exchange_rate', missing, '来源币种缺少有效折算依据')):
        if source:
            issue = dict(code=code, message=message, currencies=sorted(source),
                         accounts=sorted({account for group in source.values() for account, _, _ in group}))
            if evidence:
                issue['uses'] = [dict(currency=currency, accounts=sorted({r[0] for r in rows}),
                                      roles=sorted({r[1] for r in rows}),
                                      first_used=min(r[2] for r in rows).isoformat())
                                 for currency, rows in sorted(source.items())]
            out.append(issue)
    return out


def ensure(entries, currencies, cutoff, rates):
    issues = inspect(entries, currencies, cutoff, rates)
    if issues:
        raise IncompleteReporting(issues)
