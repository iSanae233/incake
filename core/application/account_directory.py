"""Read-only user-facing account roles, without changing ledger ownership."""
from collections import defaultdict
from core import hierarchy, n26_binding
from core.account_declarations import list_accounts
from core.application import account_source_selection, channel_catalogue
from core.domain.accounting_policy import snapshot
from core.domain.account_vocabulary import (
    BS_CASH_L1, CREDIT_CARD, LEGACY_LINGQIANTONG_ACCOUNT, RECEIVABLE_CN_L1, credit_card, credit_product,
    is_fvadj, ordinary_counter_group, type_of,
)
from core.presentation_amounts import is_crypto_unit


_PRODUCT_TYPES = {"bank": "bank", "cash": "cash", "broker": "investment", "crypto": "crypto", "credit": "credit"}


_GROUPS = (
    ("bank", "银行账户", "Bank accounts"),
    ("cash", "现金与支付钱包", "Cash and payment wallets"),
    ("investment", "证券与基金", "Securities and funds"),
    ("crypto", "加密资产", "Crypto assets"),
    ("credit", "信用与借贷", "Credit and loans"),
    ("inactive", "已停用账户", "Inactive accounts"),
)


def visible_groups(accounts):
    """Order and name only the product groups present in the requested book."""
    visible = {"inactive" if row["status"] == "closed" else row["directory"]["group"]
               for row in accounts if row.get("directory", {}).get("kind") == "product"
               and row["status"] != "deleted"}
    return [dict(id=key, name=label, name_en=english)
            for key, label, english in _GROUPS if key in visible]


def _platforms():
    """Use source templates to recognize a supported securities account family."""
    platforms = {}
    for item in channel_catalogue.supported_channels():
        channel = channel_catalogue.by_id(item["id"])
        templates = channel.get("accounts") or []
        if not templates:
            continue
        first = templates[0]
        head = first["path"]
        if "{" in head or type_of(first.get("cn_l1"), head) != "broker":
            continue
        family = head if first.get("cn_l1") == "交易性金融资产" else head.rsplit(":", 1)[0]
        platforms[item["id"]] = (family, {row["path"] for row in templates if "{" not in row["path"]})
    return platforms


def _platform_members(rows, platforms, declared):
    """A unique channel or canonical old product anchor owns related details."""
    result = defaultdict(set)
    for channel, (head, template) in platforms.items():
        owners = [row for row in rows if row["source"].get("channel") == channel]
        if not owners:
            owners = [row for row in rows if row["source"]["kind"] == "manual" and head in row["beancount_accounts"]]
        if not owners:
            roots = [path for path in template if path.startswith(head + ":") and type_of(None, path) == "broker"]
            owners = [row for row in rows if row["source"]["kind"] == "manual"
                      and set(row["beancount_accounts"]) & set(roots)]
        if len(owners) != 1:
            continue
        owner = owners[0]["id"]
        for row in rows:
            if row["id"] == owner or row["source"]["kind"] != "manual" or len(row["beancount_accounts"]) != 1:
                continue
            account = row["beancount_accounts"][0]
            declaration = declared.get(account, {})
            if declaration.get("counterparty_unified") or declaration.get("counterparty_primary") or declaration.get("account_product"):
                continue
            if account == head or account.startswith(head + ":") or account in template:
                result[row["id"]].add(owner)
    return result


def _wallet_members(rows, result):
    wechat = [row for row in rows if row["source"].get("channel") == "wechat"
              and not account_source_selection.is_wallet_instance(row["source"])]
    alipay = channel_catalogue.by_id("alipay_cn")["accounts"]
    primary = alipay[0]["path"]
    wallet = [row for row in rows if primary in row["beancount_accounts"]]
    balances = {tpl["path"] for tpl in alipay[1:]}
    for row in rows:
        selected = row["beancount_accounts"]
        if row["source"]["kind"] != "manual" or len(selected) != 1:
            continue
        if len(wechat) == 1 and selected[0] == LEGACY_LINGQIANTONG_ACCOUNT:
            result[row["id"]].add(wechat[0]["id"])
        if len(wallet) == 1 and selected[0] in balances and row["id"] != wallet[0]["id"]:
            result[row["id"]].add(wallet[0]["id"])


def _source_methods(row, configured, binding):
    source = row["source"]
    result = []
    if source["kind"] == "channel" and account_source_selection.instance_key(source) in configured:
        definition = channel_catalogue.by_id(source["channel"])
        if definition:
            local = definition["kind"] == "file"
            result.append(dict(kind="local_statement" if local else "online_connection",
                               label="本地账单" if local else "账户连接", channel=source["channel"]))
            if not local:
                for item in channel_catalogue.enrichment_channels():
                    if ((item.get("upload") or {}).get("placement") == "statement"
                            and source["channel"] in item.get("enriches", ())):
                        result.append(dict(kind="local_statement", label=item["name"], channel=item["id"]))
    if (binding and binding["account_id"] == row["id"]
            and binding["account"] in row["beancount_accounts"]):
        result.append(dict(kind="local_statement", label="N26 月结单", channel=n26_binding.CHANNEL))
    for provider in row.get("statement_sources", ()):
        linked = provider.get("binding")
        if (provider.get("community_csv") and linked and linked["account_id"] == row["id"]
                and linked["account"] in row["beancount_accounts"]):
            result.append(dict(kind="local_statement", label=provider["name"], channel=provider["id"]))
    return result or [dict(kind="manual", label="手工维护")]


def _asset_group(declaration, snapshots, product_heads):
    name = declaration["account"]
    classification = declaration["cn_l1"]
    if declaration.get("technical") or declaration.get("measured_position") or is_fvadj(name):
        return None
    if classification == "银行存款":
        return "bank"
    if classification in BS_CASH_L1:
        return "cash"
    if classification == "无形资产":
        if declaration.get("account_product") == "crypto" or any(is_crypto_unit(unit) for unit in declaration["currencies"]):
            return "crypto"
    if name in product_heads or name in snapshots or declaration.get("account_product") == "investment":
        return "investment"
    return None


def _snapshot_accounts(root, policy_files, declared):
    current = set(policy_files.snapshot_accounts(root))
    if any(row["closed"] and row["cn_l1"] == "交易性金融资产" and row["account"] not in current
           for row in declared.values()):
        document, history = policy_files.pair(root, missing_projection=True)
        historical = set(snapshot((history["genesis"] or {}).get("body") or document))
        for change in history["amendments"]:
            former = (change.get("set") or {}).get("fair_value.snapshot")
            if isinstance(former, dict):
                historical.update(former)

        return current | {account for account in historical if declared.get(account, {}).get("closed")}
    return current


def _product(row, group, declared, configured, binding):
    if not group:
        return dict(kind="ledger")
    view = dict(kind="product", group=group, source_methods=_source_methods(row, configured, binding))
    balances = [declared[account]["currencies"] for account in row["beancount_accounts"]
                if account in declared and declared[account]["root"] in ("Assets", "Liabilities")]
    view["currencies"] = list(dict.fromkeys(unit for units in balances for unit in units))
    wise = {item["path"] for item in channel_catalogue.by_id("wise")["accounts"]}
    if group in ("bank", "cash", "credit") and not wise.intersection(row["beancount_accounts"]):
        if balances and all(len(units) == 1 and units == balances[0] for units in balances):
            view["currency"] = balances[0][0]
    return view


def classify(root, rows, *, policy_files, binding=None):
    """Attach a product, member or chart role to each existing registry row."""
    declared = {row["account"]: row for row in list_accounts(root)}
    snapshots = _snapshot_accounts(root, policy_files, declared)
    positions = policy_files.unit_cost(root)
    adjusted = {value[1] for value in positions.values() if len(value) > 1}
    platforms = _platforms()
    levels = hierarchy.derive(declared.values(), unit_cost=positions)
    heads = {head for head, _ in platforms.values()} | {
        account for account, level in levels.items() if level.structural
        and declared[account]["cn_l1"] == "交易性金融资产"
    }
    owners = _platform_members(rows, platforms, declared)
    _wallet_members(rows, owners)
    assets = account_source_selection.valid_assets(root)
    configured = {account_source_selection.instance_key(asset) for asset in assets}
    directory = []
    for row in rows:
        candidate = owners[row["id"]]
        selected = row["beancount_accounts"]
        source = row["source"]
        if len(candidate) == 1:
            account = declared.get(selected[0], {})
            cn_l1 = account.get("cn_l1")
            role = ("technical" if is_fvadj(selected[0]) or selected[0] in adjusted or account.get("measured_position")
                    else "receivable" if cn_l1 == RECEIVABLE_CN_L1
                    else "balance" if cn_l1 in BS_CASH_L1
                    else "investment" if cn_l1 == "交易性金融资产" or selected[0] in heads or selected[0] in positions
                    else "ledger")
            view = dict(kind="member", owner_id=next(iter(candidate)), role=role)
        elif source["kind"] == "channel":
            group = _PRODUCT_TYPES.get(row["type"])
            view = _product(row, group, declared, configured, binding)
        elif len(selected) == 1 and selected[0] in declared:
            account = declared[selected[0]]
            if account["root"] in ("Income", "Expenses"):
                view = dict(kind="category")
            elif ordinary_counter_group(account["account"], account["cn_l1"]) and not credit_product(account):
                view = dict(kind="counterparty")
            else:
                group = ("credit" if credit_product(account) else
                         _asset_group(account, snapshots, heads) if account["root"] == "Assets" else None)
                view = _product(row, group, declared, configured, binding)
        else:
            view = dict(kind="ledger")
        product = {}
        if len(selected) == 1 and credit_card(declared.get(selected[0], {})):
            product["account_product"] = CREDIT_CARD
        directory.append({**row, **product, **channel_catalogue.bank_identity(source), "directory": view})
    products = {r["id"]: r["directory"] for r in directory if r["directory"]["kind"] == "product"}
    for member in directory:
        role = member["directory"]
        if role.get("role") != "balance" or role.get("owner_id") not in products:
            continue
        units = products[role["owner_id"]]["currencies"]
        for account in member["beancount_accounts"]:
            for unit in declared.get(account, {}).get("currencies", []):
                if unit not in units:
                    units.append(unit)
    return directory
