"""Common balance sheet, income, cash flow and journal producers."""
from core.domain.accounting_policy import base_of
from dataclasses import replace

from core import report_model as rm, reporting_integrity
from core.contracts.period import month_window
from core.domain.cashflow import DECLARATION_PRESENTATION, project_cashflow
from core.domain.report_totals import BalancesAt, RatesAt
from core.domain.market_prices import month_end_rates


def _nocache(key, factory):
    """缺省「缓存」：不缓存。归档与一次性重算走这条。"""
    return factory()


def rates_at(entries, cutoff, cached=_nocache, ccys=None):
    return cached(("rates", cutoff, tuple(ccys), base_of(ccys)), RatesAt(entries, cutoff, tuple(ccys), base_of(ccys)))


def balances_at(entries, cutoff, cached=_nocache, ccys=None):
    return cached(("bals", cutoff, tuple(ccys), base_of(ccys)), BalancesAt(entries, cutoff, tuple(ccys)))


def bs_model(entries, cn, cutoff, cached=_nocache, ccys=None, eq_tech=None, accounting_version=1, *,
             counterparty_presentation=None):
    key = ("bs", cutoff, accounting_version, tuple(ccys), base_of(ccys))
    key += (rm.COUNTERPARTY_ACCOUNT_PRESENTATION if counterparty_presentation is None else int(counterparty_presentation),)
    return cached(key, lambda: rm.balance_sheet(
        entries, cn, cutoff, rates_at(entries, cutoff, cached, ccys), ccys,
        month_end_rates(entries, ccys, cutoff if accounting_version>=2 else None), eq_tech, accounting_version,
        counterparty_presentation=counterparty_presentation))


def is_model(entries, cn, start, cutoff, cached=_nocache, ccys=None, accounting_version=1):
    return cached(("is", start, cutoff, accounting_version, tuple(ccys), base_of(ccys)), lambda: rm.income_statement(
        entries, cn, start, cutoff, rates_at(entries, cutoff, cached, ccys),
        ccys,accounting_version))


def cf_model(entries, start, cutoff, cached=_nocache, ccys=None, *, cashflow_presentation=None):
    mode = DECLARATION_PRESENTATION if cashflow_presentation is None else cashflow_presentation

    def build():
        totals, used = project_cashflow(entries, start, cutoff, presentation=mode)
        model = rm.cashflow(*totals, start, cutoff, rates_at(entries, cutoff, cached, ccys),
                            rates_at(entries, start, cached, ccys), ccys)
        return replace(model, cashflow_presentation=used)
    return cached(("cf", start, cutoff, tuple(ccys), base_of(ccys), mode), build)


def journal_model(entries, cn, start, cutoff, cached=_nocache, ids=None):
    """`ids` 不进缓存键：它是**同一份账本条目**派生出来的（月文件的
    auto-import 块行号区间 + manual_id），而派生缓存的签名本来就含
    `ledger/**/*.bean`——月文件一动，整块缓存作废，ids 与模型同进同出。"""
    return cached(("journal", start, cutoff),
                  lambda: rm.journal(entries, cn, start, cutoff, ids))


def full_month(entries, month, currencies, technical_equity, version, *, fixed_currencies=False, cutoff=None,
               counterparty_presentation=None, cashflow_presentation=None):
    start, end = month_window(month)
    end = cutoff or end
    if not fixed_currencies:
        from core.currency_coverage import reporting_currencies
        currencies = reporting_currencies(entries, currencies, end)
    cn = rm.cn_map(entries)
    computed = {}

    def cached(key, factory):
        if key not in computed:
            computed[key] = factory()
        return computed[key]

    rates = rates_at(entries, end, cached, currencies)
    reporting_integrity.ensure(entries, currencies, end, rates)
    journal = journal_model(entries, cn, start, end)
    return {
        "start": start, "end": end, "rates": rates,
        "rates_open": rates_at(entries, start, cached, currencies),
        "bs": bs_model(entries, cn, end, cached, ccys=currencies, eq_tech=technical_equity,
                       accounting_version=version, counterparty_presentation=counterparty_presentation),
        "is": is_model(entries, cn, start, end, cached, ccys=currencies, accounting_version=version),
        "cf": cf_model(entries, start, end, cached, ccys=currencies, cashflow_presentation=cashflow_presentation),
        "journal": replace(journal, currencies=tuple(currencies), functional_currency=base_of(currencies)),
    }
