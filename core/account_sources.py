"""Compatibility paths for source selections and their existing raw setup document."""
from config import channels as ch
from core.adapters.setup_document import load, setup_path as _path
from core.contracts import account_source_models as model
from core.contracts.account_source_models import instance_key, is_wallet_instance


def assets(root):
    """`setup.yaml` 里那份勾选清单的**原样**（含手改坏了的条目）。

    原样是有意的：资产选择页要把坏条目回显出来给人看见（藏起来 = 用户
    永远不知道自己的文件坏在哪儿）。凡是**按实例键做事**的代码请改用
    `valid_assets()`——见下。
    """
    return list(load(root).get("assets") or [])


def valid_assets(root):
    """形状对得上的勾选条目（非 dict 的一律跳过）。

    `setup.yaml` 是用户手改得到的文件，里面可能有一行 `- alipay` 这种
    半截货。拿它当实例用（`instance_key` / `asset_accounts` / `.get(...)`）
    会当场 AttributeError，把**读端点**打成 500——账户身份、能力字段、
    「最后一个账户不可删」的计数全在这条路上。容错纪律与
    `accounts_registry.generate_doc` / `load_deleted` 一致：坏条目跳过，
    别的照常，页面不炸。
    """
    return [a for a in assets(root) if isinstance(a, dict)]


def is_configured(root):
    """有没有选过资产。没选过 = 首次进入，该走引导。"""
    return bool(assets(root))


def _tpl_rows(asset):
    return model.template_rows(asset, ch.by_id)


def asset_accounts(asset):
    return model.asset_accounts(asset, ch.by_id)


def asset_template(asset):
    return model.asset_template(asset, ch.by_id)


def instance_label(asset):
    return model.instance_label(asset, ch.by_id)


def owning_assets(root, account):
    return model.owning_assets(valid_assets(root), account, ch.by_id)


def my_channels(root):
    return model.channel_rows(valid_assets(root), ch.by_id)
