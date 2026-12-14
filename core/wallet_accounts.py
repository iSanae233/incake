"""Wallet account compatibility and physical creation composition."""
from functools import partial

from config.policy import currencies_of
from core.adapters.root_lock import is_held, locked_workspace as locked
from core.adapters.wallet_create_transaction import (
    FILES, OUTCOMES, _atomic, _json, recover as recover_files, revision,
)
from core.composition.wallet_creation import create as create_bound
from core.contracts.errors import WalletError
from core.wallet_catalogue import (
    supports_funding, JOURNAL, _funding_source_supported, applies_to_month, assert_ready,
    file_account, funding_account as _funding_account, funding_choices as _funding_choices, resolve,
)


def recover(root):
    with locked(root):
        recover_files(root, write_bytes=_atomic)


def create(root, body, *, queries=None):
    return create_bound(root, body, write_bytes=_atomic, queries=queries)


funding_account = partial(_funding_account,currencies=currencies_of)
funding_choices = partial(_funding_choices,currencies=currencies_of)
