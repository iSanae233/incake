"""Wire verified ledger queries to filesystem and publication implementations."""
from datetime import date, timedelta
from pathlib import Path

from core.composition.publication import guard
from core.composition.refund_queries import files as refund_files
from core.composition.source_reads import files as source_reads
from core.adapters import accounting_engine_state, report_inputs
from core.adapters.beancount_read import BeancountReadAdapter
from core.adapters.correction_facts import FileCorrectionFacts
from core.adapters.ledger_digest import content_digest
from core.adapters.ledger_files import legacy_signature
from core.adapters.read_storage import FileReadStorage, file_ref
from core.adapters.root_binding import FileRootBinding
from core.adapters.report_source_files import FileReportSources
from core.adapters.voucher_proof_records import proof_record
from core.adapters.month_read_files import FileMonthReads
from core.application.ledger_queries import LedgerQueries
from core.domain.reporting_basis import digest_basis


def _digest_inputs(root, month):
    year, number = map(int, month.split('-'))
    cutoff = date(year + (number == 12), number % 12 + 1, 1)
    version = accounting_engine_state.of_root(root)
    basis = digest_basis(report_inputs.reporting_facts(root), cutoff - timedelta(days=1))
    return cutoff, version, basis


def _observe_main(storage):
    def capture(root):
        ref = file_ref(Path(root)/'main.bean', root=root, expand_user_env=True)
        if storage.probe(ref).revision.kind == 'file':
            storage.read_blob(ref)
    return capture


def bind_ledger_queries():
    reader = FileReadStorage()
    return LedgerQueries(roots=FileRootBinding(), reader=reader, native=BeancountReadAdapter(reader),
                         publication=guard, signature=legacy_signature,
                         observe_main=_observe_main(reader), digest_inputs=_digest_inputs,
                         content_digest=content_digest, report_files=FileReportSources(), saved_voucher_proof=proof_record,
                         month_reads=FileMonthReads(), correction_facts=FileCorrectionFacts(source_reads), refund_files=refund_files, source_reads=source_reads)


queries = bind_ledger_queries()
