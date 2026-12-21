"""Ledger account identities, generated from declarations, instances and removal facts."""
import os
import re
from pathlib import Path

import yaml

from core.application import account_source_selection as setup_mod
from core.account_declarations import list_accounts
from core.adapters.account_deletion_file import deleted_accounts
from core.adapters.account_registry_file import read_registry
from core.contracts.account_record_paths import REGISTRY_NAME, registry_path
from core.domain.account_vocabulary import (
    TYPES, _TYPE_BY_CN_L1, _TYPE_BY_PREFIX, type_floor as _type_floor, type_of,
    type_of as _type_of,
)

ID_PREFIX = "acct-"
ID_RE = re.compile(r"^acct-[0-9]{4,}$")

STATUSES = ("active", "closed", "deleted")


class RegistryError(Exception):
    """注册表本身不合法。field 供前端定位控件（切片二写端点用）。"""

    def __init__(self, msg, field=None):
        super().__init__(msg)
        self.field = field


def clean_note(value):
    if not isinstance(value, str) or (value and not value.isprintable()) or len(value.strip()) > 200:
        raise RegistryError("账户备注须为单行文字，最多 200 个字符。", "note")
    return value.strip()


# ── 文件读写 ────────────────────────────────────────────────────

def _clean_source(raw):
    """`source` 归一：channel 实例键 或 manual。"""
    if not isinstance(raw, dict):
        return {"kind": "manual"}
    if (raw.get("kind") or "") != "channel":
        return {"kind": "manual"}
    return {"kind": "channel",
            **({'account_id':raw['account_id'], 'instance_version':2}
               if setup_mod.is_wallet_instance(raw) else {}),
            **({'funding_account_id':raw.get('funding_account_id'),'funding_sub_account':raw.get('funding_sub_account')}
               if setup_mod.is_wallet_instance(raw) and raw.get('channel')=='alipayhk' else {}),
            "channel": str(raw.get("channel") or "") or None,
            "slot": str(raw.get("slot")) if raw.get("slot") else None,
            "tail": str(raw.get("tail")) if raw.get("tail") else None}


def _clean_row(raw):
    """读进来的一条归一成标准形状；id 不合法一律丢弃（**不当作新账户**）。

    丢弃而不是补铸：一条 id 坏掉的记录说明文件被手改坏了，补铸会给同一个
    账户发第二张身份证，比少一条更难查。生成器随后会按真相源重新补条目。
    """
    if not isinstance(raw, dict):
        return None
    rid = str(raw.get("id") or "")
    if not ID_RE.fullmatch(rid):
        return None
    accs = [str(a) for a in (raw.get("beancount_accounts") or []) if str(a).strip()]
    typ = str(raw.get("type") or "other")
    st = str(raw.get("status") or "active")
    return {
        "id": rid,
        "name": str(raw.get("name") or rid),
        "type": typ if typ in TYPES else "other",
        "currency": str(raw.get("currency") or ""),
        "status": st if st in STATUSES else "active",
        "beancount_accounts": sorted(dict.fromkeys(accs)),
        "source": _clean_source(raw.get("source")),
        # 「这个名字是用户自己起的」——见 `rename()` 与 `generate_doc` 的
        # 说明：一旦为真，懒生成再也不拿 label / cn_l2 覆盖 name
        "renamed": bool(raw.get("renamed")),
        **({"note": raw["note"]} if isinstance(raw.get("note"), str) else {}),
    }


def load_doc(root):
    """读注册表全文 `{"accounts": [...], "next_id": n}`。

    文件缺失/坏 YAML 一律当空——生成器会重建。`next_id` 是**号码水位**，
    见 `_Minter`。
    """
    doc = read_registry(root)
    if doc is None:
        return {"accounts": [], "next_id": 1}
    rows = [r for r in (_clean_row(x) for x in (doc.get("accounts") or [])) if r]
    try:
        nxt = int(doc.get("next_id") or 0)
    except (TypeError, ValueError):
        nxt = 0
    return {"accounts": rows, "next_id": _watermark(rows, nxt)}


def load(root):
    """读注册表条目（列表）。"""
    return load_doc(root)["accounts"]


def save(root, rows, next_id=None):
    """原子落盘（`.part` → `os.replace`，与账本注册表同惯例）。

    空清单删文件：全新账本不该凭空多出一个空文件（`workspaces.scaffold`
    的产物形状是有测试钉的），且「没有账户」与「有个空注册表」是同一件事。
    水位随之归零——一本没有任何账户的账本，也没有发过号。
    """
    p = registry_path(root)
    rows = [r for r in (_clean_row(x) for x in rows) if r]
    if not rows:
        if p.is_file():
            p.unlink()
        return []
    p.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(
        {"version": 1, "next_id": _watermark(rows, next_id or 0),
         "accounts": rows},
        allow_unicode=True, sort_keys=False, width=100)
    tmp = p.with_name(p.name + ".part")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, p)
    return rows


# ── 铸 id ───────────────────────────────────────────────────────

def _id_num(rid):
    return int(rid[len(ID_PREFIX):]) if ID_RE.fullmatch(rid or "") else 0


def _watermark(rows, nxt=0):
    """号码水位：既发出去的最大号 + 1，与文件里记着的那个取大。"""
    return max([nxt] + [_id_num(r["id"]) + 1 for r in rows])


class _Minter:
    ""







    def __init__(self, rows, next_id=0):
        self.taken = {r["id"] for r in rows}
        self.n = _watermark(rows, next_id)

    def mint(self):
        while f"{ID_PREFIX}{self.n:04d}" in self.taken:
            self.n += 1
        rid = f"{ID_PREFIX}{self.n:04d}"
        self.taken.add(rid)
        self.n += 1
        return rid


# ── 类型 / 币种 / 名字的推导 ────────────────────────────────────

def _refresh_frozen_type(row):
    ""








    for acc in row["beancount_accounts"]:
        floor = _type_floor(acc)
        if floor:
            return floor
    return row["type"]


def _manual_name(row):
    """手工科目的显示名：中文二级 > 中文一级 > 科目名（与删除页同口径）。"""
    return row.get("cn_l2") or row.get("cn_l1") or row["account"]


# ── status：与 close / deleted-accounts 登记联动 ────────────────

def _status_of(accounts, declared, gone, source_alive):
    """账户此刻的状态。**算出来的，不是存进来的**（见模块文档串）。

    · `deleted` —— 名下**再无活着的科目**（全部在已删除登记里，或者声明
      本身已经被摘掉），或者一个科目都还没建而勾选也已经不在了。
    · `closed`  —— 名下活着的科目**全部**已停用（账本上有 close）。
      有一个还没停用就还是 active：账户是组，组还在用就是在用。
    · `active`  —— 其余。
    """
    live = [a for a in accounts if a in declared and a not in gone]
    if accounts and not live:
        return "deleted"
    if not accounts:
        return "active" if source_alive else "deleted"
    return "closed" if all(declared[a]["closed"] for a in live) else "active"


# ── 懒生成 ──────────────────────────────────────────────────────

def _sort_key(row):
    """按 id 的数值排——号是按发现顺序铸的，于是排序 ≈ 建账顺序，
    且**不随 setup.yaml 的重排而变**。"""
    return (_id_num(row["id"]), row["id"])


def generate(root, rows=None):
    """从真相源反向生成注册表条目（`generate_doc` 的条目部分）。"""
    return generate_doc(root, rows)["accounts"]


def generate_doc(root, rows=None, *, next_id=0):
    ""




























    root = Path(root)
    if rows is None:
        doc = load_doc(root)
        old, nxt = doc["accounts"], doc["next_id"]
    else:
        old = [r for r in (_clean_row(x) for x in rows) if r]
        nxt = next_id

    declared = {r["account"]: r for r in list_accounts(root)}
    gone = deleted_accounts(root)
    # `setup.yaml` 是用户手改得到的文件：形状不对的条目**跳过**而不是让
    # 整个页面 500（与 `load_deleted` / `load_registry` 同一条容错纪律）
    assets = setup_mod.valid_assets(root)

    minter = _Minter(old, nxt)
    by_key, by_account = {}, {}
    for r in old:
        src = r["source"]
        if src["kind"] == "channel":
            by_key[setup_mod.instance_key(src)] = r
        elif len(r["beancount_accounts"]) == 1:
            by_account[r["beancount_accounts"][0]] = r

    out, covered, seen_keys = [], set(), set()

    # ① 勾选中的实例
    for a in assets:
        key = setup_mod.instance_key(a)
        seen_keys.add(key)
        prev = by_key.get(key)
        if prev:
            rid = prev['id']
        elif setup_mod.is_wallet_instance(a):
            rid = a['account_id']
            if rid in minter.taken:
                raise ValueError('独立钱包账户身份与已有账户冲突')
            minter.taken.add(rid)
            minter.n = max(minter.n, _id_num(rid)+1)
        else:
            rid = minter.mint()
        accs = sorted({x for x in setup_mod.asset_accounts(a) if x in declared})
        covered |= set(accs)
        cn_l1, head, ccy = setup_mod.asset_template(a)
        mine = bool(prev and prev["renamed"])
        out.append({
            "id": rid,
            # 用户在向导里起的名字（`setup.yaml` 的 label）——这一行就是
            # 「向导起名被丢弃」那条差距的兑现处。**改过名的除外**：
            # 见本函数文档串最后一段。
            "name": prev["name"] if mine else setup_mod.instance_label(a),
            "type": _type_of(cn_l1, head),
            "currency": ccy,
            "status": _status_of(accs, declared, gone, True),
            "beancount_accounts": accs,
            "source": {"kind": "channel", "channel": key[0],
                       "slot": a.get('slot') or None, "tail": a.get('tail') or None,
                       **({'account_id':rid, 'instance_version':2}
                          if setup_mod.is_wallet_instance(a) else {}),
                       **({'funding_account_id':a.get('funding_account_id'),'funding_sub_account':a.get('funding_sub_account')}
                          if setup_mod.is_wallet_instance(a) and a['channel']=='alipayhk' else {})},
            "renamed": mine,
            **({"note": prev["note"]} if prev and "note" in prev else {}),
        })

    # ② 勾选已不在的旧条目：冻结保留，只重算 status
    for r in old:
        src = r["source"]
        if src["kind"] != "channel":
            continue
        key = setup_mod.instance_key(src)
        if key in seen_keys:
            continue
        covered |= set(r["beancount_accounts"])
        out.append({**r, "type": _refresh_frozen_type(r),
                    "status": _status_of(r["beancount_accounts"],
                                         declared, gone, False)})

    # ③ 手工科目：一个科目一个账户
    for acc in sorted(declared):
        if acc in covered:
            continue
        prev = by_account.get(acc)
        rid = prev["id"] if prev else minter.mint()
        row = declared[acc]
        mine = bool(prev and prev["renamed"])
        out.append({
            "id": rid,
            "name": prev["name"] if mine else _manual_name(row),
            "type": _type_of(row["cn_l1"], acc),
            "currency": (row["currencies"] or [""])[0],
            "status": _status_of([acc], declared, gone, True),
            "beancount_accounts": [acc],
            "source": {"kind": "manual"},
            "renamed": mine,
            **({"note": prev["note"]} if prev and "note" in prev else {}),
        })


    known = {r["id"] for r in out}
    for r in old:
        if r["source"]["kind"] == "channel" or r["id"] in known:
            continue
        if set(r["beancount_accounts"]) & covered:
            continue
        out.append({**r, "type": _refresh_frozen_type(r),
                    "status": _status_of(r["beancount_accounts"],
                                         declared, gone, False)})

    out.sort(key=_sort_key)
    return {"accounts": out, "next_id": _watermark(out, minter.n)}


def ensure(root, write=True, *, initial_notes=None):
    """生成（必要时落盘）并返回全部条目。**读端点的入口。**

    只在内容真的变了才写盘：读端点每次请求都会调它，无谓重写会让
    `config/` 的 mtime 不停跳（月度状态机的 stale 判定看的就是 mtime）。
    写不进去（只读介质、演示站沙箱）**不算错**——身份是算得出来的，
    落盘只是省一次计算，所以吞掉 OSError 照常返回。
    """
    doc = generate_doc(root)
    if initial_notes:
        for row in doc["accounts"]:
            if "note" in row:
                continue
            source = row["source"]
            key = (setup_mod.instance_key(source) if source["kind"] == "channel"
                   else next(iter(row["beancount_accounts"]), None))
            if key in initial_notes:
                row["note"] = initial_notes[key]
    if write and doc != load_doc(root):
        try:
            save(root, doc["accounts"], doc["next_id"])
        except OSError:
            if initial_notes:
                raise
    return doc["accounts"]


def accounts(root):
    """全部账户条目（含已删除的，按 id 升序）。"""
    return ensure(root)


def visible(rows):
    """给前端的清单：**已删除的整条不在里面**。

    与 `GET /api/booking` 的 accounts 同一条纪律（删除的语义是「从列表里
    永远消失」，不是打个标记让前端自己过滤）。已删除账户的名字仍可经
    `index_by_account()` 反查——备查清单要显示名字，不必因此把它放回列表。
    """
    return [r for r in rows if r["status"] != "deleted"]


def index_by_instance(rows):
    """`{(渠道, slot, 卡号后四位): 条目}`——与 `setup.instance_key()` 同键，
    供 `GET /api/setup` 给每条勾选贴上它的账户身份。"""
    return {setup_mod.instance_key(r['source']): r
            for r in rows if r["source"]["kind"] == "channel"}


def index_by_account(rows):
    """`{科目名: 条目}`。一个科目只属于一个账户（`setup.save` 按实例键
    查重，展开后的科目名不会落到两个实例上）；万一真撞上，先到先得，
    与 `account_delete._instance` 的「宁可保守」同款。"""
    idx = {}
    for r in rows:
        for a in r["beancount_accounts"]:
            idx.setdefault(a, r)
    return idx


# ── 按 id 反查（切片二：写端点的主键）──────────────────────────

def by_id(rows, account_id):
    ""
    rid = str(account_id or "").strip()
    return next((r for r in rows if r["id"] == rid), None)


def find(root, account_id):
    """按 id 取账户（返回 `(全部条目, 这一条)`）。**含已删除的。**

    已删除的也找得到，是为了让拒绝的话说得准：「这个账户已删除，删除不可
    撤销」比「查无此账户」有用得多——后者会让用户以为是自己点错了。真正
    的拒绝在 `guard()` 里，本函数只负责认人。
    """
    rows = ensure(root)
    row = by_id(rows, account_id)
    if row is None:
        raise RegistryError(
            f"没有这个账户：{account_id or '（空）'}。"
            "账户 id 形如 acct-0001，可在账户清单里拿到。", "account_id")
    return rows, row


def live_accounts(root, row, gone=None):
    """这个账户名下**还活着**的科目（已删除登记里的不算）。"""
    gone = deleted_accounts(root) if gone is None else gone
    return [a for a in row["beancount_accounts"] if a not in gone]


def anchor(root, row, gone=None):
    """账户级操作落到哪个科目名上。

    删除/毁史那几套既有实现的入口都是**科目名**（专业面 URL 的形状），
    而账户级删除的说明与令牌都不含「你是从哪个科目点进来的」（见
    `account_delete.plan_token`）——所以取名下还活着的第一个即可，从哪个
    科目进来结果一字不差。**不复制一份账户级逻辑**，这是切片二的红线。
    """
    live = live_accounts(root, row, gone)
    if not live:
        raise RegistryError(
            f"账户「{row['name']}」名下没有还在用的科目，没有可操作的对象。",
            "account_id")
    return live[0]
