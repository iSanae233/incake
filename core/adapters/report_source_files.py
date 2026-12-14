"""Physical reads for statement inputs, issued versions and retained comparison data."""
from pathlib import Path

from core.adapters.entry_files import FileEntryFacts
from core.adapters import month_inventory
from core.adapters import accounting_engine_state, archive_index, archive_ledger, archive_records, durable_records, json_files, report_inputs
from core.adapters.monthly_records import has_issued
from core.adapters import issuance_records, valuation_account_files
from core.contracts.errors import ViewError
from core.contracts.archive_paths import comparison_path


class FileReportSources(report_inputs.FileNotesInputs):
    entry_files = FileEntryFacts()
    known_months = staticmethod(month_inventory.known_months)
    chart_policy_hashes = staticmethod(report_inputs.chart_policy_hashes)
    presentation_facts = staticmethod(report_inputs.reporting_facts)
    workbook_assets = staticmethod(durable_records.read_workbook_items)
    estimates_digest = staticmethod(durable_records.estimates_digest)
    statement_policy = staticmethod(report_inputs.statement_policy)
    valuation_entries = staticmethod(valuation_account_files.read_effective)
    valuation_recovery = staticmethod(valuation_account_files.recovered)
    accounting_version = staticmethod(accounting_engine_state.of_root)
    issued = staticmethod(has_issued)
    is_closed = staticmethod(issuance_records.is_closed)
    formal_archive = staticmethod(issuance_records.formal_archive)
    archives = staticmethod(archive_records.list_archives)
    latest_archive = staticmethod(archive_records.latest_archive)
    archive_payload = staticmethod(archive_records.read_archive)
    assert_archive_available = staticmethod(archive_index.assert_available)

    def archive_created_at(self, root, month, archive):
        return archive_index.archive_receipt(root, month, archive).get('created_at')

    def issued_source(self, root, month, archive):
        """Bind the public version and its verified replay location together."""
        archive_index.assert_available(root, month, archive)
        document = self.archive_payload(root, month, archive)
        if not document:
            raise ViewError("所选月份没有该归档版本", "asof", 404)
        inputs = archive_records.inputs_root(root, month, archive)
        if not archive_records.has_accounting_inputs(inputs):
            raise ViewError("该历史版本缺少可重建的冻结输入", "asof", 422)
        return inputs, document

    def export_source(self, root, month, archive, live_entries):
        if archive is None:
            return Path(root), live_entries
        inputs = archive_records.inputs_root(root, month, archive)
        return inputs, archive_ledger.load_entries(inputs)

    def manifest(self, root, month, archive):
        return archive_records.load_manifest(archive_records.archive_dir(root, month, archive)) or {}

    def comparison_path(self, root, month, archive):
        archive_index.assert_available(root, month, archive)
        return comparison_path(root, month, archive)

    def comparison_record(self, root, month, archive):
        document = json_files.read_json(self.comparison_path(root, month, archive))
        if document is None:
            return None
        return document, archive_records.manifest_digest(root, month, archive)
