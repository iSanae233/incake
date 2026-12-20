"""Composition root for the local Flask API and embedded Flask consumers."""
from functools import partial

from scripts import api_routes
from scripts.api_routes import resolve_root


def workspace_commands():
    from scripts import report_export
    from core.composition import price_updates
    from core.composition.ledger_queries import queries
    from core.composition.publication import guard
    from core.composition import entry_updates
    from core import account_delete, demo, erase, initialization, uploads, wallet_catalogue, workspaces
    from core import runs, source_extract
    from core.adapters import run_queries
    from core.composition import archive_retention, correction_drafts, correction_jobs, credential_operations, month_commands
    from core.adapters.root_lock import locked_workspace
    from core.adapters.voucher_note_file import VoucherAdjustmentRequests, save_current_notes
    from core import voucher_edit
    from core.workspaces import data_home
    from core.adapters.setup_document import load as read_setup, write as write_setup
    from core.adapters.wallet_create_transaction import revision as wallet_revision
    from core.composition.booking_files import write_account_block
    from core.composition.review_writes import review_files
    from core.composition import durable_commands
    from core.composition import investment_reward_review
    from core.composition.wallet_creation import create as create_wallet

    def refresh_quotes(root, day):
        import fetch_prices

        return price_updates.refresh(root, day, collect_quotes=fetch_prices.collect_quotes,
                                    equity_symbols=fetch_prices.equity_symbols,
                                    collect_splits=fetch_prices.collect_splits, queries=queries)

    def review_quote(root, identity, decision):
        from fetch_prices import quote_provider

        return price_updates.review_quote(root, identity, decision, queries=queries, provider_for=quote_provider)

    def month_end_fx(root, month, currency, reporting=None):
        from fetch_prices import fetch_fiat_historical

        return price_updates.month_end_fx(root, month, currency, fetch=fetch_fiat_historical,
                                          queries=queries, reporting=reporting)

    from core.instance_config import card_accounts
    from core.adapters import community_catalog, registration_store
    from core.adapters.initialization_state import first_month
    from core.application import statement_registration
    from core.contracts.errors import WalletError

    def registration_start(root):
        start = first_month(root)
        if not start and (not initialization._has_content(root) or initialization._continuation(root)):
            raise WalletError('请先完成建账。', 'account_id', 409)
        return start

    from core.adapters.report_inputs import save_reporting_facts
    return api_routes.WorkspaceCommands(
        investment_reward_review=partial(investment_reward_review.review, queries=queries),
        pending_investment_funding=partial(investment_reward_review.pending_funding, queries=queries),
        confirm_investment_funding=partial(investment_reward_review.confirm_funding, queries=queries),
        confirm_reward_program=partial(investment_reward_review.confirm_program, queries=queries),
        save_reporting_facts=save_reporting_facts,
        directory=workspaces, demo=demo, account_erase=erase,
        queries=queries, publication=guard, update_entry=entry_updates.update_entry,
        credential_save=credential_operations.save, credential_verify=credential_operations.verify_saved,
        credential_clear=credential_operations.clear,
        credential_status=credential_operations.status, credential_add_needs=credential_operations.add_need_secrets,
        credential_has_need=credential_operations.need_secret_configured,
        upload_commands=uploads, native_card_accounts=card_accounts,
        register_statement=partial(statement_registration.register, store=registration_store,
                                   catalog=community_catalog, registration_start=registration_start),
        create_entry=partial(entry_updates.create_entry,queries=queries),
        delete_entry=partial(entry_updates.delete_entry,queries=queries),
        submit_voucher=partial(voucher_edit.submit,queries=queries,write_notes=save_current_notes,
                               requests=VoucherAdjustmentRequests(data_home),draft_actions=correction_drafts,write_scope=guard.write_scope),
        draft_create=partial(correction_drafts.create,queries=queries),
        draft_update=partial(correction_drafts.update,queries=queries),
        draft_list=correction_drafts.list_payload,draft_detail=correction_drafts.detail,draft_load=correction_drafts.load,
        refresh_quotes=refresh_quotes,
        outstanding_quote_reviews=partial(price_updates.outstanding_reviews, queries=queries),
        review_quote=review_quote,
        month_end_fx=month_end_fx,
        prepare_export=partial(report_export.prepare, queries=queries),
        create=partial(create_wallet, queries=queries), lock=locked_workspace, assert_ready=wallet_catalogue.assert_ready,
        revision=wallet_revision, funding_choices=partial(wallet_catalogue.funding_choices,currencies=queries.report_files.policy_files.currencies),
        start_monthly=partial(month_commands.start_workspace_month, queries=queries),
        run_queries=run_queries, cancel_run=runs.cancel,
        declare_coverage=partial(source_extract.declare_coverage,queries=queries,write_scope=guard.write_scope),
        initial_recovery=partial(initialization.active_recovery_setup, queries=queries),
        initial_snapshot=partial(initialization.snapshot, queries=queries),
        save_initialization=partial(initialization.save, queries=queries),
        confirm_initialization=partial(initialization.confirm, queries=queries),
        recover_initialization=partial(initialization.recover, queries=queries),
        delete_plan=partial(account_delete.plan, queries=queries),
        delete_execute=partial(account_delete.execute, queries=queries),
        resume_delete=account_delete.resume_target, write_account_block=write_account_block,
        read_setup=read_setup, write_setup=write_setup, review_files=review_files,
        estimate_files=durable_commands.estimate_files, estimate_append=partial(durable_commands.append_estimate,queries=queries),
        correction_preview=partial(correction_jobs.start_preview, run_actions=runs),
        correction_execute=partial(correction_jobs.start_execute, run_actions=runs),
        correction_recover=partial(correction_jobs.start_recover, run_actions=runs),
        correction_cancel=partial(correction_jobs.cancel, run_actions=runs),
        correction_receipt=correction_jobs.read_receipt, correction_rejection=correction_jobs.rejected_before_launch,
        list_archives=archive_retention.payload, pin_archive=archive_retention.pin, retry_archive_retention=partial(archive_retention.retry, queries=queries),
    )


def register(app, root, scripts_root=None):
    from core.composition.policy_commands import for_workspace

    commands = workspace_commands()
    api_routes.register_routes(app, root, scripts_root, commands,
                               policy_commands=for_workspace(commands.queries))
    return commands
