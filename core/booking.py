"""Compatibility bindings for the original account booking entry points."""
from functools import partial, wraps
from config import policy
from core.adapters.issuance_records import is_closed
from core.adapters.report_source_files import FileReportSources

from core.application import account_booking as _application
from core.composition.policy_commands import freeze_genesis
from core.composition.booking_files import write_account_block as write_marked_block
from core.application.account_booking import (
    ACCOUNT_RE, AMOUNT_RE, BookingError, CCY_RE, CN_L1_ORDER, CN_L1_USER_CREATABLE, CN_L1_VOCAB,
    DATE_RE, MARK_ACCOUNTS_IN, MARK_ACCOUNTS_OUT, MARK_OPENING_IN, MARK_OPENING_OUT, MONTH_RE,
    ManualFileError, NAME_MAX, SIDE_ROOT, TARGETS, U_ACCOUNT_RE, U_SEGMENT, _MM_RE,
    _REF_SCAN_CONFIG, _REF_SKIP_DIRS, _YEAR_RE, _block_text, _body_of, _changes_path,
    _mentions_file, _pol_path, _save, _snippet, _taken_names, _user_serial_taken,
    _validated_accounts, _validated_opening, account_months, block_accounts, block_closes,
    body_sha, can_write,
    list_accounts, mentions, merge_account_decls, mint_user_account,
    month_files,  opening_date, plan_template_accounts, references,
    render_accounts_block, render_open, validate_account,
    validate_opening,
)


def _legacy_write(operation):
    @wraps(operation)
    def bound(*args, **kwargs):
        return operation(*args, write_block=write_marked_block, **kwargs)
    return bound


_write_accounts_block = _legacy_write(_application._write_accounts_block)
write_accounts = _legacy_write(_application.write_accounts)
write_opening = _legacy_write(partial(_application.write_opening, policy_files=FileReportSources.policy_files))
save_accounts = _legacy_write(_application.save_accounts)
ensure_template_accounts = _legacy_write(_application.ensure_template_accounts)
create_user_category = _legacy_write(_application.create_user_category)
create_party_liability = _legacy_write(_application.create_party_liability)
close_account = _legacy_write(partial(_application.close_account, is_closed=is_closed))
reopen_account = _legacy_write(_application.reopen_account)
drop_account = _legacy_write(_application.drop_account)
save_opening = _legacy_write(partial(_application.save_opening, policy_files=FileReportSources.policy_files))

open_month_activity = partial(_application.open_month_activity, is_closed=is_closed)


load_policy = FileReportSources.policy_files.optional_projection
genesis_state = partial(_application.genesis_state, policy_files=FileReportSources.policy_files)
ensure_statement_currencies = partial(_application.ensure_statement_currencies, policy_files=FileReportSources.policy_files)
validate_user_category = partial(_application.validate_user_category,policy_files=FileReportSources.policy_files)


def equity_account(root=None, *, pol=None):
    if pol is None:
        pol = policy.load() if root is None else load_policy(root)
    return _application.equity_account(pol)


def render_opening_block(rows, root=None):
    pol = policy.load() if root is None else load_policy(root)
    return _application.render_opening_block(rows,pol=pol)
