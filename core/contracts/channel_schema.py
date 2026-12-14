"""Fields and filename templates from one resolved source configuration."""
import re

from core.contracts.source_formats import WISE_STATEMENT_CHANNEL, wallet_filename, wise_statement_period


MONTH_RE = re.compile(r"[0-9]{4}-[0-9]{2}")
MULTIPLE_WALLETS = frozenset(('alipay_cn', 'wechat', 'alipayhk'))
MULTI_MAX = 99
ROLE_SOURCE = "source"
ROLE_ENRICHMENT = "enrichment"


def select_channel(document, identifier):
    for row in document.get("channels") or []:
        if row.get("id") == identifier:
            return row
    return None


def role(channel) -> str:
    return (channel or {}).get("role") or ROLE_SOURCE


def is_enrichment(channel) -> bool:
    """辅助单据：只补信息、永不生分录；不是资产来源（不进资产选择、不建
    科目、不算「账单是否收齐」）。"""
    return role(channel) == ROLE_ENRICHMENT


def slots(channel) -> list:
    """固定多实例（微信主号/小号）。解析器写死了这两个，用户不能增减。"""
    return list(channel.get("slots") or [])


def needs(channel) -> list:
    """选中后要用户填的实例参数（三种：必填 / 选填 / 密码类）。"""
    return list((channel or {}).get("needs") or [])


def is_optional(need) -> bool:
    """选填字段（`optional: true`）：缺省/空串 = 未填，**不**提示「请填写」。

    与密码类（`secret: true`）是两回事：密码只进加密库、永不回显；选填
    字段是普通的实例参数，填了就明文存进 setup.yaml、随实例下发（坑 189：
    汇丰 `transfer_tail`）。没写 `optional` 的非密码字段一律必填。
    """
    return bool((need or {}).get("optional")) and not (need or {}).get("secret")


def target_name(channel, month, slot=None, n=None, ext=None) -> str:
    ""








    if not MONTH_RE.fullmatch(str(month or "")):
        raise ValueError(f"月份格式应为 YYYY-MM：{month}")
    if channel.get("community_csv"):
        raise ValueError("Community statements require an explicit account")
    tpl = channel.get("filename")
    if not tpl:
        raise ValueError(f"{channel.get('id')} 不接受上传")
    if "{n}" in tpl:
        n = 1 if n is None else int(n)
        if not 1 <= n <= MULTI_MAX:
            raise ValueError(f"{channel.get('id')} 的序号超出范围：{n}")
        name = tpl.format(month=month, n=n)
        if ext:
            if ext.lower() not in [e.lower() for e in channel.get("ext") or []]:
                raise ValueError(f"{channel.get('id')} 不接受 {ext}")
            name = name.rsplit(".", 1)[0] + ext.lower()
        return name
    if "{slot}" in tpl:
        if not slot:
            raise ValueError(f"{channel.get('id')} 需要指定 slot")
        return tpl.format(month=month, slot=slot)
    return tpl.format(month=month)


def filename_month(name):
    name=str(name).replace('\\','/').rsplit('/',1)[-1]
    if period := wise_statement_period(name):
        return period[0].strftime("%Y-%m")
    parsed=wallet_filename(name)
    if parsed:
        return parsed['month']
    if identity := statement_identity(name):
        return identity[2]
    match=MONTH_RE.search(name)
    return match.group(0) if match else None


def is_multi(channel) -> bool:
    """一个月多份文件（文件名带 `{n}` 序号）。"""
    return bool((channel or {}).get("multi"))


def _name_pattern(channel, slot_key=None):
    tpl = channel.get("filename") or ""
    body = re.escape(tpl.replace("{slot}", slot_key or ""))
    body = body.replace(r"\{month\}", r"[0-9]{4}-[0-9]{2}")
    if "{n}" in tpl:
        body = body.replace(r"\{n\}", r"[0-9]{1,2}")
        stem, _dot, _ext = body.rpartition(r"\.")
        exts = "|".join(re.escape(e.lstrip(".")) for e in channel.get("ext") or [])
        body = f"{stem}\\.(?:{exts})"
    return "^" + body + "$"


def statement_identity(name):
    match = re.fullmatch(r"([a-z0-9_]+)-(acct-[0-9]{4,})-([0-9]{4}-[0-9]{2})[.](pdf|csv)", name.lower())
    return match.groups()[:3] if match else None


def statement_target(channel, month, account_id):
    if (not (channel.get("account_statement") or channel.get("community_csv"))
            or not re.fullmatch(r"acct-[0-9]{4,}", str(account_id))
            or not MONTH_RE.fullmatch(str(month))):
        raise ValueError("Invalid statement owner")
    return f"{channel['id']}-{account_id}-{month}{channel['ext'][0]}"


def channel_for_filename(document, name):
    """反查文件名属于哪个来源；认不出返回 (None, None)。

    返回 (channel, slot)。
    """
    if identity := statement_identity(name):
        channel = select_channel(document, identity[0])
        if channel and channel.get("community_csv"):
            return (channel, None) if name.lower().endswith(".csv") else (None, None)
        if channel and channel.get("account_statement"):
            return channel, None
    if wise_statement_period(name):
        return select_channel(document, WISE_STATEMENT_CHANNEL), None
    wallet = wallet_filename(name)
    if wallet:
        return select_channel(document, wallet['channel']), None
    for c in (row for row in document.get("channels") or [] if row.get("kind") == "file"):
        if c.get("community_csv"):
            continue  # no account-less or extension aliases
        for s in (slots(c) or [{"key": None}]):
            try:
                pat = _name_pattern(c, s["key"])
            except KeyError:
                continue
            candidate = name
            if c.get('account_statement') and name.lower().endswith('.csv'):
                candidate = name[:-4] + c['ext'][0]
            if re.match(pat, candidate, flags=re.IGNORECASE):
                return c, s.get("key")
    return None, None


def wallet_target(channel,month,account_id,ext=None):
    if channel['id'] not in MULTIPLE_WALLETS or not re.fullmatch(r'acct-[0-9]{4,}',str(account_id)):
        raise ValueError('invalid independent wallet identity')
    extension=ext or channel['ext'][0]
    return f"{channel['id']}-wallet-{account_id}-{month}{extension}"


def instance_mode(channel):
    if channel.get("singleton"):
        return "singleton"
    if channel.get('id') in MULTIPLE_WALLETS:
        return 'multiple'
    if channel.get('slots'):
        return 'fixed_slots'
    return 'tail' if any(n.get('key') == 'tail' for n in channel.get('needs') or []) else 'singleton'
