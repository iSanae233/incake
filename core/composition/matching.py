"""Supply the same native ledger and selected bill readers to matching diagnostics."""
from core.application import matching_diagnostics
from core.adapters.policy_documents import FilePolicyInputs
from core.adapters.beancount_read import read_ledger


_policy_files = FilePolicyInputs()


def diagnose(root, month):
    from importers.assembly import bill_entries
    return matching_diagnostics.findings(root,month,bill_reader=bill_entries,book_reader=read_ledger,
                                         mode=_policy_files.matching_mode(root))
