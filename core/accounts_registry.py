""























































from pathlib import Path

from core.application import account_booking as booking
from core.application import account_source_selection as setup_mod
from core.adapters.account_deletion_journal import load_journal
from core.application.account_availability import (
    funding_accounts as bookable_accounts, guard_not_last_account, retired_accounts,
)
from core.domain.account_retirement import DeleteError, covered_accounts, journal_view, require_not_deleted
from core.account_identity import (
    RegistryError, registry_path, _clean_source, _clean_row, clean_note, load_doc,
    load, save, _id_num, _watermark, _Minter,
    _type_floor, _type_of, type_of, _refresh_frozen_type, _manual_name,
    _status_of, _sort_key, generate, generate_doc, ensure,
    accounts, visible, index_by_instance, index_by_account, by_id,
    find, live_accounts, anchor, REGISTRY_NAME, ID_PREFIX,
    ID_RE, TYPES, STATUSES, _TYPE_BY_CN_L1, _TYPE_BY_PREFIX,
)














OPS = ("close", "reopen", "rename", "delete", "book")

NAME_MAX = 60


def _refused(guard, *a, **k):
    """守卫过不过：过了 None，没过返回它自己那句话。"""
    try:
        guard(*a, **k)
    except (DeleteError, booking.BookingError, RegistryError) as e:
        return str(e)
    return None


def caps_context(root):
    """判定要用到的两样**全账本**事实，一次读齐。

    逐条重算的话，一个 60 科目的账本每次 `GET /api/booking` 要重读几十遍
    已删除登记、把「数一遍全账本有几个账户」跑几十次。事实本身与是哪一条
    无关，读一次传下去即可——**判定一个字没变**。
    """
    return {"gone": retired_accounts(root),
            "last": _refused(guard_not_last_account, root),
            # can_book 的判据与 /api/entries 的账户守卫同源：
            # entries.live_accounts = 已 open、未停用、未删除、资产/负债类
            "bookable": {a["account"] for a in bookable_accounts(root)}}


def refusal(root, row, op, ctx=None):
    ""










    if op not in OPS:
        raise RegistryError(f"未知的账户动作：{op}", "op")
    ctx = ctx or caps_context(root)


    for acc in row["beancount_accounts"]:
        why = _refused(require_not_deleted, acc, ctx["gone"])
        if why:
            return why
    if row["status"] == "deleted":
        # 名下一个科目都没有的已删除条目（勾选没了、科目也从没建过）：
        # 上面那个循环无从下手，规则却一样
        return (f"账户「{row['name']}」已删除，不能再启用或改动。"
                "删除是不可撤销的——要再用同一家银行/交易所，请新建一个账户。")

    if op == "book":
        # 「记一笔」的资金账户选择器判据（F-07 ①）：与 entries 守卫同一份
        # 事实（ctx["bookable"]），费用/收入/权益/公允调整科目在此为 false
        if any(a in ctx["bookable"] for a in row["beancount_accounts"]):
            return None
        return f"账户「{row['name']}」名下没有可用的现金或信用科目。"

    if op == "rename":


        return None

    if not row["beancount_accounts"]:
        return (f"账户「{row['name']}」名下还没有任何科目"
                "（勾了资产来源但还没按模板建账），没有可停用或可删除的东西。")
    if not live_accounts(root, row, ctx["gone"]):
        return f"账户「{row['name']}」名下的科目都已经删掉了。"

    if op == "close" and row["status"] == "closed":
        return f"账户「{row['name']}」已经停用了。"
    if op == "reopen" and row["status"] != "closed":
        return f"账户「{row['name']}」没有停用，不需要重新启用。"
    if op == "delete" and ctx["last"]:
        return ctx["last"]
    return None


def guard(root, row, op, ctx=None):
    """写端点的守卫：拒了就抛，理由与能力字段那句一模一样。"""
    why = refusal(root, row, op, ctx)
    if why:
        raise RegistryError(why, "account_id")


def capabilities(root, row, ctx=None):
    """这条账户此刻各动作能不能做（契约 §2 的 `capabilities`）。"""
    ctx = ctx or caps_context(root)
    return {f"can_{op}": refusal(root, row, op, ctx) is None for op in OPS}


def capability_reasons(root, row, ctx=None):
    """`capabilities` 里为假的那几项，配一句**灰按钮理由**（契约 §4）。

    **只列 false 项**——`can_close: true` 不需要理由，写一个空字符串上去
    只是多一个前端要小心跳过的键。文本原样取自 `refusal()`（`capabilities()`
    问的是同一个函数、同一句话）：判定与理由天然同源，禁止写第二份文案。
    """
    ctx = ctx or caps_context(root)
    out = {}
    for op in OPS:
        why = refusal(root, row, op, ctx)
        if why:
            out[f"can_{op}"] = why
    return out


def _deleting_now(j, accounts):
    """这批科目里有没有一个正被「上次删到一半」的日志管着（裁定 ⑧）。

    半途失败的账户在 `capabilities` 里一律拒绝（它已经不是个正常账户了），
    但前端光看四个 false 猜不出「这是半路上，不是普通拒绝」——`deleting`
    就是这句区分。日志本身只可能同时管着**一个**账户，这里只问「是不是
    这一个」，不复制 `account_delete` 的日志结构判定。
    """
    return bool(covered_accounts(j).intersection(accounts))


def with_capabilities(root, rows, *, policy_files):
    """给一批条目贴上能力字段（读端点用）。**不落盘**：能力是算出来的
    此刻的事实，存进注册表就会与账本说两套话（status 同一条纪律）。

    同时贴上：
    - `capability_reasons`：false 项的灰按钮理由（契约 §4）；
    - `deleting`：仅当 `config/delete-journal.yaml` 覆盖这个账户时出现
      （值恒为 `true`）；没有未完成日志时**整个字段省略**，不写 `false`
      ——省略本身就是「没有这回事」，不必让每一行都多背一个恒假的键。
    - `measurement`：仅当账户名下**任一**科目落在当月政策
      `fair_value.snapshot` 表里时出现（值恒为 `'snapshot'`）；否则整个
      字段省略，同 `deleting` 那款「省略即无此事」的惯例——不是恒为
      `'plain'` 的第二态。派生与队列页余额行（`core/queue_api`）问的是
      同一个问题，实现同源于 `config.policy.snapshot_accounts`（按请求
      现读政策，坑 47 纪律）。
    """
    ctx = caps_context(root)
    j = load_journal(root)
    snap = policy_files.snapshot_accounts(root)
    out = []
    for r in rows:
        row = {**r, "capabilities": capabilities(root, r, ctx),
              "capability_reasons": capability_reasons(root, r, ctx)}
        if _deleting_now(j, r["beancount_accounts"]):
            row["deleting"] = True
        if snap & set(r["beancount_accounts"]):
            row["measurement"] = "snapshot"
        out.append(row)
    return out


# ── 账户级指令（以实例为单位）──────────────────────────────────
#
# 「账户」是用户认得的那个东西，科目只是账本对它的内部展开——所以按 id
# 发起的停用/启用动的是**名下全部科目**（删除早在切片一就是账户级的）。
# 每一个科目仍旧走 `core/booking.py` 那一份实现：这里只做「一个账户 →
# 一串科目」的展开，不复制任何机械动作。

def _clean_name(name):
    """显示名的校验。**同名不禁止**——显示名允许重复，id 才是主键。"""
    s = str(name or "").strip()
    if not s:
        raise RegistryError("账户名不能为空。", "name")
    if len(s) > NAME_MAX:
        raise RegistryError(f"账户名最多 {NAME_MAX} 个字符（现在 {len(s)} 个）。",
                            "name")
    if any(ch in s for ch in "\r\n\t") or any(ord(ch) < 32 for ch in s):
        raise RegistryError("账户名里不能有换行或控制字符。", "name")
    return s


def rename(root, account_id, name):
    return update_profile(root, account_id, {"name": name})


def update_profile(root, account_id, fields):
    ""










    rows, row = find(root, account_id)
    guard(root, row, "rename")
    changes = {}
    if "name" in fields:
        changes.update(name=_clean_name(fields["name"]), renamed=True)
    if "note" in fields:
        changes["note"] = clean_note(fields["note"])
    if not changes:
        raise RegistryError("请提供要修改的账户资料。", "name")
    nxt = load_doc(root)["next_id"]
    out = [{**r, **changes} if r["id"] == row["id"] else r
           for r in rows]
    try:
        save(root, out, nxt)
    except OSError as e:
        # 改名与懒生成不同：算不出来的东西才允许「写不进去也没关系」，
        # 用户起的名字写不进去就是**没改成**，不许假装成功
        raise RegistryError(f"账户资料写不进注册表文件：{e}", "name" if "name" in changes else "note")
    return {"id": row["id"], "name": row["name"], "renamed": row["renamed"], **changes,
            "previous_name": row["name"]}


def _each_account(root, row, fn, gone=None):
    """名下每个还活着的科目走一遍 `fn`，汇总成一份账户级结果。

    `mode` 取汇总口径：任一科目真写了盘就是 `written`；全都没什么可做
    就是 `unchanged`；有片段要人粘贴就是 `snippet`（写不进手工文件时的
    既有降级，账户级不该把它吞掉）。
    """
    outs = [fn(a) for a in live_accounts(root, row, gone)]
    modes = {o["mode"] for o in outs}
    mode = ("snippet" if "snippet" in modes else
            "written" if "written" in modes else "unchanged")
    return {"account_id": row["id"], "display": row["name"],
            "mode": mode, "count": sum(o["count"] for o in outs),
            "accounts": outs,
            "warnings": sorted({w for o in outs for w in o.get("warnings") or []})}


def close(root, account_id, date=None, *, write_block, is_closed):
    """账户级「暂时停用」：名下**全部**科目各记一条停用日期。

    账户是组，组不用了就是整组不用——只停其中一个科目在产品语言里没有
    对应的意思（注册表的 `status` 也正是这么算的：有一个还在用就还是
    active）。逐科目仍走 `booking.close_account`（幂等、块内合并、写不进
    手工文件就出片段）。
    """
    _, row = find(root, account_id)
    ctx = caps_context(root)
    guard(root, row, "close", ctx)
    return _each_account(root, row,
                         lambda a: booking.close_account(root, a, date, write_block=write_block, is_closed=is_closed),
                         ctx["gone"])


def reopen(root, account_id, *, write_block):
    ""




    _, row = find(root, account_id)
    ctx = caps_context(root)
    guard(root, row, "reopen", ctx)
    return _each_account(root, row,
                         lambda a: booking.reopen_account(root, a, write_block=write_block),
                         ctx["gone"])


# ── 三方对拎体检（只报告，不自动修）────────────────────────────
#
# 挂在 `scripts/audit.py`（校验层，结账时在 bean-check 之前跑）。**永远
# 不失败**：注册表是身份层，不是金额口径——一条对不上的账户身份不该拦住
# 一个月的结账；而金额类校验（负余额）才配拿退出码说话。

_KINDS = {
    "dangling_account": "注册表里的科目在账本里不存在",
    "dangling_instance": "注册表指着一个已经不在资产选择里的实例",
    "missing_instance": "资产选择里的账户还没有注册表条目",
    "missing_account": "已声明的科目没有登记到任何账户名下",
    "unregistered_account": "自动块外的手工科目未登记",
}


def audit(root, rows=None):
    """注册表 ↔ `accounts.bean` ↔ `setup.yaml` 三方对拎。

    返回 `[{kind, detail, id?, account?}]`（升序、可比对）。**只报告**——
    自动修的入口是 `ensure()`，那是读端点的事，不是体检的事：体检要能
    说出「文件被手改坏了」，自动修会把证据一起抹掉。

    注册表**文件还没生成**时返回空：那不是不一致，是还没生成（下一次读
    端点会建出来）。
    """
    root = Path(root)
    stored = load(root) if rows is None else list(rows)
    if rows is None and not registry_path(root).is_file():
        return []

    declared = {r["account"]: r for r in booking.list_accounts(root)}
    gone = retired_accounts(root)
    in_block = booking.block_accounts(root)
    keys = {setup_mod.instance_key(a): a for a in setup_mod.valid_assets(root)}

    out, covered, seen = [], {}, set()
    for r in stored:
        for acc in r["beancount_accounts"]:
            covered.setdefault(acc, r["id"])
            if acc not in declared and acc not in gone:
                out.append({"kind": "dangling_account", "id": r["id"],
                            "account": acc,
                            "detail": f"账户「{r['name']}」名下的 {acc} "
                                      "在 accounts.bean 里没有声明，"
                                      "也不在已删除登记里"})
        src = r["source"]
        if src["kind"] != "channel":
            continue
        key = setup_mod.instance_key(src)
        seen.add(key)
        if key not in keys and r["status"] != "deleted":
            out.append({"kind": "dangling_instance", "id": r["id"],
                        "account": None,
                        "detail": f"账户「{r['name']}」指着资产来源 "
                                  f"{src['channel']}，但 setup.yaml 里已经"
                                  "没有这条勾选（取消勾选、或删除半途失败）"})

    for key, a in keys.items():
        if key in seen:
            continue
        out.append({"kind": "missing_instance", "id": None, "account": None,
                    "detail": f"资产来源实例「{setup_mod.instance_label(a)}」"
                              "（setup.yaml）在注册表里没有条目"})

    for acc in sorted(declared):
        if acc in covered or acc in gone:
            continue
        kind = ("missing_account" if acc in in_block or
                setup_mod.owning_assets(root, acc) else "unregistered_account")
        out.append({"kind": kind, "id": None, "account": acc,
                    "detail": f"{acc} 已在 accounts.bean 声明，"
                              "但不属于注册表里的任何账户"})

    return sorted(out, key=lambda f: (f["kind"], f["account"] or "",
                                      f["detail"]))


def audit_lines(root):
    """体检结果的控制台文案（`scripts/audit.py` 用）。"""



    j = load_journal(root)
    head = [f"! {journal_view(j)['detail']}"] if j else []
    if not registry_path(root).is_file():
        return head + ["· 账户注册表尚未生成（第一次打开账户/建账页时自动建出）"]
    gaps = audit(root)
    if not gaps:
        return head + ["✓ 账户注册表与科目表、资产选择三方一致"]
    lines = head + [f"! 账户注册表与账本对不上（{len(gaps)} 处，只报告不自动修）："]
    for f in gaps:
        lines.append(f"  [{_KINDS[f['kind']]}] {f['detail']}")
    return lines
