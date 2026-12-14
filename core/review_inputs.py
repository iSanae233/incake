"""Read account roles and the original transaction inputs for the review domain."""
from functools import lru_cache, wraps
from pathlib import Path

from core.account_declarations import account_names, category_inputs
from core.application.saved_review import read_overrides, recorded_items
from core.contracts.account_declaration_rows import account_rows
from core.application.extracted_transactions import _extract_cache, extracted_txns
from core.domain.decision_rules import Catalog
from core.domain.accounting_policy import currencies
from core.domain import review_decisions

_accounts_cache = {}


def account_catalog(root, *, policy_files, month=None, find_original=None, memoize_refunds=False, approved_records=None):
    from core import hierarchy
    from core.application.account_source_selection import asset_accounts, valid_assets
    from core.account_declarations import list_accounts
    from core.application.account_availability import retired_accounts as deleted_accounts
    from core.domain.account_vocabulary import counterparty_identities
    from core.domain.cashflow import CASH_CN_L1
    rows = list_accounts(root)
    gone = deleted_accounts(root)
    pol = policy_files.optional_projection(root) or {}
    fiat = currencies(pol)
    assets = valid_assets(root)
    channel_accounts = {account for asset in assets for account in asset_accounts(asset)}
    kraken_accounts = {
        account
        for asset in assets
        if asset.get("channel") == "kraken"
        for account in asset_accounts(asset)
    }
    levels = hierarchy.derive(rows, unit_cost=(pol.get("fair_value") or {}).get("unit_cost") or {})
    out = Catalog(approved_records=approved_records or {},
                  find_original=find_original, memoize_refunds=memoize_refunds)
    for r in rows:
        r = dict(r)
        level = levels.get(r["account"])
        r["structural"] = bool(level and level.structural)
        r["technical"] = hierarchy.is_fvadj(r["account"]) or bool(level and level.l3_source == "durables")
        r["available"] = not r["closed"] and r["account"] not in gone
        r["source_owned"] = r["account"] in channel_accounts
        r["role"] = {"Assets": "asset", "Liabilities": "liability",
                      "Income": "income", "Expenses": "expense"}.get(r["root"], "other")
        r["category_side"] = {"Income": "inc", "Expenses": "exp"}.get(r["root"])
        if r["root"] == "Assets":
            r["transfer_currencies"] = (fiat if r["account"] in kraken_accounts
                                         else None if r.get("cn_l1") in CASH_CN_L1 else [])
        else:
            r["transfer_currencies"] = []
        r["name"] = r.get("cn_l2") or r.get("cn_l1") or r["account"]
        out[r["account"]] = r
    for account, identity in counterparty_identities(out).items():
        out[account].update({key: value for key, value in identity.items() if key != "account"})

    if month:
        @lru_cache(maxsize=1)
        def saved_counter_items():
            # Never take replay authority from a merged request or a projected
            # queue: those may already contain the proposed replacement.
            saved = {}
            for item in recorded_items(root, month):
                gid = item.get("id")
                saved[gid] = item if gid not in saved else None
            return saved

        out.saved_counter_item = lambda gid: saved_counter_items().get(gid)
    return out


def _read_scoped(fn):
    @wraps(fn)
    def scoped(*args, **kwargs):
        from core.refund_scope import read_scope
        with read_scope():
            return fn(*args, **kwargs)
    return scoped


def accounts(root):
    """可选科目：**已 open 且未 close**，按中文一级科目分组。

    白名单同时是 PATCH 的校验依据——同一份数据两个用途，一处实现。
    已销户科目必须扣掉：apply 阶段完全不校验，选了要到 close 的 bean-check
    才炸，且错误信息里没有任何「是审核队列填错的」线索。
    """
    observed, revision = category_inputs(Path(root))
    if observed is None:
        return []
    path, _ = observed
    hit = _accounts_cache.get(str(path))
    if hit and hit[0] == revision:
        return hit[1]

    rows = []
    for entry in account_rows(observed):
        account = entry["account"]
        if entry["closed"] or not account.startswith(("Expenses:", "Income:")):
            continue
        if account.endswith(":Uncategorized"):
            continue
        l1 = entry["cn_l1"]
        rows.append({
            "account": account,
            "cn_l1": l1,
            "cn_l2": entry["cn_l2"] or l1 or account,
            "side": "exp" if account.startswith("Expenses:") else "inc",
        })

    groups, order = {}, []
    for r in sorted(rows, key=lambda r: (r["side"] != "exp", r["cn_l1"], r["account"])):
        k = (r["side"], r["cn_l1"])
        if k not in groups:
            groups[k] = {"cn_l1": r["cn_l1"], "side": r["side"], "rows": []}
            order.append(k)
        groups[k]["rows"].append(r)
    out = [groups[k] for k in order]
    _accounts_cache[str(path)] = (revision, out)
    return out


def allowed_accounts(root):
    return {r["account"] for g in accounts(root) for r in g["rows"]}


def counter_accounts(root, *, policy_files):
    ""
    from core.domain.account_vocabulary import counter_account_option
    from core.domain.decision_rules import counter_account_leaf

    return [counter_account_option(row) for row in account_catalog(root, policy_files=policy_files).values()
            if counter_account_leaf(row)]


def transfer_accounts(root, *, policy_files):
    ""










    rows = []
    for a in account_catalog(root,policy_files=policy_files).values():
        if (a["role"] != "asset" or not a["available"] or a["structural"] or a["technical"]
                or a.get("transfer_currencies",[])==[]):
            continue
        rows.append({
            "account": a["account"],
            "name": a.get("cn_l2") or a.get("cn_l1") or a["account"],
            "cn_l1": a.get("cn_l1") or "",
            "root": a.get("root") or a["account"].split(":")[0],
            "currencies": list(a.get("transfer_currencies") if a.get("transfer_currencies") is not None else a.get("currencies") or []),
        })
    rows.sort(key=lambda r: (r["cn_l1"], r["account"]))
    return rows


def allowed_transfer_accounts(root, *, policy_files):
    return {r["account"] for r in transfer_accounts(root,policy_files=policy_files)}
