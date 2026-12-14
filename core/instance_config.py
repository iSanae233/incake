""































import re
import sys
from pathlib import Path

# 产品类型里算「卡」的两种（`core/accounts_registry.TYPES`）
CARD_TYPES = ("bank", "credit")



_TAIL4 = re.compile(r"^[0-9]{4}$")


def _warn(msg):
    print(f"[实例配置] {msg}", file=sys.stderr)


def _split(account):
    ""
    parts = str(account or "").split(":")
    if len(parts) < 3 or not all(parts):
        return None
    return ":".join(parts[:-2]), parts[-2], parts[-1]


def setup_assets(root):
    """`setup.yaml` 里形状对得上的实例；没有根/没有文件/读坏了 → `[]`。"""
    if root is None:
        return []
    from core import account_sources as setup_mod

    if not (Path(root) / "config" / "setup.yaml").is_file():
        return []
    try:
        return setup_mod.valid_assets(root)
    except Exception as e:                         # noqa: BLE001 见模块文档串「不崩」
        _warn(f"读不了 setup.yaml（{type(e).__name__}），卡号表与渠道科目按空处理")
        return []


def _setup_card_rows(assets):
    ""
    from core import account_sources as setup_mod

    out = []
    for a in assets:
        tail = str(a.get("tail") or "").strip()
        if not tail:
            continue
        for acc in setup_mod.asset_accounts(a):
            parts = _split(acc)
            if parts and parts[2] == tail:
                out.append((acc, tail))
    return out


def _ledger_card_rows(root):
    ""
    if root is None or not (Path(root) / "accounts.bean").is_file():
        return []
    try:
        from core.adapters.account_declaration_file import list_accounts

        declared = list_accounts(root)
    except Exception as e:                         # noqa: BLE001 见模块文档串「不崩」
        _warn(f"读不了 accounts.bean（{type(e).__name__}），手工卡账户不进卡号表")
        return []
    from core.domain.account_vocabulary import type_of
    from core.community_statements import BINDING_FILE, _all_records, _read_bindings

    # A community statement identifier is not a card number, even if an
    # account path happens to end with the same four digits.
    community = ({b["account"] for b in _all_records(_read_bindings(root))}
                 if (Path(root) / BINDING_FILE).is_file() else set())
    out = []
    for r in declared:
        acc = r["account"]
        if acc in community:
            continue
        parts = _split(acc)
        if not parts or not _TAIL4.fullmatch(parts[2]):
            continue
        if type_of(r.get("cn_l1"), acc) not in CARD_TYPES:
            continue
        out.append((acc, parts[2]))
    return out


def _merge(tiers, consequence="钱包账单里这张卡不自动归属"):
    ""
    chosen = {}
    for rows in tiers:
        by_tail = {}
        for acc, tail in rows:
            by_tail.setdefault(tail, set()).add(acc)
        for tail, accs in by_tail.items():
            if tail in chosen:
                continue
            if len(accs) > 1:
                _warn(f"尾号 {tail} 同时对应 {len(accs)} 个科目"
                      f"（{'、'.join(sorted(accs))}），{consequence}")
                continue
            chosen[tail] = next(iter(accs))
    return chosen


def card_accounts(root, assets=None, *, allowed=None):
    ""
    if assets is None:
        assets = setup_assets(root)
    rows = _setup_card_rows(assets) + _ledger_card_rows(root)
    chosen = _merge([[row for row in rows if allowed is None or row[0] in allowed]])
    out = {}
    for tail, acc in sorted(chosen.items(), key=lambda kv: kv[1]):
        prefix, bank, _t = _split(acc)
        out.setdefault(prefix, {}).setdefault(bank, []).append(tail)
    return out


def _heads(assets, cid):
    """该渠道每个实例的模板首行科目（去重保序）。"""
    from core import account_sources as setup_mod

    out = []
    for a in assets:
        if a.get("channel") != cid:
            continue
        if cid in ('alipay_cn','wechat','alipayhk') and setup_mod.is_wallet_instance(a):
            continue  # Dynamic new instances must not change legacy defaults.
        accs = setup_mod.asset_accounts(a)
        if accs and accs[0] not in out:
            out.append(accs[0])
    return out


def _single(assets, cid):
    heads = _heads(assets, cid)
    return heads[0] if len(heads) == 1 else None


def _own_transfer_rows(assets):
    """Declared bank references, including a separate transfer number when present."""
    from core import account_sources as setup_mod

    from core.application.channel_catalogue import by_id
    out = []
    for a in assets:
        if not (by_id(a.get("channel")) or {}).get("bank_funding"):
            continue
        accs = setup_mod.asset_accounts(a)
        if not accs:
            continue
        for k in ("tail", "transfer_tail"):
            t = str(a.get(k) or "").strip()
            if _TAIL4.fullmatch(t):
                out.append((accs[0], t))
    return out


def statement_owners(root):
    ""
    from core.account_identity import generate
    return {(r['source']['channel'], r['id']): r['beancount_accounts'][0]
            for r in generate(root) if r['status'] != 'deleted' and r['beancount_accounts']
            and r['source'].get('kind') == 'channel'}


def bank_statement(source, txn, owners=None):
    """A wallet posting to a bank account isn't a statement from that bank."""
    from core.application import channel_catalogue as channels
    provider, _ = channels.owner_of(source)
    if (not provider or not provider.get('bank_funding') or not provider.get('account_statement')
            or Path(source).suffix.lower() not in provider['ext'] or not txn.postings):
        return False
    cid = provider['id']
    meta = txn.meta or {}
    methods = {'za': 'ZA Bank', 'hsbc': 'HSBC One'}
    if cid == 'boc':
        # BOC's native importer records the transaction channel and category
        # instead of a payment_method. Don't accept an unrelated wallet leg.
        if meta.get('payment_method') or not {'source', 'imported_category'} <= meta.keys():
            return False
    elif cid not in methods or meta.get('payment_method') != methods[cid]:
        return False
    identity = channels.statement_identity(source)
    month = identity[2] if identity else channels.filename_month(source)
    if month != txn.date.strftime('%Y-%m'):
        return False
    account = txn.postings[0].account
    key = meta.get('source_account_id')
    if identity:
        if key and key != identity[1]:
            return False
        key = identity[1]
    if key:
        return (owners or {}).get((cid, key)) == account
    # An unscoped legacy file still needs the original bank marker and the
    # matching cash leg. A book with several owners must supply an identity.
    candidates = [a for (channel, _), a in (owners or {}).items() if channel == cid]
    return candidates == [account] or (not owners and cid in methods)


def derive(root, unknown_income="Income:Uncategorized"):
    ""
    assets = setup_assets(root)
    za = _single(assets, "za")
    from core.application.channel_catalogue import by_id
    from core.wallet_funding import links
    from core import account_identity, account_sources
    bindings = links(root)
    owners = {}
    cash_authority = {}
    legacy = {}
    if root and assets:
        index = account_identity.index_by_instance(account_identity.generate(root))
        from core.statement_ownership import statement_owners
        owners = statement_owners(assets, index)
        for asset in assets:
            cid = asset["channel"]
            row = index.get(account_sources.instance_key(asset))
            if row and not account_sources.is_wallet_instance(asset) and row["status"] != "deleted":
                legacy[(cid, asset.get("slot"))] = row["id"]
        for (cid, _), account in owners.items():
            cash_authority[account] = not by_id(cid).get("wallet_cash", False)
    if root:
        from core.adapters.account_declaration_file import list_accounts
        for dec in list_accounts(root):
            if dec["account"] not in cash_authority and dec.get("currencies"):
                cash_authority[dec["account"]] = "CNY" not in dec["currencies"]
    references = _own_transfer_rows(assets)
    # A hand-entered card can make a tail ambiguous, not create an automatic target.
    tails = {tail for _, tail in references}
    references.extend(row for row in _ledger_card_rows(root) if row[1] in tails)
    own = _merge([references], "转去这个尾号的本人转账不自动归属")
    # An institution's legal name is shared by unrelated customers.
    providers = {account: cid for (cid, _), account in owners.items()
                 if (by_id(cid) or {}).get('bank_funding')}
    return {
        "card_accounts": card_accounts(root, assets),
        "hsbc_account": _single(assets, "hsbc"),
        "za_account": za,
        "statement_cash": cash_authority,
        "statement_owners": owners,
        "legacy_owners": legacy,
        "wallet_links": bindings,
        "alipayhk_funding": _single(assets, "alipayhk"),
        "wise_topup": unknown_income,
        "bank_providers": providers,
        "bank_references": own,
        "za_own_transfers": {key: target for key, target in own.items() if target != za},
    }


def apply(cfg, root):
    ""







    inst = derive(root, cfg.get("unknown_income_account")
                  or "Income:Uncategorized")
    out = dict(cfg)
    out["card_accounts"] = inst["card_accounts"]
    out["statement_cash"] = inst["statement_cash"]
    out["statement_owners"] = inst["statement_owners"]
    out["bank_providers"] = inst["bank_providers"]
    out["bank_references"] = inst["bank_references"]
    out["wallet_links"] = inst["wallet_links"]
    out["legacy_owners"] = inst["legacy_owners"]
    imps = dict(cfg.get("importers") or {})
    imps["hsbc_pdf"] = {**(imps.get("hsbc_pdf") or {}),
                        "account": inst["hsbc_account"]}
    imps["za"] = {**(imps.get("za") or {}),
                  "account": inst["za_account"],
                  "own_transfer_map": inst["za_own_transfers"]}
    imps["alipayhk"] = {**(imps.get("alipayhk") or {}),
                        "funding_account": inst["alipayhk_funding"]}
    imps["wise"] = {**(imps.get("wise") or {}),
                    "topup_account": inst["wise_topup"]}
    out["importers"] = imps
    return out
