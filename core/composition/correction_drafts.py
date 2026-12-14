"""Bind the draft intent workflow to the owned ordinary and terminal draft files."""
from functools import partial

from core.adapters import correction_draft_store, correction_records
from core.application import corrections
from core.composition.policy_commands import prepare_policy_restatement


create = partial(corrections.create,drafts=correction_draft_store, prepare_policy=prepare_policy_restatement)
update = partial(corrections.update,drafts=correction_draft_store, prepare_policy=prepare_policy_restatement)
detail = correction_records.detail
list_payload = correction_records.list_payload
load = correction_records.load
