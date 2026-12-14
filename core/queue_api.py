"""Compatibility entry points for callers of the original review queue API."""
from functools import partial, wraps

from core import queue
from core.adapters.review_queue_file import rev_of
from core.application import review_commands
from core.application.review_commands import Conflict, RefundConflict
from core.composition.ledger_queries import queries as default_queries
from core.composition.review_writes import review_files
from core.domain.review_decisions import BAL_RE, DECISION_FIELDS, Invalid, check_decision as _check_decision
from core.review_query import (
    _accounts_cache, _extract_cache, _read_scoped, _txn_index as _pure_txn_index, account_names, accounts, allowed_accounts,
    allowed_transfer_accounts as _allowed_transfer_accounts, extracted_txns as _read_extracted, read_overrides, read_queue,
    transfer_accounts as _transfer_accounts,
)
from core.review_query import overrides_pending as _overrides_pending


def _bind_files(command):
    @wraps(command)
    def run(*args, **kwargs):
        return command(*args, **kwargs, files=review_files)
    return run


patch_decisions = _bind_files(review_commands.patch_decisions)
put_balances = _bind_files(review_commands.put_balances)
set_override = _bind_files(review_commands.set_override)
clear_override = _bind_files(review_commands.clear_override)
_write_yaml = _bind_files(review_commands.write_document)


def overrides_pending(root, month, *, queries=default_queries):
    return _overrides_pending(root, month, queries=queries)


def _snapshot_accounts(root):
    return default_queries.report_files.policy_files.snapshot_accounts(root)


def book_balances(root, month, *, load_ledger):
    return review_commands.book_balances(root, month, load_ledger=load_ledger,
                                         month_reads=default_queries.month_reads,source_reads=default_queries.source_reads,
                                         policy_files=default_queries.report_files.policy_files,
                                         read_queue_document=queue.load_queue)


def rule_preview(root,month,keywords,account,exclude_id=None):
    return review_commands.rule_preview(root,month,keywords,account,exclude_id,queries=default_queries)


transfer_accounts = partial(_transfer_accounts,policy_files=default_queries.report_files.policy_files)
allowed_transfer_accounts = partial(_allowed_transfer_accounts,policy_files=default_queries.report_files.policy_files)

extracted_txns = partial(_read_extracted,mode_of=default_queries.report_files.policy_files.matching_mode,source_reads=default_queries.source_reads)
_txn_index = partial(_pure_txn_index,mode_of=default_queries.report_files.policy_files.matching_mode,source_reads=default_queries.source_reads)
