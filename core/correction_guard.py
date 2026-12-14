"""Compatibility names for clients of the original publication guard."""
from core.composition.publication import guard
from core.contracts.operation_paths import (
    CORRECTION_ACTIVE as ACTIVE, CORRECTION_PUBLISHING as PUBLISHING,
    APPLY_EPOCH, PUBLICATION_EPOCH as EPOCH, SOURCE_PUBLISHING,
)


workspace = guard.workspace
key = guard.key
require_apply_clear = guard.require_apply_clear
require = guard.require
require_settled_publication = guard.require_settled_publication
require_status = guard.require_status
observes_apply_status = guard.observes_apply_status
reading_apply_status = guard.reading_apply_status
require_monthly = guard.require_monthly
require_policy_recovery_status = guard.require_policy_recovery_status
require_policy_mutation = guard.require_policy_mutation
write_issue = guard.write_issue
reading = guard.reading
write_scope = guard.write_scope
manual_update_scope = guard.manual_update_scope
serialized_write = guard.serialized_write
snapshot_read = guard.snapshot_read
epoch = guard.epoch
pending_apply_months = guard.pending_apply_months
owner = guard.owner
