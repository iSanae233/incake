""










import re
from pathlib import Path

import yaml

FIXTURES = Path(__file__).parent
WECHAT_MAIN = FIXTURES / "wechat-main_sample.csv"

# fixture 微信账单「支付方式」列里出现的卡 → 渠道 id（config/channels.yaml）
_SAMPLE_CARDS = (("boc", "中国银行储蓄卡"), ("za", "VISA"),
                 ("hsbc", "MASTERCARD"))


def write_setup(root, assets):
    """把 `assets` 写成 `<root>/config/setup.yaml`。返回文件路径。"""
    p = Path(root) / "config" / "setup.yaml"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml.safe_dump({"version": 1, "assets": list(assets)},
                                allow_unicode=True, sort_keys=False),
                 encoding="utf-8")
    return p


def sample_wallet_assets():
    """fixture 微信账单里那三张卡对应的 setup 实例（中行/众安/汇丰）。"""
    text = WECHAT_MAIN.read_text(encoding="utf-8")
    out = []
    for cid, label in _SAMPLE_CARDS:
        m = re.search(re.escape(label) + r"\(([0-9]{4})\)", text)
        assert m, f"fixture 里找不到 {label} 的卡号"
        out.append({"channel": cid, "tail": m.group(1)})
    return out


def sample_wallet_root(root):
    """一本只登记了 fixture 那三张卡的账（数据根 = `root`）。"""
    write_setup(root, sample_wallet_assets())
    return Path(root)
