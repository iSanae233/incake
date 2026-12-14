"""Bind manual and monthly quote publication to the selected workspace."""
from contextlib import ExitStack, contextmanager
from datetime import date, timedelta

from core import runs, wallet_catalogue
from core.composition.publication import guard as correction_guard
from core.adapters import price_file
from core.adapters.legacy_read_identity import root_key
from core.application import price_updates
from core.adapters.root_binding import FileRootBinding
from core.adapters.policy_documents import FilePolicyInputs
from core.contracts.errors import CorrectionError, WalletError


_policy_files = FilePolicyInputs()


def _require_manual_ready(root):
    wallet_catalogue.assert_ready(root)
    active = runs.active(root)
    if active:
        raise CorrectionError(f"{active.get('stage')} 任务正在运行，请等它结束再刷新行情",
                              code="prices_run_active", status=409)


@contextmanager
def _manual_scope(root):
    with ExitStack() as stack:
        try:
            stack.enter_context(correction_guard.write_scope(root))
        except WalletError as error:
            raise CorrectionError(str(error), code="ledger_busy", status=409) from error
        _require_manual_ready(root)
        yield


def _review_scope(root, queries):
    issued = max((month for month in queries.month_reads.known_months(root)
                  if queries.month_reads.has_issued(root, month)), default=None)
    return root_key(root), issued


def refresh(root, day, *, collect_quotes, equity_symbols, collect_splits, queries=None):
    return price_updates.refresh(
        FileRootBinding().fresh_root(root).path, day, collect_quotes=collect_quotes,
        equity_symbols=equity_symbols, collect_splits=collect_splits, admitted=_manual_scope, files=price_file,
        review_scope=(lambda root: _review_scope(root, queries)) if queries is not None else None,
    )


def outstanding_reviews(root, *, queries):
    physical = FileRootBinding().fresh_root(root).path
    return price_updates.outstanding_reviews(physical, files=price_file, review_scope=lambda root: _review_scope(root, queries))


def review_quote(root, identity, decision, *, queries, provider_for):
    physical = FileRootBinding().fresh_root(root).path
    return price_updates.review_quote(physical, identity, decision, files=price_file, admitted=_manual_scope,
                                      review_scope=lambda root: _review_scope(root, queries), provider_for=provider_for)


def refresh_legacy(root, day, *, collect_quotes):
    return price_updates.refresh_legacy(FileRootBinding().fresh_root(root).path, day, collect_quotes=collect_quotes,
                                       admitted=_manual_scope, files=price_file)


def replace_legacy_quotes_locked(root, day, quotes):
    return price_updates.replace_legacy_quotes_locked(root, day, quotes, files=price_file)


def append_market_quotes_locked(root, day, quotes):
    return price_updates.append_market_quotes_locked(root, day, quotes, files=price_file)

def ensure_historical_rates(root, entries, through, fetch):
    from core import currency_coverage
    from core.month_files import has_issued
    return currency_coverage.ensure_historical_rates(root, entries, through, fetch,
                                                      write_scope=correction_guard.write_scope, files=price_file,
                                                      policy_files=_policy_files, has_issued=has_issued)


def _reporting_fixing_needed(root, day, through, currency, queries):
    from core.currency_coverage import missing_fixings_through
    from core.contracts.period import month_last_day
    from core.domain.market_prices import exchange_rates
    from core import reporting_integrity

    today = date.today()
    if through > today.strftime('%Y-%m'):
        return False
    cutoff = min(month_last_day(through), today) + timedelta(days=1)
    if day >= cutoff:
        return False
    entries = queries.load(root).entries
    configured = queries.report_files.policy_files.currencies(root)
    document = queries.report_files.policy_files.optional_projection(root) or {}
    if currency in missing_fixings_through(entries, configured, cutoff, document).get(day.isoformat(), ()):
        return True
    if day != month_last_day(through):
        return False
    currencies = reporting_integrity.reporting_currencies(entries, configured, cutoff)
    rates = exchange_rates(entries, cutoff, currencies)
    return any(row['code'] == 'missing_exchange_rate' and currency in row['currencies']
               for row in reporting_integrity.inspect(entries, currencies, cutoff, rates))


def month_end_fx(root, month, currency, *, fetch, queries, reporting=None):
    physical = FileRootBinding().fresh_root(root).path
    if reporting is not None and root_key(physical) != reporting['ledger']:
        raise CorrectionError("账本已切换，请重新读取", code="fx_workspace_changed", status=409)
    return price_updates.month_end_fx(
        physical, month, currency, fetch=fetch, admitted=_manual_scope, files=price_file,
        policy_files=_policy_files, issued=queries.month_reads.has_issued, reporting=reporting,
        reporting_needed=lambda root, day, through, currency: _reporting_fixing_needed(root, day, through, currency, queries),
    )
