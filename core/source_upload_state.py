"""Read the file, channel and account facts used by uploads and the source catalogue."""
from collections import Counter
import re
from pathlib import Path

from core.application import channel_catalogue as channels_mod
from core import account_identity as registry_mod, n26_binding
from core.application import account_source_selection as setup_mod
from core.account_dates import declaration_in_month
from core.account_declarations import list_accounts
from core.adapters.upload_files import file_facts as _stat, file_snapshot, visible_files as _visible_files
from core.contracts.errors import WalletError
from core.statement_ownership import inspect_month, statement_owners


class UploadError(Exception):
    """请求本身不合法。field 供前端定位到具体控件。"""

    def __init__(self, msg, field=None, status=400, options=None):
        super().__init__(msg)
        self.field = field
        self.status, self.options = status, options


def _month_or_raise(month):
    if not channels_mod.MONTH_RE.fullmatch(str(month or "")):
        raise UploadError(f"月份格式应为 YYYY-MM：{month}", "month")
    return str(month)


def state(root, month, *, reads):
    with reads.upload_read(root):
        return _state(root, month, reads=reads)


def _state(root, month, *, reads):
    ""



    root = Path(root)
    try:
        reads.require_upload_ready(root)
    except WalletError as e:
        raise UploadError(str(e),e.field,e.status,e.options) from None
    _month_or_raise(month)
    d = root / "imports" / month
    # Reject redirects before observing names, sizes or receipts in another
    # ledger. Missing monthly folders still represent an empty upload list.
    try:
        unsafe = (d.parent.is_symlink() or d.is_symlink()
                  or d.resolve() != root.resolve() / "imports" / month)
    except (OSError, RuntimeError):
        unsafe = True
    if unsafe:
        raise UploadError("无法核实本月账单目录，请检查当前账本。", "month", 409)
    present = {f.name: f for f in _visible_files(d)}

    # **只看用户选中的来源**。原先遍历平台全部 file 渠道，于是只用支付宝的人
    # 会永远看到「还差 6 个渠道」——那 6 个是别人的账户。
    mine = setup_mod.my_channels(root)






    registered = registry_mod.generate(root)
    reg_idx = registry_mod.index_by_instance(registered)
    statements = inspect_month(root, month, statement_owners(mine, reg_idx), paths=present.values())
    declared={r['account']:r for r in list_accounts(root)}
    rows, claimed, skipped = [], set(), []
    for m in mine:
        if m["kind"] != "file":
            continue
        c = channels_mod.by_id(m["channel"])
        acct = reg_idx.get(setup_mod.instance_key(m))
        if channels_mod.is_enrichment(c):
            continue                      # 辅助单据不是资产来源，见 _enrichment_rows
        try:
            name = (channels_mod.wallet_target(c,month,m['account_id']) if setup_mod.is_wallet_instance(m)
                    else channels_mod.target_name(c, month, m.get("slot")))
        except ValueError:



            skipped.append({"id": m["channel"], "name": m["name"],
                            "reason": "该账户与同类首个账户共用一份账单，"
                                      "不单独出现在上传清单里"})
            continue
        if c.get("account_statement") and acct:
            name = statements.target(c, month, acct['id'], sum(a['channel'] == c['id'] for a in mine) > 1)
        f = present.get(name)
        actual = name
        if f is None and not name.lower().endswith(".csv"):
            # 规范名同名、扩展名 .csv 的文件也归该渠道——演示账单
            # （importers/demo_csv.py）与将来的通用 CSV 映射器共用这条约定
            alt = name.rsplit(".", 1)[0] + ".csv"
            f = present.get(alt)
            if f is not None:
                actual = alt
        if c.get('account_statement') and (not acct or statements.bound.get(actual) != (c['id'], acct['id'])):
            f = None
        if f is None:
            if setup_mod.is_wallet_instance(m) or c.get('account_statement'):
                paths = setup_mod.asset_accounts(m)
                primary = declared.get(paths[0]) if paths else None
                if not declaration_in_month(primary, month):
                    continue
            if (acct is not None and acct["status"] in ("closed", "deleted")
                    and not setup_mod.is_wallet_instance(m)):
                # 停用/删除的账户：没收到的不再进期望清单（也就不会出现在
                # missing 里）。**已经收到的**不走这条分支——事实不隐藏，
                # 见下面 `f` 非空时照常 append。找不到注册表条目（还没生成、
                # 或这个实例还没建过科目）一律当作在用，不主动过滤。
                continue
        else:
            claimed.add(actual)
        rows.append({
            "id": m["channel"], "slot": m.get("slot"),
            "name": acct['name'] if acct else m['name'],
            **channels_mod.bank_identity(m),
            **({'account_id':acct['id']} if acct else {}),
            "kind": "file", "source": m.get("source"), "ext": m["ext"],
            "target": name,
            "uploaded": bool(f),
            **({"file": {"name": actual, **_stat(f)}} if f else {"file": None}),
        })

    binding = n26_binding.get_binding(root)
    if binding and month >= binding["start_month"]:
        account = next((r for r in registered if r["id"] == binding["account_id"]
                        and binding["account"] in r["beancount_accounts"]), None)
        channel = channels_mod.by_id(n26_binding.CHANNEL)
        target = channels_mod.target_name(channel, month)
        file = present.get(target)
        if account and (account["status"] == "active" or file):
            if file:
                claimed.add(target)
            rows.append(dict(id=n26_binding.CHANNEL, slot=None, account_id=account["id"],
                             name=account["name"], kind="file", source=channel["source"],
                             ext=channel["ext"], target=target, uploaded=bool(file),
                             file={"name": target, **_stat(file)} if file else None))

    rows.extend(_community_rows(root, month, present, claimed, statements))
    api_rows = []
    for m in mine:
        if m["kind"] != "api":
            continue
        acct = reg_idx.get(setup_mod.instance_key(m))
        if acct and acct["status"] in ("closed", "deleted"):
            continue
        api_rows.append({"id": m["channel"], "slot": None, "name": acct["name"] if acct else m["name"],
                         **({"account_id": acct["id"]} if acct else {}),
                         "kind": "api", "source": m.get("source"), "ext": [], "target": None,
                         "uploaded": None, "file": None})

    accounts = rows + api_rows
    from core.wallet_funding import links
    saved = links(root)
    enrichment = _enrichment_rows(month, accounts, present, claimed, saved)
    # Resolve presentation only after filtering account instances for this month.
    # The catalogue is cached across workspaces. Never mutate its definitions.
    for row in (*rows, *api_rows, *enrichment):
        selected = saved.get(row["id"])
        targets = accounts if selected is None else [a for a in accounts if any(
            target["account_id"] == a.get("account_id") for target in selected)]
        _upload_display(row, month, targets)

    unknown = []
    for name, f in present.items():
        if name in claimed:
            continue
        owner, _slot = channels_mod.owner_of(name)
        unknown.append({
            "name": name, **_stat(f),
            "owner": owner["id"] if owner else None,
            **({'statement_error': True} if name in statements.errors else {}),
            'reason': statements.errors.get(name) or (
                f'文件名月份与所在目录（{month}）不符' if owner and channels_mod.filename_month(name) != month
                else '未绑定本月账户，请核对来源' if owner else '不属于任何已知渠道，识别时会忽略它'),
        })

    # 辅助单据**不进** missing / complete：它们只补信息，没传不算缺单
    missing = [{"channel": r["id"], "slot": r["slot"], "label": r["name"],
                **({'account_id':r['account_id']} if 'account_id' in r else {})}
               for r in rows if not r["uploaded"]]
    can_check = any((r.get("uploaded") and (channels_mod.by_id(r["id"]) or {}).get("funding_mode"))
                    for r in rows + enrichment)
    return {"month": month, "channels": rows, "api": api_rows, "can_check_funding": can_check,
            "enrichment": enrichment,
            "unknown": unknown, "missing": missing, "skipped": skipped,
            "complete": not missing and not statements.errors}


def _community_rows(root, month, present, claimed, statements):
    providers = {c["id"]: c for c in channels_mod.existing_account_channels() if c.get("community_csv")}
    from core.community_statements import available, bindings, retained_provider

    try:
        selected = bindings(root, month)
    except WalletError as exc:
        raise UploadError(str(exc), exc.field, exc.status, exc.options) from None
    labels = Counter(binding["name"] for binding in selected)
    for binding in selected:
        provider = binding["provider"]
        account_id = binding["account_id"]
        channel = providers.get(provider)
        if not channel and not binding.get('selection_version'):
            continue
        can_upload = bool(channel and available(binding))
        if channel is None:
            channel = retained_provider(binding)
        target = channels_mod.statement_target(channel, month, account_id)
        name = binding["name"]
        if labels[name] > 1:
            name = f"{name}（{account_id}）"
        row = dict(id=provider, community_csv=True, account_id=account_id, slot=None,
                   can_upload=can_upload,
                   product=binding.get('product', 'deposit'), identity_required=binding['identity_digest'] is not None,
                   currency_required=binding.get('currency_source') == 'selected',
                   mapping_revision=binding['mapping_revision'],
                   name=name, source=channel.get("source") or channel["name"], kind="file",
                   format_id=binding["format_id"], currency=binding["currency"],
                   **({"currencies": binding["currencies"]} if binding.get("currencies") else {}),
                   ext=list(channel["ext"]), target=target, uploaded=False, file=None)
        if target in present:
            metadata, digest = file_snapshot(present[target])
            original = {"name": target, **metadata}
            summary = statements.summaries.get(target)
            if (statements.bound.get(target) == (provider, account_id)
                    and summary and summary["file_sha256"] == digest):
                row.update(uploaded=True, file=original, statement_summary=summary)
                claimed.add(target)
            else:
                # Keep the version for an explicit replacement, but never let
                # the source catalogue adopt an unverified original.
                error = statements.errors.setdefault(target, "原件已变化，请刷新并重新核对。")
                row.update(existing_file=original, statement_error=error)
        yield row


def _upload_display(row, month, accounts):
    definition = channels_mod.by_id(row["id"]) or {}
    if definition.get("source_en"):
        row["source_en"] = definition["source_en"]
    if row.get("role") == channels_mod.ROLE_ENRICHMENT and definition.get("name_en"):
        row["name_en"] = definition["name_en"]
    spec = definition.get("upload")
    if not spec:
        return
    display = {key: spec[key] for key in (
        "placement", "icon", "title", "title_en", "button", "button_en",
        "strict_ext", "recovery_action") if key in spec}
    targets = [item["name"] for item in accounts if item["id"] in row.get("enriches", ())]
    for field in ("hint", "hint_en"):
        text = spec.get(field)
        if not text or ("{accounts}" in text and not targets):
            continue
        if "{start}" in text or "{end}" in text:
            from calendar import monthrange
            year, number = map(int, month.split("-"))
            text = text.replace("{start}", month + "-01").replace("{end}", f"{month}-{monthrange(year, number)[1]}")
        display[field] = text.replace("{accounts}", (", " if field == "hint_en" else "、").join(targets))
    row["upload"] = display


def _multi_n(name):
    ""
    m = re.search(r"-([0-9]{1,2})\.[A-Za-z]+$", name)
    return int(m.group(1)) if m else 0


def _enrichment_rows(month, accounts, present, claimed, saved):
    ""




    mine_ids = {row["id"] for row in accounts}
    out = []
    for c in channels_mod.enrichment_channels():
        files = []
        for name, f in present.items():
            owner, _slot = channels_mod.owner_of(name)
            fm = channels_mod.filename_month(name)
            if owner is not None and owner["id"] == c["id"] and fm \
                    and fm == month:
                files.append({"name": name, **_stat(f)})
        if not files and c["id"] in saved and not any(
                a.get("account_id") == target["account_id"] for target in saved[c["id"]] for a in accounts):
            continue
        if not files and not (set(c.get("enriches") or []) & mine_ids):
            continue
        files.sort(key=lambda r: (_multi_n(r["name"]), r["name"]))
        claimed.update(r["name"] for r in files)
        out.append({
            "id": c["id"], "name": c["name"], "role": channels_mod.ROLE_ENRICHMENT,
            "kind": "file", "multi": channels_mod.is_multi(c),
            "source": c.get("source"), "ext": list(c.get("ext") or []),
            "enriches": list(c.get("enriches") or []),
            "uploaded": bool(files), "files": files,
        })
    return out
