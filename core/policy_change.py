"""Compatibility entry points for the account policy service."""
from functools import partial

from config import policy
from core.application import month_status as month_state, policy_changes as commands
from core.application.policy_changes import (
    ChangeError, Conflict, NON_STATEMENT_KEYS, SUMMARY_TEMPLATES, USER_FACING,
    _flat, change_rows, clause, derive_history, genesis_summary, restatement_documents, summarize,
)
from core.composition.ledger_queries import queries as default_queries
from core.composition.policy_commands import (
    append_amendment, prepare_policy_restatement, publication, recover_amendment, recovery_status,
)
from core.composition.restatement import restatement
from core.policy_disclosures import disclosures as project_disclosures
from core.adapters.durable_records import read_items


rev_of = partial(commands.rev_of, publication=publication)
snapshot = partial(commands.snapshot, queries=default_queries, publication=publication)
preview = partial(commands.preview, publication=publication, restatement=restatement)


def disclosures(month=None, path=None, durables_path=None, pol=None):
    return project_disclosures(month, changes_document=policy.load_changes(path),
                               asset_rows=read_items(durables_path) if durables_path else None,
                               pol=pol)
