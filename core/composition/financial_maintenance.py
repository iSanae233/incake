"""Bind reviewed close qualification and audit to their real accounting files."""
from functools import partial
from types import SimpleNamespace

from core import accounting_audit
from core.adapters import accounting_engine_state, issuance_records, month_inventory
from core.adapters.beancount_read import read_ledger
from core.application import accounting_close
from core.composition.measurement import files as measurement_files
from core.engines import measure_fx


ensure_close_ready = partial(accounting_close.ensure_close_ready,
    version_of=accounting_engine_state.of_root, install_version=accounting_engine_state.install,
    is_closed=issuance_records.is_closed, list_months=month_inventory.known_months, read_ledger=read_ledger,
    exchange=SimpleNamespace(calculated_targets=partial(measure_fx.calculated_targets, files=measurement_files),
                             config_of=partial(measure_fx.config_of, policy_files=measurement_files.policy_files)))
audit_month = partial(accounting_audit.audit_month, read_ledger=read_ledger,
                      policy_files=measurement_files.policy_files)
