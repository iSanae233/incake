"""Select the existing root-locked policy publication implementation."""
from dataclasses import dataclass
from functools import partial
from typing import Callable

from core.adapters.policy_publication import FilePolicyPublication
from core.application import account_booking, policy_changes
from core.composition.publication import guard
from core.composition.restatement import restatement

publication = FilePolicyPublication()
prepare_policy_restatement = partial(policy_changes.prepare_policy_restatement, publication=publication)

append_amendment = partial(policy_changes.append_amendment, publication=publication,
                           require_write=guard.require_policy_mutation,restatement=restatement)
recovery_status = partial(policy_changes.recovery_status, publication=publication,
                          require_status=guard.require_policy_recovery_status)
recover_amendment = partial(policy_changes.recover_amendment, publication=publication,
                             require_write=guard.require_policy_mutation)


freeze_genesis = partial(account_booking.freeze_genesis,publication=publication,
                         require_write=partial(guard.require,write=True,allow_initialization_state=True))


@dataclass(frozen=True)
class WorkspacePolicy:
    snapshot: Callable
    preview: Callable
    append: Callable
    recovery_status: Callable
    recover: Callable
    freeze_genesis: Callable


def for_workspace(queries):
    return WorkspacePolicy(
        snapshot=partial(policy_changes.snapshot,queries=queries,publication=publication),
        preview=partial(policy_changes.preview,queries=queries,publication=publication,restatement=restatement),
        append=partial(append_amendment,queries=queries),
        recovery_status=recovery_status,
        recover=recover_amendment,
        freeze_genesis=freeze_genesis,
    )
