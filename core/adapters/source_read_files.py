"""Read current source identity and the canonical monthly aggregate."""

from contextlib import contextmanager

from core import instance_config, source_evidence, wise_funding_csv
from core.adapters.approved_financial_records import read_document as read_approved_document
from core.adapters import investment_evidence, prior_source_files, source_catalogue_files, source_overlay, source_upload_observations
from core.adapters.credential_files import files as credential_files
from core.adapters.source_attempt_records import read_attempts
from core.adapters.legacy_read_identity import identity_scope, physical_identity, root_key
from core.adapters.root_lock import locked_workspace
from core.adapters.month_block_read import read_non_imported
from core.adapters.wallet_creation_state import assert_ready
from core.contracts.publication_status import observes_status


class FileSourceReads:
    approved_document = staticmethod(read_approved_document)
    investment_rewards = staticmethod(investment_evidence.read_reward_records)
    investment_self_funded = staticmethod(investment_evidence.self_funded_ids)
    investment_programs = staticmethod(investment_evidence.read_reward_programs)
    investment_receipt = staticmethod(investment_evidence.source_receipt)
    workspace_key = staticmethod(root_key)
    require_upload_ready = staticmethod(assert_ready)
    committed_recognition = staticmethod(source_catalogue_files.committed_recognition)
    legacy_recognition = staticmethod(source_catalogue_files.legacy_recognition)
    config_fingerprints = staticmethod(source_catalogue_files.config_fingerprints)
    input_fingerprints = staticmethod(source_catalogue_files.input_fingerprints)
    credential_fingerprint = staticmethod(credential_files.source_fingerprint)
    read_attempts = staticmethod(read_attempts)
    index_fingerprint = staticmethod(source_evidence.index_fingerprint)
    upload_digests = staticmethod(source_upload_observations.upload_digests)
    csv_header = staticmethod(source_upload_observations.csv_header)
    source_assets = staticmethod(instance_config.setup_assets)
    active_overlays = staticmethod(source_overlay.active)
    authored_month = staticmethod(read_non_imported)
    strict_funding_csv = staticmethod(wise_funding_csv.input_dependencies)
    observed_funding_csv = staticmethod(wise_funding_csv.observed_dependencies)
    funding_csv_rows = staticmethod(wise_funding_csv.load)
    primary_source_account = staticmethod(instance_config._single)
    identity_scope = staticmethod(identity_scope)
    def read_index(self, root, month):
        return source_evidence.read_index(root, month)

    def aggregate_bytes(self, root, month):
        return source_evidence.aggregate_bytes(root, month)

    def aggregate_digest(self, root, month):
        return source_evidence.aggregate_digest(root, month)


    def attempts_exist(self, root, month):
        return source_evidence.attempt_path(root, month).is_file()


    def enrichment_dependencies(self, root, month):
        return prior_source_files.input_dependencies(root, month, read_card_accounts=instance_config.card_accounts)


    @contextmanager
    def upload_read(self, root):
        if observes_status(physical_identity(root)):
            yield
        else:
            with locked_workspace(root):
                yield
