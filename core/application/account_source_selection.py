"""Read and interpret the accounts selected for this workspace."""
from core.adapters.account_selection_file import read_selected_assets, read_visible_assets
from core.application.channel_catalogue import by_id
from core.contracts import account_source_models as model
from core.contracts.account_source_models import instance_key, is_wallet_instance


def valid_assets(root):
    return read_selected_assets(root)


def asset_accounts(asset):
    return model.asset_accounts(asset, by_id)


def asset_template(asset):
    return model.asset_template(asset, by_id)


def instance_label(asset):
    return model.instance_label(asset, by_id)


def owning_assets(root, account):
    return model.owning_assets(valid_assets(root), account, by_id)


def visible_assets(root):
    return read_visible_assets(root)


def my_channels(root):
    return model.channel_rows(valid_assets(root), by_id)
