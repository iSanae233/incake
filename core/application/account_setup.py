""










import re

from core.application.channel_catalogue import by_id
from core.contracts.channel_schema import instance_mode, is_enrichment, is_optional, needs, slots
from core.application import account_source_selection as selection
from core.application.account_source_selection import (
    asset_accounts, asset_template, instance_key, instance_label, is_wallet_instance, owning_assets,
)
from core.contracts.account_source_models import template_rows
from core.contracts.account_record_paths import setup_path as _path


TAIL_RE = re.compile(r"^[0-9A-Za-z]{2,8}$")

TAIL_KEYS = ("tail", "transfer_tail")


class SetupError(Exception):
    """选择本身不合法。field 供前端定位控件。"""

    def __init__(self, msg, field=None,options=None):
        super().__init__(msg)
        self.field = field
        self.options = options


# ── 校验与落盘 ──────────────────────────────────────────────────

def assets(root):
    return selection.visible_assets(root)


def valid_assets(root):
    return selection.valid_assets(root)


def is_configured(root):
    return bool(assets(root))


def raw_assets(root, *, read_setup):
    return list(read_setup(root).get("assets") or [])


def valid_raw_assets(root, *, read_setup):
    return [asset for asset in raw_assets(root, read_setup=read_setup) if isinstance(asset, dict)]


def _tpl_rows(asset):
    return template_rows(asset, by_id)


def selection_key(asset):
    """Single-account sources can require a statement tail without supporting separate books of holdings."""
    if instance_mode(by_id(asset["channel"])) == "singleton":
        return (asset["channel"], None, None)
    return instance_key(asset)


def _validate(asset, old=None, secrets=None):
    """`old`：这个实例在落盘前的旧记录（同一个 `instance_key`），用来续填
    **未知键**。校验只认 schema 里写明的键（channel/slot/needs/label）；
    初始化引导之类的调用方会在条目里夹带 schema 之外的字段（如 `n:`），
    这些字段既不校验也不该被当垃圾洗掉——round-trip：入参带了就照抄，
    入参没带（多半是因为 `GET /api/setup`/`instance_view` 从没把它吐给过
    前端）就从旧记录续。

    `secrets`：调用方给的收集袋（list）。密码类字段（needs 里
    `secret: true`，今天只有中行 `pdf_password`）**不进返回值、不落
    setup.yaml**，只把 `(键, 值)` 放进袋子，由 `save()` 交给加密库
    （`core/credentials.add_need_secrets`）。从前这里把明文写进 setup.yaml，
    而解析器只读加密库，两边从未接通（B-54 第五件）。

    **选填字段**（needs 里 `optional: true`，今天只有汇丰 `transfer_tail`，
    坑 189）：空串/null = 未填（**不落键**，setup.yaml 与没有这个字段时逐字节
    相同），不提示「请填写」；填了照常校验格式。**键不发 = 沿用旧记录**——
    与密码字段、未知键同一条续填纪律：哪个调用方只拼了它认得的字段，不该
    顺手把用户填过的值抹掉；要清空就明发空串。
    """
    cid = (asset.get("channel") or "").strip()
    c = by_id(cid)
    if c is None:
        raise SetupError(f"不支持的来源：{cid or '（空）'}", "channel")
    if c.get('bind_existing'):
        raise SetupError("请在已有欧元银行账户中关联 N26 月结单。", "channel")
    if is_enrichment(c):
        # 辅助单据不是资产来源：没有账户、不建科目，上传页按它贴靠的渠道
        # （`enriches`）自动出现，不需要在这里选
        raise SetupError(f"{c['name']}是辅助单据，不是资产来源，不用在这里选",
                         "channel")

    out = {"channel": cid}
    known = {"channel", "label"}

    sl = slots(c)
    if sl and not is_wallet_instance(asset):
        key = (asset.get("slot") or "").strip()
        if key not in {s["key"] for s in sl}:
            raise SetupError(
                f"{c['name']} 需要指明是哪一个（{'/'.join(s['name'] for s in sl)}）",
                "slot")
        out["slot"] = key
        known.add("slot")

    for need in needs(c):
        k = need["key"]
        known.add(k)
        if need.get("secret"):
            # 只进加密库：非空值放进收集袋；空串/缺键 = 本次不新增候选，
            # 库里已有的照旧生效（即「键不发 = 沿用旧值」）。「清空」不再
            # 有意义：库是全账本共用的候选列表（追加不替换）。旧记录里
            # 若还躺着明文（迁移前的存量），由 `prepare()` 统一交给加密库。
            v = str(asset.get(k) or "").strip()
            if v and secrets is not None:
                secrets.append((k, v))
            continue
        if is_optional(need):
            src = asset if k in asset else (old or {})
            v = str(src.get(k) or "").strip()
            if not v:
                continue                  # 未填：不落键
        else:
            v = str(asset.get(k) or "").strip()
            if not v:
                raise SetupError(f"请填写{need['label']}", k)
        if cid == "za_invest" and k == "tail" and not re.fullmatch(r"[0-9]{4}", v):
            raise SetupError("请填写众安投资账号的最后四位数字。", k)
        if k in TAIL_KEYS and not TAIL_RE.fullmatch(v):
            raise SetupError(
                "卡号后四位应为 2-8 位数字或字母" if k == "tail"
                else f"{need['label']}应为 2-8 位数字或字母", k)
        out[k] = v

    label = (asset.get("label") or "").strip()
    out["label"] = label or _default_label(c, out)

    # 未知键：入参优先，入参没带的再从旧记录续（见上）。
    if isinstance(asset, dict):
        for k, v in asset.items():
            if k not in known and k not in out:
                out[k] = v
    if old:
        for k, v in old.items():
            if k not in known and k not in out:
                out[k] = v
    return out


def _default_label(c, a):
    """用户没起名时给个一眼能认出来的名字。"""
    if a.get("slot"):
        s = next((x for x in slots(c) if x["key"] == a["slot"]), {})
        return f"{c['name']}（{s.get('name', a['slot'])}）"
    if a.get("tail"):
        return f"{c['name']} {a['tail']}"
    return c["name"]


def _secret_keys(asset):
    """这条记录所属渠道的密码类字段键（needs 里 `secret: true` 的）。"""
    c = by_id((asset.get("channel") or "") if isinstance(asset, dict) else "")
    return [n["key"] for n in ((c or {}).get("needs") or []) if n.get("secret")]


def _legacy_secret_pairs(assets):
    """存量 setup.yaml 里还躺着的明文密码 → `[(键, 值)]`（迁移用）。"""
    out = []
    for a in assets:
        if not isinstance(a, dict):
            continue
        for k in _secret_keys(a):
            v = str(a.get(k) or "").strip()
            if v:
                out.append((k, v))
    return out


def prepare(root, raw_assets, *, allow_remove=False, read_setup, currencies):
    """只校验、不落盘：`(clean, secrets)`。

    `clean` 是将要整体写进 setup.yaml 的清单（**不含任何密码类字段**）；
    `secrets` 是要交给加密库的 `[(键, 值)]`——本次入参里新填的，加上旧
    文件里迁移前的明文存量（整体重写之后它们就不在 yaml 里了）。

    拆出来是为了 `PUT /api/setup` 能「先把会失败的全校验完，再动盘」
    （B-54 第六件：从前 setup 先写、科目后炸，保存成功了却回 400）。
    """
    old_assets = valid_raw_assets(root, read_setup=read_setup)
    old_idx = {instance_key(a): a for a in old_assets}
    new_by_id = {a['account_id']: a for a in old_assets if is_wallet_instance(a)}
    if any(a.get('account_id') for a in raw_assets if isinstance(a, dict)):
        from core import account_identity
        known_by_id = {r['id']:r for r in account_identity.generate(root)}
    else:
        known_by_id = {}
    clean, secrets = [], []
    seen = set()
    for a in raw_assets:
        if isinstance(a, dict):
            a = dict(a)
            rid = a.get('account_id')
            if rid and rid not in known_by_id:
                raise SetupError('账户身份已改变，请刷新后重试', 'account_id')
            old_instance = new_by_id.get(rid)
            if old_instance:
                if a.get('channel') != old_instance['channel']:
                    raise SetupError('账户来源不能更换', 'channel')
                a['instance_version'] = 2
                if a.get('slot') or a.get('tail'):
                    raise SetupError('独立钱包账户不使用旧主号、小号或尾号身份，请刷新后保存', 'account_id')
            elif a.get('instance_version') == 2:
                raise SetupError('请通过添加账户入口创建独立账户', 'account_id')
            elif rid:
                source=known_by_id[rid]['source']
                previous=old_idx.get(instance_key(source))
                if source.get('kind')!='channel' or not previous:
                    raise SetupError('这个身份不属于当前来源，不能通过保存重新启用已删除账户', 'account_id')
                for field in ('channel','slot','tail'):
                    if field in a and (a.get(field) or None)!=(previous.get(field) or None):
                        raise SetupError('账户身份不能更换，请使用添加账户入口', 'account_id')
                    if field in previous:
                        a[field]=previous[field]
            elif (not rid and instance_key(a) not in old_idx
                  and any(x['channel']==a.get('channel') for x in new_by_id.values())):
                raise SetupError('独立账户缺少身份，请刷新账户列表后再保存', 'account_id')
        old = old_idx.get(instance_key(a)) if isinstance(a, dict) else None
        v = _validate(a, old, secrets)
        if is_wallet_instance(v):
            from core import wallet_catalogue
            if v['channel']!='alipayhk' and (v.get('funding_account_id') or v.get('funding_sub_account')):
                raise SetupError('这个来源不需要指定出资账户', 'funding_account_id')
            try:
                unchanged=(old and is_wallet_instance(old)
                           and all(v.get(k)==old.get(k) for k in ('funding_account_id','funding_sub_account')))
                if not unchanged:
                    wallet_catalogue.funding_account(root,v.get('funding_account_id'),sub=v.get('funding_sub_account'),currencies=currencies)
            except wallet_catalogue.WalletError as e:
                raise SetupError(str(e),e.field,e.options) from None
        key = selection_key(v)
        if key in seen:
            if instance_mode(by_id(v["channel"])) == "singleton":
                raise SetupError(f"{by_id(v['channel'])['name']}在这本账中只能添加一个账户。", "channel")
            raise SetupError(f"{v['label']} 重复选了两次", "channel")
        seen.add(key)
        clean.append(v)
    if not allow_remove and not set(new_by_id) <= {a.get('account_id') for a in clean}:
        raise SetupError('账户列表已有更新，请刷新后再保存；移除账户请使用删除入口', 'account_id')
    return clean, _legacy_secret_pairs(old_assets) + secrets


def _store_secrets(root, secrets, *, add_secrets):
    from core.contracts.credential_values import CredentialError

    try:
        return add_secrets(root, secrets)
    except CredentialError as e:
        raise SetupError(str(e), e.field)


def save(root, raw_assets, prepared=None, *, allow_remove=False, read_setup, write_setup, currencies, add_secrets):
    """整体替换选择。返回落盘后的清单。

    密码类字段**只进加密库**（`config/secrets/pdf.yaml`，DPAPI），且**先**
    进库、**后**写 setup.yaml：库写失败时 yaml 原样不动（存量明文还在，
    不丢）；反过来的顺序会出现「yaml 已抹掉明文、库里却没有」的窗口。

    `prepared`：调用方已经 `prepare()` 过的结果（`PUT /api/setup` 先校验
    全部再落盘时用），省一遍校验；缺省就地 `prepare()`。
    """
    clean, secrets = prepared if prepared is not None else prepare(root, raw_assets, allow_remove=allow_remove, read_setup=read_setup, currencies=currencies)
    _store_secrets(root, secrets, add_secrets=add_secrets)
    write_setup(root, {"version": 1, "assets": clean})
    return clean


def migrate_secrets(root, *, read_setup, write_setup, add_secrets):
    """一次性迁移：setup.yaml 里迁移前存下的明文密码搬进加密库，再从
    yaml 里抹掉。返回迁走的**条数**（永不返回值）。幂等：没有明文就不写
    任何文件（mtime 不动）。

    只动密码类字段那几个键，其余一字不改——包括 `valid_assets()` 会跳过
    的坏条目（那是资产选择页要回显给人看的，见 `assets()` 文档串）。
    """
    p = _path(root)
    if not p.exists():
        return 0
    doc = read_setup(root)
    if not isinstance(doc, dict):
        return 0
    raw = list(doc.get("assets") or [])
    hits = [(a, [k for k in _secret_keys(a) if k in a])
            for a in raw if isinstance(a, dict)]
    if not any(keys for _a, keys in hits):
        return 0
    pairs = _legacy_secret_pairs(raw)
    _store_secrets(root, pairs, add_secrets=add_secrets)
    cleaned = []
    for a in raw:
        if isinstance(a, dict):
            drop = set(_secret_keys(a))
            a = {k: v for k, v in a.items() if k not in drop}
        cleaned.append(a)
    write_setup(root, {**doc, "assets": cleaned})
    return len(pairs)





def account_decls(root, opened_on):
    """选中的来源要建哪些科目。交给 core/booking.py 落盘。"""
    return account_decls_for(valid_assets(root), opened_on)


def account_decls_for(assets, opened_on):
    """同 `account_decls`，但吃一份**还没落盘**的清单（`prepare()` 的
    `clean`）——`PUT /api/setup` 要在写 setup.yaml 之前把科目也校验完。"""
    decls = []
    for a in assets:
        if not isinstance(a, dict):
            continue
        for tpl, fmt in _tpl_rows(a):
            try:
                path = tpl["path"].format(**fmt)
                cn_l2 = tpl["cn_l2"].format(**fmt)
            except KeyError:
                continue                  # 模板要的参数没填，跳过而不是炸
            decls.append({
                # `ccy` 是**主币种**（注册表按它推列报币，见 asset_template）；
                # 多币种科目另写 `ccys` 列全部允许币种。beancount 的 open 会把
                # 币种写死，漏声明一个币种就是那个币种的 posting 被 bean-check
                # 拒掉（众安投资现金：美股交收 USD、港股交收 HKD）。
                "account": path,
                "currencies": list(tpl.get("ccys") or [tpl["ccy"]]),
                "cn_l1": tpl["cn_l1"], "cn_l2": cn_l2,
                "date": opened_on, "note": "",
            })
    return decls














def instance_view(asset, root=None, *, secret_configured):
    """账户实例的**可外传**形态。

    只挑身份与显示用的字段：迁移前的存量 `setup.yaml` 里同一条记录可能
    还躺着 pdf_password 明文，整条 dict 直接进 API 响应就是把密码发给前端
    （坑 87）。密码类字段只吐「配没配」的布尔，不吐值——与
    `core/credentials.py` 的 `status()` 同一口径。

    「配没配」问的是**加密库**（`credentials.need_secret_configured`，解析器
    读的就是那一份），不是这条记录里有没有键——B-54 第五件：从前问的是
    setup.yaml，界面显示「已配置」而解析器根本读不到。`root` 缺省时（没有
    账本上下文的调用方）一律报 False：宁可说「没配」也不编一个「配了」。

    渠道 needs 里 `tail` 之外的**非密码**实例参数（今天只有汇丰的选填
    `transfer_tail`，坑 189）原样下发：键在渠道声明了它时出现，未填为
    `None`。它们是可外传的普通参数（密码类才不回值），前端「补充信息」
    要回显它、整体保存时原样带回。
    """
    c = by_id(asset.get("channel") or "") or {}
    secret_keys = [n["key"] for n in needs(c) if n.get("secret")]
    params = {}
    for n in needs(c):
        k = n["key"]
        if n.get("secret") or k in ("tail", "slot", "label", "channel"):
            continue
        v = asset.get(k)
        params[k] = (str(v).strip() or None) if v is not None else None
    if secret_keys and root is not None:
        secrets = {k: secret_configured(root, k)
                   for k in secret_keys}
    else:
        secrets = {k: False for k in secret_keys}
    return {
        "channel": asset.get("channel"),
        **({'account_id':asset['account_id'],
            **({'funding_account_id':asset.get('funding_account_id'),
                'funding_sub_account':asset.get('funding_sub_account')} if asset['channel']=='alipayhk' else {})}
           if is_wallet_instance(asset) else {}),
        "slot": asset.get("slot"),
        "tail": asset.get("tail"),
        **params,
        "label": instance_label(asset),
        "name": c.get("name") or asset.get("channel"),
        "kind": c.get("kind"),
        "accounts": asset_accounts(asset),
        "secrets": secrets,
    }


def channel_by_account(root):
    """科目 → 渠道 id 的**整张反查表**（勾选清单只读一遍）。

    与 `owning_assets()` 是同一条反查、同一份模板展开（`asset_accounts`），
    区别只在方向与代价：`owning_assets` 回答「这一个科目属于谁」（删除
    向导每次只问一个科目），本函数回答「全部科目分别属于谁」——序时账
    一次要给几千行标渠道，逐行调 `owning_assets` 就是几千趟
    `setup.yaml` 磁盘读（`core/account_delete._account_count` 的文档串
    记着同一个教训）。

    **只认展开后的整名，不做前缀匹配**：`Assets:CN:Alipay` 与
    `Assets:CN:Alipay:Yuebao` 都在模板里、各自成键；模板之外的科目
    （手工建的、期初建仓带出来的标的科目 `Assets:Invest:ZA:<代码>`）
    不属于任何账户，如实缺席——按前缀"猜"一个渠道出来，与「不知道」
    是两回事，而下游（渠道筛选、按渠道对账）会把猜的当事实。

    同一个整名落到两个不同渠道上时（`setup.save()` 按 (渠道, slot, tail)
    查重，正常路径下不可能；手改 `setup.yaml` 可以造出来）该键记 `None`
    ——**歧义就是不知道**，不取第一条。删除向导那边取第一条是因为它
    宁可删得保守，这里没有那个理由。
    """
    out = {}
    for a in valid_assets(root):
        cid = a.get("channel")
        for acc in asset_accounts(a):
            if acc in out and out[acc] != cid:
                out[acc] = None
            else:
                out.setdefault(acc, cid)
    return out
