""
from functools import partial

from core import credential_validation
from core.adapters.credential_files import files
from core.application import credential_management as credentials
from core.adapters.root_lock import locked_workspace
from core.composition.publication import guard


def _admit_extract(workspace, month):
    guard.require_monthly(workspace,month,'extract')


def _verify(channel, payload):
    return credential_validation.verify(channel, payload)


_write = partial(guard.require,write=True)
save = partial(credentials.save,require_write=_write,verify=_verify,lock=locked_workspace,files=files)
verify_saved = partial(credentials.verify_saved,require_write=_write,verify=_verify,lock=locked_workspace,files=files)
clear = partial(credentials.clear,require_write=_write,lock=locked_workspace,files=files)
provision_source_job = partial(credentials.provision_source_job,admit_source=_admit_extract,lock=locked_workspace,files=files)
remove_stale_source_copies = partial(credentials.remove_stale_source_copies,admit_source=_admit_extract,lock=locked_workspace,files=files)
activate_source_copies = partial(credentials.activate_source_copies,admit_source=_admit_extract,lock=locked_workspace,files=files)

source_pdf_passwords = partial(credentials.source_pdf_passwords, require_read=guard.require_visible,lock=locked_workspace,files=files)

status = partial(credentials.status, files=files)
add_need_secrets = partial(credentials.add_need_secrets, files=files)
need_secret_configured = partial(credentials.need_secret_configured, files=files)
source_fingerprint = partial(credentials.source_fingerprint, files=files)
