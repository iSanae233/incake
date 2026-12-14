"""Compatibility bindings for correction commands and recorded draft evidence.

The application defines draft intent validation. Consumers use bound task and
draft operations so runtime sources stay outside that application.
"""
from functools import partial

from core.adapters.correction_draft_file import ID, _draft_path
from core.adapters.correction_leases import job_finished
from core.adapters.correction_records import (
    _all, allowed_actions, detail, event, history, lease_alive, list_payload, load, owned_marker, public, save, summary,
)
from core.adapters.correction_task_records import discard_preview
from core.adapters.json_files import atomic_bytes, atomic_json, read_json, stamp
from core.application.corrections import (
    OP_ID, OP_TYPES, CorrectionError, _operations, _txn_content,
    applying, bill_suggestion, digest, guard_closed, manual_options as _manual_options, operation_months,
    options, refs_for_month, resolve_ref, valid_date, validate_adjustment, voucher,
)
from core.composition.correction_drafts import create, update
from core.composition.ledger_queries import queries
from core.composition.legacy_query_scopes import _identity_alias, root_key


manual_options = partial(_manual_options, policy_files=queries.report_files.policy_files)
