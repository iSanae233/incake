"""Compatibility bindings for the ledger and archived-statement JSON API."""
from config.policy import report_default_currencies, report_default_technical_equity
from core.adapters.month_inventory import first_reporting_month
from core.domain.market_prices import exchange_rates
from core import statement_models
from core import statement_payloads
from core.statement_payloads import (
    FIRST_MONTH, NoMonth, _journal_side_raw, _nocache, ccy_dict, cny_of, cutoff_of,
    journal_model, month_last_day, month_window, num, rm, ser_is, ser_journal, ser_section,
)


CCYS = report_default_currencies()
EQ_TECH = report_default_technical_equity()


def rates_at(entries, cutoff, cached=_nocache, ccys=None):
    if ccys is None:
        return cached(("rates", cutoff),lambda: exchange_rates(entries,cutoff,CCYS))
    return statement_models.rates_at(entries,cutoff,cached,ccys)


def balances_at(entries, cutoff, cached=_nocache, ccys=None):
    return statement_models.balances_at(entries,cutoff,cached,CCYS if ccys is None else ccys)


def bs_model(entries, cn, cutoff, cached=_nocache, ccys=None, eq_tech=None, accounting_version=1):
    return statement_models.bs_model(
        entries,cn,cutoff,cached,CCYS if ccys is None else ccys,
        EQ_TECH if eq_tech is None else eq_tech,accounting_version)


def is_model(entries, cn, start, cutoff, cached=_nocache, ccys=None, accounting_version=1):
    return statement_models.is_model(
        entries,cn,start,cutoff,cached,CCYS if ccys is None else ccys,accounting_version)


def cf_model(entries, start, cutoff, cached=_nocache, ccys=None):
    return statement_models.cf_model(entries,start,cutoff,cached,CCYS if ccys is None else ccys)


def balances_payload(entries, month=None, cached=_nocache, today=None,
                     ccys=None, *, require_reporting=False):
    return statement_payloads.balances_payload(
        entries,month,cached,today,CCYS if ccys is None else ccys,
        require_reporting=require_reporting)


def months_available(entries, *, root=None):
    first = first_reporting_month(root) if root is not None else None
    return statement_payloads.months_available(entries, root=root, initial_month=first)


def statements_payload(entries, month=None, cached=_nocache, today=None,
                       ccys=None, eq_tech=None, notes_of=None, ids_of=None,
                       accounting_version=1, allow_empty=False, root=None, *, require_reporting=False):
    first = first_reporting_month(root) if root is not None else None
    return statement_payloads.statements_payload(
        entries, month, cached=cached, today=today, ccys=CCYS if ccys is None else ccys,
        eq_tech=EQ_TECH if eq_tech is None else eq_tech, notes_of=notes_of,
        ids_of=ids_of, accounting_version=accounting_version, allow_empty=allow_empty, root=root,
        require_reporting=require_reporting, initial_month=first,
    )
