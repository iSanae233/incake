""
from functools import partial
from types import SimpleNamespace

from core.adapters.policy_documents import FilePolicyInputs
from core.account_identity import generate
from core.wallet_catalogue import file_account, funding_account, instances


_policy_files = FilePolicyInputs()
wallet_reads = SimpleNamespace(registry_rows=generate, instances=instances,
                              funding_account=partial(funding_account,currencies=_policy_files.currencies),
                              file_account=file_account,currencies=_policy_files.currencies)
