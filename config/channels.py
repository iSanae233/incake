"""平台能力注册表的加载器。

沿用 policy.py / rules.py 的「数据外置 + Python 只做加载」模式，按 mtime
缓存（长驻 Flask 进程里改了 yaml 自动重载）。

**这里只描述平台能支持什么**；某个用户选了哪些、卡号尾四位是多少，
在 `core/setup.py` 与 `config/setup.yaml`。两者曾经压在一个文件里，
结果新用户一进来看到的是作者的账户。
"""

from core.adapters.channel_catalogue_file import _read_channel_file as load
from core.contracts.channel_schema import (
    MONTH_RE, MULTIPLE_WALLETS, MULTI_MAX, ROLE_ENRICHMENT, ROLE_SOURCE, filename_month,
    _name_pattern, channel_for_filename, is_enrichment, is_multi, is_optional, needs, role,
    select_channel, slots, target_name, wallet_target,
)
from core.contracts.source_formats import wallet_filename


from core.contracts.channel_schema import instance_mode


def channels(path=None) -> list:
    return list(load(path).get("channels") or [])


def by_id(cid, path=None):
    return select_channel(load(path), cid)


def file_channels(path=None) -> list:
    """需要用户上传文件的渠道（含辅助单据）。"""
    return [c for c in channels(path) if c.get("kind") == "file"]


def asset_channels(path=None) -> list:
    """资产来源（资产选择页能选的那些）。"""
    return [c for c in channels(path) if not is_enrichment(c) and not c.get("bind_existing")]


def enrichment_channels(path=None) -> list:
    return [c for c in channels(path) if is_enrichment(c)]


def api_channels(path=None) -> list:
    """填凭据后自动拉取的来源。"""
    return [c for c in channels(path) if c.get("kind") == "api"]


def owner_of(name, path=None):
    return channel_for_filename(load(path), name)
