"""Bind the correction command routes to their own launch and draft records."""
from functools import partial
from pathlib import Path

from core import correction_basis, correction_commands, correction_receipts
from core.adapters import correction_task_records
from core.composition.ledger_queries import queries
from core.composition.publication import guard


_CODE_ROOT = Path(__file__).resolve().parents[2]
_worker = partial(correction_task_records.start_worker, code_root=_CODE_ROOT)
start_preview = partial(correction_commands.start_preview, records=correction_task_records, start_worker=_worker,protection=guard)
start_execute = partial(correction_commands.start_execute, records=correction_task_records, start_worker=_worker,
                        read_basis=partial(correction_basis.read_basis,queries=queries),protection=guard)
start_recover = partial(correction_commands.start_recover, records=correction_task_records, start_worker=_worker,protection=guard)
cancel = partial(correction_commands.cancel, records=correction_task_records,protection=guard)

read_receipt = partial(correction_receipts.read, records=correction_task_records, identify_workspace=queries.scopes.root_key)
rejected_before_launch = partial(correction_receipts.rejected_before_launch, records=correction_task_records, identify_workspace=queries.scopes.root_key)
