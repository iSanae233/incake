""





































import hashlib
import json
import os
import re
import shutil
from datetime import date as _date
from pathlib import Path

from config import channels as channels_mod
from core import close_archive, uploads
from core.application import account_setup as setup_mod
from core.application import account_booking as booking
from core.composition.booking_files import write_account_block
from core.adapters.issuance_records import is_closed

TRASH = "trash"
ARCHIVE_TRASH = "archives"

TRASH_README = """\
这里是「彻底删除账户」时清出来的结账归档。

程序不会物理删除归档——它们是已经出具过的口径，只是被移出账本目录。
要恢复：把 archives/<月>/<版本>-<序号>/ 搬回账本目录的 archives/<月>/，
        并把目录名末尾的 -<序号> 去掉。
要彻底清空：确认不再需要之后，自行删除本目录下的内容。
"""

# 月账本里的自动并账块。块内是引擎生成的，块外是人手写的——毁史向导
# 只列后者。
_AUTO_IMPORT_RE = re.compile(
    r";; >>> auto-import.*?;; <<< auto-import", re.S)
_AUTO_OPENING_RE = re.compile(
    re.escape(booking.MARK_OPENING_IN.split("（")[0]) + r".*?"
    + re.escape(booking.MARK_OPENING_OUT), re.S)
_DATE_LINE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}\s")


class EraseError(Exception):
    """请求本身不合法，或确认令牌对不上。field 供前端定位控件。"""

    def __init__(self, msg, field=None):
        super().__init__(msg)
        self.field = field


# ── 渠道反查 ────────────────────────────────────────────────────

def owning_channels(root, account):
    ""









    rows = []
    for row in setup_mod.owning_assets(root, account):
        a, accs = row["asset"], row["accounts"]
        c = channels_mod.by_id(a["channel"]) or {}
        rows.append({
            "channel": a["channel"], "slot": a.get("slot"),
            **({'account_id':a['account_id'],'instance_version':2}
               if setup_mod.is_wallet_instance(a) else {}),
            "name": c.get("name") or a["channel"],
            "label": a.get("label") or "",
            "kind": c.get("kind"),
            "shared_accounts": [x for x in accs if x != account],
        })
    return rows


def _variants(name):
    """规范名 + 「同名 .csv」替代格式（与 `uploads.state()` 同一条约定）。"""
    alt = name.rsplit(".", 1)[0] + ".csv"
    return [name] if alt == name else [name, alt]


def channel_files(root, chans):
    """这些渠道在各月留下的原始账单文件。"""
    root = Path(root)
    base = root / "imports"
    out = []
    if not base.is_dir():
        return out
    for mdir in sorted(base.iterdir()):
        if not (mdir.is_dir() and channels_mod.MONTH_RE.fullmatch(mdir.name)):
            continue
        for row in chans:
            c = channels_mod.by_id(row["channel"])
            if c is None or c.get("kind") != "file":
                continue
            try:
                name = (channels_mod.wallet_target(c,mdir.name,row['account_id'])
                        if setup_mod.is_wallet_instance(row)
                        else channels_mod.target_name(c, mdir.name, row.get("slot")))
            except ValueError:
                continue
            variants = _variants(name)
            if c.get("account_statement"):
                from core import account_identity
                owners = account_identity.index_by_instance(account_identity.generate(root))
                owner = owners.get(setup_mod.instance_key(row))
                if owner:
                    variants += _variants(channels_mod.statement_target(c, mdir.name, owner["id"]))
            for cand in variants:
                f = mdir / cand
                if f.is_file():
                    out.append({"month": mdir.name, "name": cand,
                                "channel": row["channel"],
                                "size": f.stat().st_size})
    return out


# ── 归档与块外手工分录 ──────────────────────────────────────────

def _archive_mentions(adir, account):
    inputs = Path(adir) / "inputs"
    if not inputs.is_dir():
        return False
    for f in inputs.rglob("*.bean"):
        try:
            text = f.read_text(encoding="utf-8")
        except OSError:
            continue
        if booking.mentions(text, account):
            return True
    return False


def archives_with(root, account):
    """含该科目的结账归档版本（只读 `close_archive` 的列举与清单）。"""
    root = Path(root)
    out = []
    for a in close_archive.list_archives(root):
        adir = close_archive.archive_dir(root, a["month"], a["archive"])
        if _archive_mentions(adir, account):
            out.append({"month": a["month"], "archive": a["archive"],
                        "created_at": a.get("created_at"),
                        "watermark": a.get("watermark")})
    return out


def _blank_blocks(text, pattern):
    """把自动块整段换成等量空行——**行号必须保持不变**，清单里报的行号
    是用户去文件里找那条分录的唯一坐标，错一行就等于没报。"""
    return pattern.sub(lambda m: "\n" * m.group(0).count("\n"), text)


def _scan_manual(rel, text, pattern, account):
    body = _blank_blocks(text, pattern)
    out, header = [], ""
    for i, line in enumerate(body.splitlines(), start=1):
        if _DATE_LINE_RE.match(line):
            header = line.strip()
        if booking.mentions(line, account):
            out.append({"file": rel, "line": i, "text": line.strip(),
                        "context": header})
    return out


def manual_entries(root, account):
    """自动块**外**提到该科目的行：月账本 + 期初余额文件。

    只列不动。块外的东西是人自己写的会计判断（认定成本建仓、期初应付、
    轧差补平），删原始件重放碰不到它们，也不该由程序替他删。
    """
    root = Path(root)
    out = []
    for month, f in booking.month_files(root):
        out += _scan_manual(f"ledger/{month[:4]}/{month[5:7]}.bean",
                            f.read_text(encoding="utf-8"),
                            _AUTO_IMPORT_RE, account)
    op = root / "opening.bean"
    if op.is_file():
        out += _scan_manual("opening.bean", op.read_text(encoding="utf-8"),
                            _AUTO_OPENING_RE, account)
    return out


# ── 干跑清单 ────────────────────────────────────────────────────

def plan_token(plan):
    ""






    key = {
        "account": plan["account"],
        "files": [[f["month"], f["name"]] for f in plan["files"]],
        "months": [m["month"] for m in plan["months"]],
        "archives": [[a["month"], a["archive"]] for a in plan["archives"]],
        "manual": [[m["file"], m["line"], m["text"]]
                   for m in plan["manual_entries"]],
    }
    return hashlib.sha256(json.dumps(key, sort_keys=True, ensure_ascii=False)
                          .encode("utf-8")).hexdigest()


def plan(root, account):
    """干跑：彻底删除这个科目会动到什么。**不写任何东西。**"""
    root = Path(root)
    acc = (account or "").strip()
    if not booking.ACCOUNT_RE.fullmatch(acc):
        raise EraseError(f"科目名不合法：{acc or '（空）'}", "account")
    row = next((r for r in booking.list_accounts(root)
                if r["account"] == acc), None)
    if row is None:
        raise EraseError(f"科目未登记：{acc}", "account")

    chans = owning_channels(root, acc)
    files = channel_files(root, chans)
    in_ledger = set(booking.account_months(root, acc))
    with_files = {f["month"] for f in files}
    months = [{"month": m, "in_ledger": m in in_ledger,
               "has_files": m in with_files}
              for m in sorted(in_ledger | with_files)]

    out = {
        "account": acc, "cn_l1": row["cn_l1"], "cn_l2": row["cn_l2"],
        "opened": row["date"],
        "closed": row["closed"], "closed_date": row["closed_date"],
        "channels": chans,
        "files": files,
        "months": months,
        "archives": archives_with(root, acc),
        "manual_entries": manual_entries(root, acc),
    }
    out["token"] = plan_token(out)
    return out


# ── 执行 ────────────────────────────────────────────────────────

def _touch(p):
    os.utime(p, None)


def mark_stale(root, months):
    ""

















    root = Path(root)
    out = []
    for m in months:
        d = root / "imports" / m
        left = [f for f in d.iterdir()
                if f.is_file() and f.suffix.lower() != ".yaml"] \
            if d.is_dir() else []
        if left:
            for f in left:
                _touch(f)
            out.append({"month": m, "marked": "imports", "files": len(left)})
            continue
        mf = root / "ledger" / m[:4] / f"{m[5:7]}.bean"
        if mf.is_file():
            _touch(mf)
            out.append({"month": m, "marked": "ledger", "files": 0})
        else:
            out.append({"month": m, "marked": None, "files": 0})
    return out


def archive_trash_root(root):
    return Path(root) / TRASH / ARCHIVE_TRASH


def trash_archives(root, archives):
    """把归档版本整目录搬进 `<root>/trash/archives/<月>/<版本>-<序号>/`。

    **搬不删**：归档是已经出具过的口径，物理删掉就再也证明不了当时说过
    什么。回收站里放 README 写明怎么搬回来、怎么自行清空。
    """
    root = Path(root)
    base = archive_trash_root(root)
    moved = []
    for a in archives:
        src = close_archive.archive_dir(root, a["month"], a["archive"])
        if not src.is_dir():
            continue
        dest_dir = base / a["month"]
        dest_dir.mkdir(parents=True, exist_ok=True)
        readme = base / "README.txt"
        if not readme.exists():
            readme.write_text(TRASH_README, encoding="utf-8", newline="\n")
        n = 1
        while (dest_dir / f"{a['archive']}-{n}").exists():
            n += 1
        dest = dest_dir / f"{a['archive']}-{n}"
        shutil.move(str(src), str(dest))
        moved.append({"month": a["month"], "archive": a["archive"],
                      "trashed": str(dest.relative_to(root)).replace("\\", "/")})
    return moved


def execute(root, account, confirm_token, close_date=None, *, write_block=write_account_block):
    """按 `plan()` 的清单执行。**token 必须与当前清单一致。**"""
    root = Path(root)
    cur = plan(root, account)
    if not confirm_token:
        raise EraseError("缺少确认令牌：请先查看会删掉什么，再确认", "token")
    if confirm_token != cur["token"]:
        raise EraseError(
            "账本在这期间变过（新传了账单、或又结了一次账），"
            "清单已经不是你看到的那份。请重新查看清单再确认", "token")

    acc = cur["account"]
    closed = booking.close_account(
        root, acc, close_date or _date.today().isoformat(), write_block=write_block, is_closed=is_closed)

    removed, failed = [], []
    for f in cur["files"]:
        try:
            uploads.remove(root, f["month"], f["name"])
            removed.append({"month": f["month"], "name": f["name"]})
        except uploads.UploadError as e:
            failed.append({"month": f["month"], "name": f["name"],
                           "detail": str(e)})

    return {
        "account": acc,
        "closed": closed,
        "files": {"removed": removed, "failed": failed},
        "stale": mark_stale(root, [m["month"] for m in cur["months"]]),
        "archives": trash_archives(root, cur["archives"]),
        # 只列不动：块外那些是人自己写的会计判断，删原始件重放碰不到，
        # 也不该由程序替他删
        "manual_entries": cur["manual_entries"],
    }
