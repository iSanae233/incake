"""Compatibility compositions for the original workspace credential entry points."""

from functools import partial

from core.adapters.credential_files import files
from core.application import credential_management as _credentials
from core.contracts.credential_values import CredentialConflict, CredentialError, VerificationFailed, VERIFICATION_FILE


status = partial(_credentials.status, files=files)
save = partial(_credentials.save, files=files)
verify_saved = partial(_credentials.verify_saved, files=files)
clear = partial(_credentials.clear, files=files)
add_need_secrets = partial(_credentials.add_need_secrets, files=files)
need_secret_configured = partial(_credentials.need_secret_configured, files=files)
migrate = partial(_credentials.migrate, files=files)
source_fingerprint = partial(_credentials.source_fingerprint, files=files)
source_pdf_passwords = partial(_credentials.source_pdf_passwords, files=files)
provision_source_job = partial(_credentials.provision_source_job, files=files)
remove_stale_source_copies = partial(_credentials.remove_stale_source_copies, files=files)
activate_source_copies = partial(_credentials.activate_source_copies, files=files)
deactivate_source_copies = _credentials.deactivate_source_copies


_records = partial(_credentials._records, files=files)
NEED_SECRET_STORES = _credentials.NEED_SECRET_STORES
