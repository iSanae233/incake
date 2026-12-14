"""Compatibility bindings for legacy setup and its explicitly owned document."""
from functools import wraps

from config.policy import currencies_of
from core.account_sources import my_channels
from core.composition import credential_operations
from core.adapters.setup_document import load, setup_path as _path, write as _write
from core.application import account_setup as _application
from core.application.account_setup import (
    SetupError,
    TAIL_KEYS,
    TAIL_RE,
    _default_label,
    _legacy_secret_pairs,
    _secret_keys,
    _tpl_rows,
    _validate,
    account_decls,
    account_decls_for,
    asset_accounts,
    asset_template,
    channel_by_account,
    instance_key,
    instance_label,
    is_wallet_instance,
    owning_assets,
    raw_assets,
    valid_raw_assets,
)


def assets(root):
    return _application.raw_assets(root, read_setup=load)


def valid_assets(root):
    return _application.valid_raw_assets(root, read_setup=load)


def is_configured(root):
    return bool(assets(root))


@wraps(_application.prepare)
def prepare(*args, **kwargs):
    return _application.prepare(*args, read_setup=load, currencies=currencies_of, **kwargs)


@wraps(_application.save)
def save(*args, **kwargs):
    return _application.save(*args, read_setup=load, write_setup=_write,
                             add_secrets=credential_operations.add_need_secrets, currencies=currencies_of, **kwargs)


@wraps(_application.migrate_secrets)
def migrate_secrets(*args, **kwargs):
    return _application.migrate_secrets(*args, read_setup=load, write_setup=_write,
                             add_secrets=credential_operations.add_need_secrets, **kwargs)


def instance_view(asset, root=None):
    return _application.instance_view(asset, root, secret_configured=credential_operations.need_secret_configured)


def _store_secrets(root, secrets):
    return _application._store_secrets(root, secrets, add_secrets=credential_operations.add_need_secrets)
