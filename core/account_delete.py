""
















































import hashlib
import json
import os
from datetime import date as _date
from decimal import Decimal
from pathlib import Path

import yaml

from config import policy
from core.adapters.root_lock import locked_workspace
from core.composition.booking_files import write_account_block
from core.application.account_retirement_plan import _blocked, _display, _group_notes, _merged_balance, _single_notes
from core.application.channel_catalogue import by_id as channel_by_id
from core.composition import credential_operations
from core.contracts.credential_values import CredentialError
from core.application import account_setup as setup_mod
from core.application import account_source_selection as account_sources
from core.adapters.setup_document import load as read_setup, write as write_setup
from core.application import account_booking as booking
from core.account_declarations import list_accounts

from core.account_state import (
    DELETED_FILE, JOURNAL_FILE, DeleteError, _account_count, _covers,
    clear_journal, deleted_accounts, deleted_path, guard_not_deleted,
    guard_not_last_account, journal_path, journal_view, load_deleted,
    load_journal, resume_target, save_deleted, save_journal,
)

# 有「余额」这回事的两个根：资产、负债。收支类是期间发生额，剪卡前
# 「把余额转走」对它们没有意义。
BALANCE_ROOTS = ("Assets", "Liabilities")




# 「截至永远」：余额闸问的是「这张卡上还剩多少钱」，不是某个月末的数。
# 写死一个远期截止日而不是 today，是为了让未来日期的分录（预记的月末
# 计量、提前入账的下月首日 balance）也算进来——它们同样是这张卡的钱。
_FOREVER = _date(9999, 12, 31)


def _account_txns(entries, account):
    from core.journal.core.data import Transaction
    return [e for e in entries
            if isinstance(e, Transaction)
            and any(p.account == account for p in e.postings)]


def balance_of(root, account, entries=None, *, queries):
    ""








    from core.report_model import account_balances

    if entries is None:
        entries = queries.load(root).entries

    ccys = set(policy.currencies_of(root))
    for e in _account_txns(entries, account):
        for p in e.postings:
            if p.account != account:
                continue
            if p.units is not None and getattr(p.units, "currency", None):
                ccys.add(p.units.currency)
            if p.cost is not None and getattr(p.cost, "currency", None):
                ccys.add(p.cost.currency)
    vals = account_balances(entries, _FOREVER, ccys).get(account, {})
    return {c: Decimal(v) for c, v in vals.items() if Decimal(v) != 0}


def has_balance_gate(account):
    return account.split(":")[0] in BALANCE_ROOTS


# ── 账户（资产来源实例）与它名下的科目 ──────────────────────────
#
# 反查本体在 `core/account_sources.py::owning_assets`——**一份实现**，毁史向导
# （`erase.owning_channels`）与本模块共用。这里只做删除要的那层包装。

def _instance(root, account):
    """这个科目属于哪个账户实例；手工科目返回 None。

    `setup.save()` 按 (渠道, slot, tail) 查重，同一个展开后的科目名不可能
    落到两个实例上；真出现多条（注册表模板漏了区分参数）取第一条，宁可
    删得保守也不要把两个账户搅在一份说明里。
    """
    rows = account_sources.owning_assets(root, account)
    return rows[0] if rows else None


def _credential_plan(root, asset, remaining):
    """删这个账户会连带删掉哪份凭据。不需要凭据的来源返回 None。

    **同渠道还留着别的实例就不删**：凭据是按渠道存一份的（一个 Kraken
    key 喂这个渠道全部实例），跟着其中一个实例删掉，剩下的那些当场瞎。
    """
    c = channel_by_id(asset.get("channel") or "") or {}
    name = c.get("secret_file")
    if c.get("kind") != "api" or not name:
        return None
    if any(a.get("channel") == asset.get("channel") for a in remaining):
        return None
    p = Path(root) / "config" / "secrets" / name
    return {"channel": c.get("id"), "name": c.get("name") or c.get("id"),
            "file": f"config/secrets/{name}", "present": p.is_file()}


def _remaining_assets(root, inst):
    """取消这个账户的勾选之后，`setup.yaml` 里还剩哪些。"""
    key = account_sources.instance_key(inst)
    return [a for a in setup_mod.valid_raw_assets(root, read_setup=read_setup)
            if account_sources.instance_key(a) != key]




# ── 干跑清单 ────────────────────────────────────────────────────

def plan_token(plan):
    """影响说明的指纹。只哈希**会影响后果的那几项**。

    余额进指纹是必须的：用户在确认页上停留期间把钱转走了（或又刷了一笔），
    那就是另一件事了，必须重看一遍再确认。

    组级删除**整份说明进指纹**：实例身份、名下逐科目的选路/笔数/余额、
    要删的那份凭据。用户确认的是「删掉这个账户」这件事的全部后果，其中
    任何一项变了，他看到的那份就不是现在这份。

    账户级的指纹**不含发起的那个科目**：确认的是「删掉这个账户」，从
    支付宝余额还是从余额宝点进来是同一件事，后果一字不差。手工科目没有
    账户可依附，指纹就是科目本身。
    """
    key = {
        "account": plan["account"] if plan["instance"] is None else None,
        "scope": plan["scope"],
        "instance": list(account_sources.instance_key(plan["instance"]))
        if plan["instance"] else None,
        "accounts": [[r["account"], r["mode"], r["references"], r["entries"],
                      r["months"], sorted(r["balance"].items())]
                     for r in plan["accounts"]],
        "credentials": [plan["credentials"]["channel"],
                        plan["credentials"]["present"]]
        if plan["credentials"] else None,
    }
    return hashlib.sha256(json.dumps(key, sort_keys=True, ensure_ascii=False)
                          .encode("utf-8")).hexdigest()


def _account_row(root, acc, declared, entries_all, *, queries):
    ""
    row = declared[acc]
    refs = booking.references(root, acc)
    bal = balance_of(root, acc, entries_all, queries=queries)
    return {
        "account": acc, "cn_l1": row["cn_l1"], "cn_l2": row["cn_l2"],
        "opened": row["date"],
        "closed": row["closed"], "closed_date": row["closed_date"],


        "mode": "drop" if not refs else "forward",
        "drops_declaration": not refs,
        "keeps_history": bool(refs),
        "references": refs,
        "months": booking.account_months(root, acc),
        "entries": len(_account_txns(entries_all, acc)),
        "balance": {c: str(v) for c, v in sorted(bal.items())},
        "balance_gate": has_balance_gate(acc),
    }


def plan(root, account, *, queries):
    """干跑：删除这个账户会发生什么。**不写任何东西。**

    传进来的是一个科目名（专业面的 URL 就是科目名），但算出来的是**整个
    账户**：先反查它属于哪个资产来源实例，再把那个实例名下全部科目一并
    摊开。反查不到实例的手工科目才按单科目算。
    """
    root = Path(root)
    acc = (account or "").strip()
    if not booking.ACCOUNT_RE.fullmatch(acc):
        raise DeleteError(f"科目名不合法：{acc or '（空）'}", "account")





    j = load_journal(root)
    if j is not None and _covers(j, acc):
        return _resume_plan(j)

    declared = {r["account"]: r for r in list_accounts(root)}
    if acc not in declared:
        raise DeleteError(f"科目未登记：{acc}", "account")
    guard_not_deleted(root, acc)
    guard_not_last_account(root)

    entries_all = queries.load(root).entries

    owner = _instance(root, acc)
    if owner is None:
        inst, cred, names = None, None, [acc]
    else:
        inst = setup_mod.instance_view(owner["asset"], root, secret_configured=credential_operations.need_secret_configured)
        if account_sources.is_wallet_instance(owner['asset']):
            inst['instance_version']=2
        cred = _credential_plan(root, owner["asset"],
                                _remaining_assets(root, inst))
        # 名下科目里只算**账本里真登记过**的：模板里有、用户没建的那些
        # 没有任何东西可删；已经删过的（半途失败重来）也不再算一遍
        gone = deleted_accounts(root)
        names = [a for a in owner["accounts"]
                 if a in declared and a not in gone]

    rows = [_account_row(root, a, declared, entries_all, queries=queries)
            for a in sorted(set(names))]
    blocked = _blocked(rows)
    head = declared[acc]
    mode = "forward" if any(r["mode"] == "forward" for r in rows) else "drop"
    months = sorted({m for r in rows for m in r["months"]})
    entries = sum(r["entries"] for r in rows)

    out = {
        "account": acc,
        # account = 账户级（连勾选、凭据、名下全部科目一起删）
        # manual  = 手工科目，不属于任何账户，维持单科目删除
        "scope": "manual" if inst is None else "account",
        "instance": inst,
        "display": inst["label"] if inst else _display(head),
        "accounts": rows,
        "credentials": cred,
        "unchecks_source": inst is not None,
        # 以下是整个账户的汇总，逐科目见 accounts[]
        "cn_l1": head["cn_l1"], "cn_l2": head["cn_l2"],
        "opened": head["date"],
        "closed": head["closed"], "closed_date": head["closed_date"],
        "mode": mode,
        "drops_declaration": mode == "drop",
        "keeps_history": mode == "forward",
        "references": sorted({x for r in rows for x in r["references"]}),
        "months": months,
        "entries": entries,
        "balance": _merged_balance(rows),
        "balance_gate": any(r["balance_gate"] for r in rows),
        "blocked": blocked,
        "can_delete": blocked is None,
        "notes": _single_notes(mode, blocked, months, entries)
        if inst is None else _group_notes(inst, rows, cred, blocked),
    }
    out["token"] = plan_token(out)
    out["journal"] = journal_view(load_journal(root))
    out["resumable"] = False
    return out























def _steps_of(cur):
    """这次删除要做的全部步骤 + 每步的目标状态。**动手之前就要写下来。**

    顺序即执行顺序，与从前那版一字不差（取消勾选排第一，见 `_run` 的
    说明）：勾选 → 凭据 → 名下科目逐个 → 登记。
    """
    steps = []
    if cur["scope"] == "account":
        steps.append({"id": "setup", "state": "pending",
                      "what": f"取消资产来源勾选（{cur['display']}）"})
    if cur["credentials"]:
        steps.append({"id": "credentials", "state": "pending",
                      "channel": cur["credentials"]["channel"],
                      "what": f"删除{cur['credentials']['name']}凭据"})
    for r in cur["accounts"]:
        steps.append({"id": f"account:{r['account']}", "state": "pending",
                      "account": r["account"], "mode": r["mode"],
                      "what": ("摘掉科目声明" if r["mode"] == "drop"
                               else "记一条停用日期（历史原样保留）")
                      + f"：{r['account']}"})
    steps.append({"id": "register", "state": "pending",
                  "what": "记入已删除登记"})
    return steps


def _new_journal(cur, d, stamp):
    from datetime import datetime
    return {"version": 1, "token": cur["token"], "date": d, "stamp": stamp,
            "started_at": datetime.now().replace(microsecond=0).isoformat(),
            "plan": cur, "steps": _steps_of(cur)}


def _resume_plan(j):
    """续删时的「影响说明」＝当初那份，一字不改，令牌也是同一枚。"""
    view = journal_view(j)
    return {**j["plan"], "token": j["token"], "journal": view,
            "resumable": True, "blocked": None, "can_delete": True,
            "notes": [view["detail"]] + list(j["plan"]["notes"])}


# ── 执行 ────────────────────────────────────────────────────────

def _route_one(root, r, d, *, write_block, is_closed):
    ""




    acc = r["account"]
    if r["mode"] == "drop":
        try:
            dropped = booking.drop_account(root, acc, write_block=write_block)
        except booking.BookingError as e:
            dropped = {"mode": "manual", "account": acc, "reason": str(e)}
        if dropped["mode"] in ("written", "absent"):
            return {"account": acc, "mode": "drop", "dropped": dropped,
                    "closed": None, "kept_history": False}
    else:
        dropped = None


    closed = booking.close_account(root, acc, d, write_block=write_block, is_closed=is_closed)
    return {"account": acc, "mode": "forward", "dropped": dropped,
            "closed": closed, "kept_history": True,
            "entries": r["entries"], "months": r["months"]}


def _register(root, done, plan_rows, d, stamp, inst=None):
    """把删掉的科目记进「已删除」登记。

    为什么要一份登记文件、而不是从账本文件派生：**「删除」不是任何文件能
    派生出来的事实**。账本上留下的只有一条 `close`，而 close 同时也是
    「暂时停用」的落点——两者在 beancount 层面长得一模一样。

    账户级删除把名下科目**全部**记进来（含 drop 掉的那些）：登记的是
    「这个账户删过」，而账户是由这几个科目组成的，漏记一个，日后就说不清
    这个账户当初包含什么。单个手工科目走 drop 时不登记——它不属于任何
    账户，声明已经摘干净，没有账户可交代。
    """
    src = {r["account"]: r for r in plan_rows}
    names = {x["account"] for x in done}
    rows = [r for r in load_deleted(root) if r["account"] not in names]
    for x in done:
        r = src[x["account"]]
        row = {"account": x["account"],
               "date": (x["closed"] or {}).get("closed_date") or d,
               "deleted_at": stamp,
               "mode": x["mode"],
               "entries": r["entries"],
               "months": list(r["months"])}
        if inst is not None:
            row["instance"] = {"channel": inst["channel"],
                               "slot": inst["slot"],
                               "label": inst["label"]}
        rows.append(row)
    rows.sort(key=lambda r: r["account"])
    return save_deleted(root, rows)


def execute(root, account, confirm_token, date=None, *, queries, lock=locked_workspace, write_block=write_account_block):
    """按 `plan()` 的说明执行。**token 必须与当前的说明一致。**

    有未完成日志时**续删**：令牌对得上就从没打勾的那步接着走（`plan()`
    此时给的正是当初那份说明与同一枚令牌）；对不上则拒绝——半截活儿没
    收尾之前不许再开一件新的（那会留下两个说不清的半成品）。
    """
    with lock(root):
        return _execute_locked(root, account, confirm_token, date, queries=queries, write_block=write_block)


def _execute_locked(root, account, confirm_token, date, *, queries, write_block):
    root = Path(root)
    j = load_journal(root)
    if j is not None:
        if not confirm_token:
            raise DeleteError(
                "缺少确认令牌：请先查看删除会发生什么，再确认", "token")
        if confirm_token != j["token"]:
            raise DeleteError(journal_view(j)["detail"], "journal")
        return _run(root, j, resumed=True, write_block=write_block, is_closed=queries.month_reads.is_closed,
                    currencies=queries.report_files.policy_files.currencies)

    cur = plan(root, account, queries=queries)
    if not confirm_token:
        raise DeleteError("缺少确认令牌：请先查看删除会发生什么，再确认", "token")
    if confirm_token != cur["token"]:
        raise DeleteError(
            "账本在这期间变过（又记了账、或余额变了），"
            "你看到的那份说明已经不是现在的情况。请重新查看再确认", "token")
    if cur["blocked"]:
        raise DeleteError(cur["blocked"], "balance")

    d = (date or _date.today().isoformat())


    j = save_journal(root, _new_journal(cur, d, _date.today().isoformat()))
    return _run(root, j, resumed=False, write_block=write_block, is_closed=queries.month_reads.is_closed,
                    currencies=queries.report_files.policy_files.currencies)


def _do_step(root, j, s, *, write_block, is_closed, currencies):
    """做一步。**只做，不判断该不该做**（那是 `_run` 与日志的事）。"""
    cur = j["plan"]
    if s["id"] == "setup":
        # ① 取消勾选：「你把这个账户删掉之后，那边的勾选肯定就已经没有了」
        #    （用户原话）。删干净最后一个账户时 setup.yaml 会剩个空清单，
        #    `is_configured` 随之为假——那是「一个账户都没有了」的忠实反映。
        saved = setup_mod.save(root, _remaining_assets(root, cur["instance"]),allow_remove=True,
                               read_setup=read_setup, write_setup=write_setup, currencies=currencies, add_secrets=credential_operations.add_need_secrets)
        return {"removed": True, "remaining": len(saved)}
    if s["id"] == "credentials":
        # ② 凭据：账户没了，它的密钥没有任何用处，留着只是风险
        out = dict(cur["credentials"])
        if out["present"]:
            credential_operations.clear(root, out["channel"])
        out["deleted"] = bool(out["present"])
        return out

    r = next(x for x in cur["accounts"] if x["account"] == s["account"])
    return _route_one(root, r, j["date"], write_block=write_block, is_closed=is_closed)


_STEP_ERRORS = (booking.BookingError, CredentialError, OSError)


def _run(root, j, resumed, *, write_block, is_closed, currencies):
    """按日志走完（或走到走不动为止）。

    **顺序是有讲究的**（没有事务，只能挑一个失败代价最小的次序）：
    取消勾选排第一，因为它是唯一「失败时什么都还没动」的一步，也是唯一
    可以原样再选一次的一步——所以它失败时日志作废、整件事当没发生过。
    它一旦落盘，反查就找不到这个实例了；此后某一步失败**不再是死结**：
    日志还在，带同一枚令牌再确认一次就接着删（这正是写前日志换来的东西，
    从前那版只能让用户把剩下的科目当手工科目逐个收尾）。

    **已打勾的步骤直接跳过**；即便重跑也无副作用：close 已停用返回
    unchanged、drop 已不在返回 absent、登记按科目名覆盖写。
    """
    cur = j["plan"]
    failed = []
    for s in j["steps"]:
        if s["state"] == "done" or s["id"] == "register":
            continue
        try:
            s["result"] = _do_step(root, j, s, write_block=write_block, is_closed=is_closed, currencies=currencies)
        except setup_mod.SetupError as e:
            clear_journal(root)          # 什么都还没动，日志不该留下
            raise DeleteError(
                f"取消这个账户的勾选时失败：{e}。什么都没有删。", "setup")
        except _STEP_ERRORS as e:
            if cur["scope"] == "manual":
                # 手工科目只有这一步：它没成＝什么都没做成，没有「一半」
                # 可续。日志作废，错误照旧抛给调用方（400，而不是一份
                # 「删了但其实没删」的成功响应）
                clear_journal(root)
                raise
            s["state"], s["detail"] = "failed", str(e)
            save_journal(root, j)
            failed.append({"what": "account" if s.get("account") else s["id"],
                           "account": s.get("account"),
                           "channel": s.get("channel"), "detail": str(e)})
            continue
        s["state"] = "done"
        s.pop("detail", None)
        save_journal(root, j)

    # ④ 登记：账本上只留下一条 close，唯有登记分得出「删过」与「停用」。
    #    **逐次都记**（按科目名覆盖写，幂等）：这一步若等到全部科目都成功
    #    才做，中途失败就会留下「科目已停用、却查不出是删过」的半截事实。
    acc_steps = [s for s in j["steps"] if s.get("account")]
    reg_step = next(s for s in j["steps"] if s["id"] == "register")
    done = [s["result"] for s in acc_steps if s["state"] == "done"]
    to_register = (done if cur["scope"] == "account"
                   else [x for x in done if x["mode"] == "forward"])
    if to_register:
        _register(root, to_register, cur["accounts"], j["date"], j["stamp"],
                  cur["instance"])
    if all(s["state"] == "done" for s in acc_steps):
        reg_step["state"] = "done"

    if all(s["state"] == "done" for s in j["steps"]):
        clear_journal(root)
    else:
        save_journal(root, j)

    if cur["scope"] == "manual":
        return _single_out(cur, done, j, resumed)
    return _group_out(cur, done, failed, j, resumed)


def _single_out(cur, done, j, resumed):
    """手工科目：不属于任何账户，只删这一个科目（与账户级同一套选路）。

    这里的「续删」几乎没有用武之地（只有一步：它要么成了要么没成，见
    `_run` 里 manual 那条分支），但日志照写照删——**一份实现**：删除的
    执行路径只许有一条，手工科目不是它的例外分支。
    """
    out = done[0]
    base = {"account": cur["account"], "scope": "manual",
            "dropped": out["dropped"], "notes": cur["notes"],
            "resumed": resumed, "incomplete": False}
    if out["mode"] == "drop":
        return {**base, "mode": "drop", "closed": None, "deleted_at": None,
                "kept_history": False}
    return {**base, "mode": "forward", "closed": out["closed"],
            "deleted_at": j["stamp"], "kept_history": True,
            "entries": cur["entries"], "months": cur["months"]}


def _group_out(cur, done, failed, j, resumed):
    """账户级删除的响应：勾选、凭据、名下全部科目、登记，四件事的落盘结果。"""
    def result_of(sid, default=None):
        s = next((x for x in j["steps"] if x["id"] == sid), None)
        return (s or {}).get("result", default)

    setup_out = result_of("setup")
    cred_out = result_of("credentials")
    if cred_out is None and cur["credentials"]:
        s = next(x for x in j["steps"] if x["id"] == "credentials")
        cred_out = {**cur["credentials"], "deleted": False,
                    "detail": s.get("detail")}
    notes = list(cur["notes"])
    left = [s for s in j["steps"] if s["state"] != "done"]
    if failed or left:
        stuck = [f["account"] for f in failed if f.get("account")]
        notes.append(
            "有几步没做成："
            + "；".join(f"{f.get('account') or f['what']}：{f['detail']}"
                        for f in failed)
            + "。这个账户的勾选与凭据已经删掉了，**没做完的那几步记在"
              f"{JOURNAL_FILE} 里**"
            + (f"（{'、'.join(stuck)}）" if stuck else "")
            + "：带同一枚令牌再确认一次就从那里接着删，已完成的不会重做。")

    return {"account": cur["account"], "scope": "account",
            "instance": cur["instance"], "display": cur["display"],
            "mode": cur["mode"],
            "setup": setup_out, "credentials": cred_out,
            "accounts": done, "failed": failed,
            "deleted_at": j["stamp"],
            "kept_history": any(x["kept_history"] for x in done),
            "entries": cur["entries"], "months": cur["months"],
            "resumed": resumed, "incomplete": bool(left),
            "notes": notes}
