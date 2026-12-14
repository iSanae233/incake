"""Account identity and account templates derived from explicit source facts."""
import re

from core.contracts.channel_schema import MULTIPLE_WALLETS, slots


def template_rows(asset, lookup):
    """一条资产选择展开成的科目模板行 `[(tpl, fmt)]`。

    `fmt` = 实例参数（tail 等）叠上 slot 定义，供 `tpl` 里的占位符取值。
    渠道注册表里删掉的来源静默跳过——与 `my_channels` 同一条约定。
    """
    c = lookup(asset.get("channel") or "")
    if c is None:
        return []
    if is_wallet_instance(asset):
        cid = asset['channel']
        family = {'alipay_cn':'Alipay', 'wechat':'WeChat', 'alipayhk':'AlipayHK'}[cid]
        region, ccy = ('HK','HKD') if cid == 'alipayhk' else ('CN','CNY')
        token = 'A'+asset['account_id'].split('-',1)[1]
        base = f'Assets:{region}:Wallets:{family}:{token}'
        label = instance_label(asset, lookup)
        rows = [dict(path=base+':Balance', ccy=ccy, cn_l1='其他货币资金', cn_l2='{wallet_label}')]
        if cid == 'alipay_cn':
            rows.append(dict(path=base+':Yuebao', ccy=ccy, cn_l1='其他货币资金', cn_l2='{wallet_label} 余额宝'))
            liability=f'Liabilities:{region}:Wallets:{family}:{token}'
            rows.extend([dict(path=liability+':Huabei',ccy=ccy,cn_l1='其他应付款',cn_l2='{wallet_label} 花呗'),
                         dict(path=liability+':DouyinMonthly',ccy=ccy,cn_l1='其他应付款',cn_l2='{wallet_label} 月付')])
        if cid == 'wechat':
            rows.append(dict(path=base+':LingQianTong',ccy=ccy,cn_l1='其他货币资金',cn_l2='{wallet_label} 零钱通'))
        return [(tpl,{'wallet_label':label}) for tpl in rows]
    slot = next((s for s in slots(c) if s["key"] == asset.get("slot")), {})
    return [(tpl, {**asset, **slot}) for tpl in (c.get("accounts") or [])]


def asset_accounts(asset, lookup):
    """这一条资产选择会建出哪些科目（只要科目名，升序不去重）。"""
    out = []
    for tpl, fmt in template_rows(asset, lookup):
        try:
            out.append(tpl["path"].format(**fmt))
        except KeyError:
            continue                      # 模板要的参数没填，跳过而不是炸
    return out


def asset_template(asset, lookup):
    """这条资产选择的模板**首行**：`(cn_l1, 展开后的科目名, 币种)`。

    账户注册表拿它推「这是张银行卡还是个券商账户」与主币种
    （`core/accounts_registry.py`）。开这个口子是为了让注册表不必自己再
    format 一遍占位符——模板展开只许有 `_tpl_rows` 这一份实现。
    模板参数没填全时退回原始 path（只用于推类型，不会当科目名落盘）。
    """
    rows = template_rows(asset, lookup)
    if not rows:
        return "", "", ""
    tpl, fmt = rows[0]
    try:
        path = tpl["path"].format(**fmt)
    except KeyError:
        path = str(tpl.get("path") or "")
    return str(tpl.get("cn_l1") or ""), path, str(tpl.get("ccy") or "")


def instance_label(asset, lookup):
    """这个账户在界面上的名字（用户起的名 > 渠道名 > 渠道 id）。"""
    c = lookup(asset.get("channel") or "") or {}
    return (asset.get("label") or c.get("name") or asset.get("channel") or "")


def is_wallet_instance(asset):
    return (asset.get('instance_version') == 2
            and asset.get('channel') in MULTIPLE_WALLETS
            and re.fullmatch(r'acct-[0-9]{4,}', str(asset.get('account_id') or '')) is not None)


def instance_key(asset):
    """实例身份三元组——与 `save()` 的查重键同一口径。"""
    if is_wallet_instance(asset):
        return (asset['channel'], '@wallet', asset['account_id'])
    return (asset.get("channel"), asset.get("slot"), asset.get("tail"))


def owning_assets(assets, account, lookup):
    """哪些资产来源实例名下有这个科目。

    返回 `[{"asset": 原始记录, "accounts": 名下全部科目}]`。空列表 = 手工
    科目（不属于任何账户），删除时维持单科目语义。
    """
    rows = []
    for a in assets:
        accs = asset_accounts(a, lookup)
        if account in accs:
            rows.append({"asset": a, "accounts": accs})
    return rows


def channel_rows(assets, lookup):
    ""









    out = []
    for a in assets:
        c = lookup(a["channel"])
        if c is None:
            continue                      # 注册表里删掉的来源，静默跳过
        out.append({
            "channel": c["id"], "slot": a.get("slot"), "tail": a.get("tail"),
            **({'account_id':a['account_id'], 'instance_version':2}
               if is_wallet_instance(a) else {}),
            "name": a.get("label") or c["name"],
            "kind": c.get("kind"),
            "source": c.get("source"),
            "ext": list(c.get("ext") or []),
            "secret_file": c.get("secret_file"),
        })
    return out
