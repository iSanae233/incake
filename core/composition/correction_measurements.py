""
from config.policy import currencies_of, eq_tech_of
from core import correction_precision
from core.adapters import accounting_engine_state, archive_ledger


def inspect_at(root,month,*,counterparty_presentation=None,cashflow_presentation=None):
    entries = archive_ledger.load_entries(root)
    currencies = currencies_of(root)
    version = accounting_engine_state.of_root(root)
    return correction_precision.inspect(entries,month,currencies=currencies,
                                      equity_technical=eq_tech_of(root),version=version,
                                      counterparty_presentation=counterparty_presentation,
                                      cashflow_presentation=cashflow_presentation)

def policy_runtime_for(issue):
    """Bind the same archive readers and monthly issuer to the candidate worker."""
    from functools import partial
    from types import SimpleNamespace
    from core.adapters.archive_records import read_verified_edition
    from core.adapters.issue_markers import write_digests
    from core.adapters.ledger_digest import content_digest
    from core.application.policy_changes import restatement_documents
    from core.composition.financial_maintenance import audit_month
    from core.composition.policy_commands import prepare_policy_restatement

    return SimpleNamespace(prepare=prepare_policy_restatement, documents=restatement_documents,
                           read_verified_edition=read_verified_edition, content_digest=content_digest,
                           issue=partial(issue, audit_month=audit_month, write_digests=write_digests))
