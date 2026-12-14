"""Legacy entry points for the durable asset records and estimate service."""
from functools import partial
from pathlib import Path

from config import policy
from core.adapters.durable_records import _path, estimates_digest, load, make_id, register, rev_of
from core.application import durable_estimates as commands, month_status as issued_periods
from core.application.durable_estimates import Conflict, DurableError, MONTH_RE
from core.composition.durable_commands import append_estimate as _append_estimate, estimate_files
from core.composition.ledger_queries import queries
from core.domain.accounting_policy import current_segment as _current_seg


validate_estimate = partial(commands.validate_estimate, queries=queries)
preview = partial(commands.preview, queries=queries)
snapshot = partial(commands.snapshot, queries=queries, read_revision=estimate_files.revision)
append_estimate = partial(_append_estimate,queries=queries)


def policy_of(root):
    root = Path(root)
    return (policy.load(root / "config" / "policy.yaml"),
            root / "config" / "policy-changes.yaml")


def sched(root, item, *, facts=None):
    """折旧口径的唯一公开入口：pol 与 <root>/config/policy-changes.yaml
    同传（坑 47 家族）。调用方切勿裸调 policy.depreciation_schedule。"""
    if facts is not None:
        document, changes = facts
        return policy.depreciation_schedule(item, pol=document, changes=changes)
    pol, ch = policy_of(root)
    return policy.depreciation_schedule(item, pol=pol, path=ch)
