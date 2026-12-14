"""Bind the wallet write transaction, root lock and ledger reads."""
from config import channels
from core import runs
from core.composition.booking_files import write_account_block
from core.composition.ledger_queries import queries as ledger_queries
from core.adapters.setup_document import load as read_setup, write as write_setup
from core.composition.credential_operations import need_secret_configured
from core.adapters.root_lock import locked_workspace as locked
from core.adapters.wallet_create_transaction import WalletCreateFiles, _atomic as atomic_bytes
from core.application.wallet_creation import create as create_wallet


def _channel_name(identifier):
    return channels.by_id(identifier)["name"]


def create(root, body, *, write_bytes=atomic_bytes, queries=None):
    """Use the same verified ledger reader in the wallet transaction."""
    files = WalletCreateFiles(root, write_bytes)
    return create_wallet(files, body, lock=locked, active_run=runs.active,
                         supported_channels=channels.MULTIPLE_WALLETS,
                         channel_name=_channel_name, write_block=write_account_block,
                         read_setup=read_setup, write_setup=write_setup, secret_configured=need_secret_configured,
                         queries=ledger_queries if queries is None else queries)
