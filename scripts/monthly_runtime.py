""
from functools import partial
from pathlib import Path
from core.application.execution_context import bind_execution
from core.contracts.period import month_last_day

from core import close_archive, file_transaction, source_publication
from core.adapters import extraction_archive, month_console, month_posting_files, source_process
from core.adapters.root_binding import FileRootBinding
from core.adapters.root_lock import locked_workspace
from core.adapters.source_candidate_files import StagedSourceFiles
from core.application import durable_pricing, month_apply, month_extract, month_issue, month_workflow, post_decisions
from core.composition.matching import diagnose
from core.composition.month_posting import FileMonthPosting
from core.composition import credential_operations
from core.composition.archive_retention import clean as clean_archives
from core.composition.ledger_queries import queries
from core.composition.measurement import measure_month, publish_valuation
from core.composition.publication import guard
from core.composition.review_writes import review_files


source_reads = queries.source_reads
prices_ready = partial(month_issue.prices_ready, policy_files=queries.report_files.policy_files)


def _fetch_fiat(day, currencies=None):
    from scripts.fetch_prices import fetch_fiat_historical
    return fetch_fiat_historical(day, currencies=currencies)


def _fetch_market(root, day, *, pairs=None):
    from core.composition.price_updates import append_market_quotes_locked
    from scripts.fetch_prices import collect_market_quotes, print_legacy_quotes

    quotes = collect_market_quotes(root, day) if pairs is None else collect_market_quotes(root, day, pairs=pairs)
    print_legacy_quotes(append_market_quotes_locked(root, day, quotes))


def _write_registers(root, month):
    from core.ledger_validation import LedgerValidationError
    from scripts.export_registers import write_month

    ledger = queries.load(root)
    if ledger.balance_errors:
        raise LedgerValidationError(ledger.balance_error_details, ledger.entries)
    return write_month(root, month, entries=ledger.entries)


def _render_diagnosis(report):
    from core.adapters.matching_console import render
    return render(report)


def issue(context, *, offline=False, supplemental_fx_permit=None):
    from core.adapters.issue_markers import write_digests
    from core.composition.price_updates import ensure_historical_rates
    from core.composition.financial_maintenance import audit_month, ensure_close_ready
    from core.application import write_admission
    from core.composition.investment_reward_review import pending_funding

    supplemental_fx = supplemental_fx_permit is not None
    if supplemental_fx and write_admission.current_permit(context.root) is not supplemental_fx_permit:
        raise ValueError("supplemental history requires the current candidate permit")

    return month_issue.issue(
        context, queries=queries, offline=offline, fetch_fiat=_fetch_fiat,
        fetch_market=_fetch_market,
        write_registers=_write_registers, write_digests=write_digests, render_diagnosis=_render_diagnosis, diagnose=diagnose, review_files=review_files, check_accounting_close=ensure_close_ready,
        issuance_lock=locked_workspace, archive_snapshot=close_archive.snapshot, clean_archives=clean_archives, audit_month=audit_month,
        measure_month=partial(measure_month, from_month=context.month),
        require_write=partial(guard.require,write=True),
        ensure_rates=ensure_historical_rates,
        say=month_console.say, debug=month_console.debug, supplemental_fx=supplemental_fx,
        pending_funding=partial(pending_funding, queries=queries),
        publish_valuation=publish_valuation,
    )


def issue_policy_candidate(root, previous, finalize_policy, *, write_digests, audit_month):
    """Issue from verified booked facts with the preview worker's candidate permit."""
    from core.application import write_admission
    from core.contracts.errors import CorrectionError
    from core.statement_payloads import issued_presentations

    with locked_workspace(root) as root:
        write_admission.current_permit(root)
        guard.require(root, write=True)
        for month, baseline in previous.items():
            if (queries.month_reads.calendar_period(month)['phase'] != 'ended'
                    or queries.month_reads.formal_archive(root, month) != baseline['name']):
                raise CorrectionError('候选账本的原发行版本已有变化，请重新预览。',
                                      'month', 'policy_restatement_archive_invalid', 409)
        # Monetary effects are fixed before policy notes and formal bytes are generated.
        today = queries.month_reads.calendar_period(next(iter(previous)))['today']
        from datetime import date
        issued_on = date.fromisoformat(today)
        modes = {month: issued_presentations(baseline['statements'])
                 for month, baseline in previous.items()}
        proposed = {month: close_archive._statements(root, month, issued_on, **modes[month])
                    for month in previous}
        finalize_policy(proposed, modes)
        queries.invalidate(root)
        archives = {}
        for month in previous:
            if audit_month(root, month):
                raise CorrectionError(f'{month} 的候选账本未通过会计核验。',
                                      'month', 'policy_restatement_audit_failed', 409)
            snapshot = partial(close_archive.snapshot, today=issued_on, **modes[month])
            archive = month_issue.publish_reports(
                root, month, queries=queries, write_digests=write_digests,
                write_registers=_write_registers, archive_snapshot=snapshot,
                say=month_console.say, debug=month_console.debug,
            )
            archives[month] = archive.name
        return archives


def write_notes_report(root, month):
    entries = queries.load(root).entries if (root/'main.bean').is_file() else None
    return month_issue.write_notes_report(root, month, entries, files=queries.report_files, say=month_console.say, debug=month_console.debug)


def extract(context, scope=None):
    return month_extract.extract(context.root, context.month, scope, run_id=context.run_id,
                                 log=month_console, archive_extract=extraction_archive.archive_extract,
                                 supported=file_transaction.native_apply_platform(),
                                 source_job=partial(source_process.run, context.root, context.code_root),
                                 publication_lock=locked_workspace, publish_sources=source_publication.publish,
                                 diagnose=diagnose, month_reads=queries.month_reads, review_files=review_files,
                                 source_reads=source_reads, stage_candidate=StagedSourceFiles.stage,credential_delivery=credential_operations, refund_files=queries.refund_files)


cleanup_stale_secret_copies = partial(month_extract.cleanup_stale_secret_copies, log=month_console, credential_delivery=credential_operations)
activate_api_sources = partial(month_extract.activate_api_sources, log=month_console, credential_delivery=credential_operations)


MARK_IN = month_posting_files.MARK_IN
MARK_OUT = month_posting_files.MARK_OUT
month_file = month_posting_files.month_file


def apply_override(e, ov):
    return post_decisions.apply_override(e, ov, say=month_console.say)


def balance_lines(root, month):
    files = FileMonthPosting(root, month, roots=FileRootBinding())
    return month_apply.balance_lines(root, month, files.read_queue(required=True),
                                     find_archive=queries.month_reads.formal_archive, phase=queries.month_reads.calendar_period(month))


def apply(context, *, valuation_close=False):
    posting = FileMonthPosting(context.root, context.month, roots=FileRootBinding(), valuation_close=valuation_close)
    return month_apply.apply(context, posting=posting, queries=queries, source_reads=source_reads)


def execute(context, scope=None, *, offline=False, supplemental_fx_permit=None):
    from core.adapters.market_quotes import fetch_fiat_acquisition

    issue_stage = partial(issue, offline=offline)
    if supplemental_fx_permit is not None:
        issue_stage = partial(issue_stage, supplemental_fx_permit=supplemental_fx_permit)
    return month_workflow.execute(context, scope, extract=extract, post=apply,
                                  issue=issue_stage, queries=queries,
                                  price_assets=partial(durable_pricing.complete, files=review_files, queries=queries,
                                                       fetch=None if offline else fetch_fiat_acquisition),
                                  post_valuation=partial(apply, valuation_close=True))


def offline_stage(root, month, *, stage, roots, missing_prices=None):
    """Bind a reviewed maintenance operation to the same offline monthly worker."""
    context = bind_execution(root, Path(__file__).resolve().parents[1], month, stage, roots=roots)
    if missing_prices is not None and not prices_ready(context.root, month_last_day(month).isoformat()):
        raise missing_prices
    return execute(context, offline=True)
