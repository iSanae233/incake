""



































import os
import shutil
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import yaml

from core.contracts.errors import WorkspaceError
from core.domain.workspace_names import ID_RE, MAIN_ID, NAME_MAX, RESERVED_IDS, clean_name as _clean_name, mint_id as _mint_id

CODE_ROOT = Path(__file__).resolve().parents[1]

DATA_HOME_ENV = "LEDGER_DATA_HOME"
REGISTRY_NAME = "registry.yaml"
LEDGERS_DIR = "ledgers"
TRASH_DIR = "trash"



TRASH_README = """\
这里是被删除的账本目录。

程序不会物理删除任何账本——「删除账本」只是把目录整个搬进这里，
并从账本清单里摘掉登记。

要恢复：把 <账本 id>-<序号>/ 整个目录搬回 ledgers/<账本 id>/，
        然后在程序里重新建一次同名账本前先确认 id 没被占用。
要彻底清空：确认不再需要之后，自行删除本目录下的内容。
"""


def _write_trash_readme(base):
    """回收站目录一建出来就带说明书——恢复与清空的办法要写在用户找得到
    的地方，而不是只写在代码注释里。"""
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    p = base / "README.txt"
    if not p.exists():
        p.write_text(TRASH_README, encoding="utf-8", newline="\n")
    return base










POLICY_TEMPLATE = CODE_ROOT / "config" / "policy-template.yaml"
_NO_POLICY_SOURCE = object()


def default_policy_template(home=None):
    ""
    return POLICY_TEMPLATE


# ── 数据主目录与注册表读写 ──────────────────────────────────────

def data_home():
    """用户数据主目录。`LEDGER_DATA_HOME` 覆盖；缺省按平台惯例。

    测试一律经环境变量指向 tmp_path——`tests/conftest.py` 有一条全局
    autouse 夹具把它钉在临时目录上，任何测试都碰不到真机的注册表。
    """
    env = (os.environ.get(DATA_HOME_ENV) or "").strip()
    if env:
        return Path(env)
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")
        return Path(base) / "ledger"
    return Path.home() / ".local" / "share" / "ledger"


def _home(home=None):
    return Path(home) if home is not None else data_home()


def registry_path(home=None):
    """注册表文件路径（`<data_home>/registry.yaml`）。"""
    return _home(home) / REGISTRY_NAME


def empty_registry():
    return {"version": 1, "main": None, "ledgers": []}


def load_registry(home=None):
    """读注册表。**不存在、空文件、坏 YAML 一律回落成空注册表**——
    注册表坏掉时正确的行为是「当作没有注册表」（= 主账本仍是仓库根），
    而不是让整个应用起不来。"""
    p = registry_path(home)
    if not p.exists():
        return empty_registry()
    try:
        doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    except (yaml.YAMLError, OSError):
        return empty_registry()
    # 判空不写 `or {}`：空清单会被吞成空字典（坑 39 的同族陷阱）
    if not isinstance(doc, dict):
        return empty_registry()
    out = empty_registry()
    out["version"] = doc.get("version") or 1
    m = doc.get("main")
    out["main"] = str(m) if m else None
    for row in (doc.get("ledgers") or []):
        if not isinstance(row, dict):
            continue
        lid, root = str(row.get("id") or ""), str(row.get("root") or "")
        if not ID_RE.fullmatch(lid) or not root:
            continue
        out["ledgers"].append({
            "id": lid,
            "name": str(row.get("name") or lid),
            "root": root,
            "created": str(row.get("created") or ""),
        })
    return out


@contextmanager
def registry_lock(home=None):
    from core.adapters.root_lock import locked_workspace
    directory=_home(home);directory.mkdir(parents=True,exist_ok=True)
    with locked_workspace(directory):yield


def save_registry(doc, home=None):
    """Replace the registry under the same lock as ledger lifecycle commands."""
    home_dir = _home(home)
    with registry_lock(home_dir):
        return _write_registry(doc, home_dir)


def _write_registry(doc, home_dir):
    p = home_dir / REGISTRY_NAME
    text = yaml.safe_dump(doc, allow_unicode=True, sort_keys=False, width=100)
    tmp = p.with_name(p.name + ".part")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, p)
    return p


# ── 查询 ────────────────────────────────────────────────────────

def ledgers(home=None):
    return list(load_registry(home).get("ledgers") or [])


def get(lid, home=None):
    """按 id 取一条登记。id 形状非法一律 None（**不查表**——非法输入不该
    有机会碰到任何路径拼接）。"""
    if not lid or not ID_RE.fullmatch(str(lid)):
        return None
    return _registered_row(lid, ledgers(home))


def _registered_row(lid, rows):
    return next((row for row in rows if row["id"] == lid), None)


def main_root(default, home=None):
    """主账本数据根。

    **兼容是硬规则**：注册表不存在、`main` 为空、或 `main` 指向一条不存在
    的登记 → 返回 `default`（产品里 = 仓库根，与迁移之前逐字节同行为）。
    登记存在时按登记走，**不校验目录是否还在**：主账本被搬走/盘没挂上时，
    静默退回仓库根会拿旧数据装成主账本——那正是本系统最怕的
    「看起来对、其实在说谎」。
    """
    return _registered_main(load_registry(home), Path(default))


def _registered_main(doc, default):
    mid = doc.get("main")
    if not mid:
        return Path(default)
    row = _registered_row(mid, doc["ledgers"])
    if row is None:
        return Path(default)
    return Path(row["root"])


def resolve(wid, default=None, home=None):
    """工作区 id → 数据根。认识的返回 Path，不认识的返回 None。

    `main` 走 `main_root(default)`；其余按注册表；`demo` 不在这里解析
    （它是会话态，由 api_ops 按 sid 决定）。
    """
    wid = str(wid or "")
    if wid == MAIN_ID:
        return main_root(default, home) if default is not None else None
    if wid == "demo":
        return None
    row = get(wid, home)
    return Path(row["root"]) if row else None


def exists(root):
    """这个根像不像一个能打开的账本（有 main.bean）。"""
    return (Path(root) / "main.bean").exists()


# ── 建账本 ──────────────────────────────────────────────────────

_PORTABLE_ENUMS = (
    "fixed_assets.treatment", "fixed_assets.method", "fixed_assets.start",
    "fixed_assets.rounding", "fair_value.cost_method", "crypto.measurement",
)


def _policy_source_root(row):
    if row is None or row["id"] == "demo":
        return None
    try:
        root = Path(row["root"]).resolve()
        path = root / "config" / "policy.yaml"
        # The generated demo's onboarding marker travels with its root, even if
        # someone registers that directory under another name.
        if ((root / "main.bean").is_file()
                and path.resolve().is_relative_to(root) and path.is_file()
                and os.access(path, os.R_OK)
                and not (root / "config" / "onboarding.yaml").is_file()):
            return root
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def policy_source_available(row):
    """Cheap eligibility check for the ledger list; do not read policy contents."""
    return _policy_source_root(row) is not None


def _read_selected_policy(lid, registry):
    from core.adapters.policy_documents import read_optional_policy

    field = "policy_source_id"
    if not isinstance(lid, str) or not ID_RE.fullmatch(lid):
        raise WorkspaceError("请选择已登记的账本或使用产品默认。", field)
    root = _policy_source_root(_registered_row(lid, registry["ledgers"]))
    if root is None:
        raise WorkspaceError("所选账本的政策不可用，请重新选择。", field)
    try:
        source = read_optional_policy(root)
    except (OSError, ValueError, yaml.YAMLError):
        source = None
    if not isinstance(source, dict):
        raise WorkspaceError("无法读取所选账本的政策，请重新选择。", field)
    return source


def _apply_portable_policy(target, source):
    from core.domain import policy_catalog, policy_rules
    from core.domain.accounting_policy import set_dotted, setting

    for key in _PORTABLE_ENUMS:
        value = setting(source, key)
        if isinstance(value, str) and value in policy_rules.IMPLEMENTED[key]:
            set_dotted(target, key, value)

    for key in ("fixed_assets.life_months", "fixed_assets.residual_rate"):
        value = checked = setting(source, key)
        # The policy file's depreciation engine also accepts integer text.
        if key == "fixed_assets.life_months" and isinstance(value, str):
            checked = int(value) if len(value) <= 4 and value.isascii() and value.isdecimal() else None
        if not policy_catalog.key_blocking(key, checked, pol=target, closed=False, apply="prospective"):
            set_dotted(target, key, value)

    # Only explicitly denominated thresholds are portable. Keep defaults for
    # unsupported, invalid or omitted amounts (in particular the required CNY).
    thresholds = setting(source, "fixed_assets.capitalize_min")
    if isinstance(thresholds, dict):
        target["fixed_assets"]["capitalize_min"].update({
            currency: thresholds[currency] for currency in target["currencies"]
            if currency in thresholds and policy_catalog.valid_threshold_amount(thresholds[currency])
        })


MAIN_BEAN = '''\
option "title" "{title}"
option "operating_currency" "CNY"
option "operating_currency" "HKD"

include "accounts.bean"
include "opening.bean"
include "prices.bean"
'''

PRICES_STUB = "; 行情与汇率（scripts/fetch_prices.py 取价写入）\n"


def scaffold_beans(root, title):
    """写四个 bean 文件的空壳：main.bean 骨架 + accounts/opening 空自动块 +
    prices 桩。

    **唯一实现**：账本脚手架与 dist 出包
    脚手架（`scripts/export_hf_space.py`）共用这一份——坑 40 踩过的雷是
    两处各写一遍，`export_hf_space.py` 那份忘了同步成空自动块，新会话
    一进演示站建账页就降级成「请自己粘贴片段」。写两遍必分叉，所以
    改成写一遍、两处调用。

    accounts.bean / opening.bean 预写**空的自动块**而不是一行注释：
    `booking.can_write()` 认的是「不存在 / 空 / 已有标记块」，写一句
    注释就把文件判成「手工维护」，建账页当场退化成「请自己粘贴片段」——
    一个刚建出来的空工作区没有任何理由走那条降级路径。
    """
    root = Path(root)
    (root / "main.bean").write_text(MAIN_BEAN.format(title=title),
                                    encoding="utf-8", newline="\n")
    from core.contracts import booking_markers as booking
    for header, mark_in, mark_out, fn in (
            ("; 科目表（cn_l1 / cn_l2 = 中文一级/二级科目）",
             booking.MARK_ACCOUNTS_IN, booking.MARK_ACCOUNTS_OUT, "accounts.bean"),
            ("; 期初余额（pad + balance 机械部分由建账页生成）",
             booking.MARK_OPENING_IN, booking.MARK_OPENING_OUT, "opening.bean")):
        (root / fn).write_text(f"{header}\n\n{mark_in}\n\n{mark_out}\n",
                               encoding="utf-8", newline="\n")
    (root / "prices.bean").write_text(PRICES_STUB, encoding="utf-8", newline="\n")


def scaffold(root, name="新账本", policy_template=None, *, seed_rules=True):
    """在 `root` 生成一套空工作区：加载零报错、月度状态机能派生。

    形状与 `scripts/export_hf_space.py` 的空主工作区、`core/demo.py` 的
    演示工作区同构：`scaffold_beans()`（main.bean 骨架 + 三个 bean 桩）+
    policy 模板 + **独立的默认规则集，写 `rules:` 映射形**（坑 39：`[]` 是完整的
    flow 文档，审核队列的文本追加会当场 ParserError；台账走读-改-写，
    `[]` 无妨）。
    """
    src = Path(policy_template) if policy_template else default_policy_template()
    return _scaffold(root, name, yaml.safe_load(src.read_text(encoding="utf-8")), seed_rules=seed_rules)


def _scaffold(root, name, pol, *, seed_rules=True):
    root = Path(root)
    (root / "config").mkdir(parents=True, exist_ok=True)
    for rel in ("imports", "ledger"):
        (root / rel).mkdir(parents=True, exist_ok=True)

    scaffold_beans(root, f"incake · {name}")

    # 公允价值段清空：新账本还没有持仓对象。
    if isinstance(pol.get("fair_value"), dict):
        pol["fair_value"]["unit_cost"] = {}
        pol["fair_value"]["snapshot"] = {}
    (root / "config" / "policy.yaml").write_text(
        yaml.safe_dump(pol, allow_unicode=True, sort_keys=False, width=100),
        encoding="utf-8", newline="\n")

    # Staging and recovery preserve the owner's file, including deliberate deletions.
    from textwrap import indent
    from core.domain.merchant_rules import starter_rules
    rule_file = root / "config/rules.yaml"
    if not rule_file.exists():
        body = indent(yaml.safe_dump(starter_rules(), allow_unicode=True, sort_keys=False), "  ") if seed_rules else ""
        rule_file.write_text("rules:\n" + body, encoding="utf-8", newline="\n")
    (root / "config" / "durables.yaml").write_text(
        "# 耐用品台账（结账登记与台账页读写）\n[]\n",
        encoding="utf-8", newline="\n")
    from core.adapters.accounting_engine_state import install
    install(root)
    return root


def create_ledger(name, home=None, policy_template=None, *, policy_source_id=_NO_POLICY_SOURCE):
    """建一个新账本：脚手架 + 登记，返回登记行。

    `policy_template` 是内部调用方可信模板；普通创建使用产品默认，
    `policy_source_id` 只允许从显式选择的登记账本带入可移植的设置。

    目录固定为 `<data_home>/ledgers/<id>/`——**路径由 id 派生，不接受
    调用方给路径**（坑 29 的纪律推到账本这一层）。
    """
    home_dir = _home(home)
    with registry_lock(home_dir):
        name = _clean_name(name)
        doc = load_registry(home_dir)
        source = None
        if policy_source_id is not _NO_POLICY_SOURCE:
            if policy_template:
                raise WorkspaceError("不能同时指定政策来源和模板。", "policy_source_id")
            source = _read_selected_policy(policy_source_id, doc)
        lid = _mint_id(name, doc["ledgers"])
        root = home_dir / LEDGERS_DIR / lid
        if root.exists() and any(root.iterdir()):
            raise WorkspaceError(f"目录已存在且非空：{root}", "name")

        template = Path(policy_template) if policy_template else POLICY_TEMPLATE
        pol = yaml.safe_load(template.read_text(encoding="utf-8"))
        if source is not None:
            _apply_portable_policy(pol, source)
        _scaffold(root, name, pol)

        row = {"id": lid, "name": name, "root": str(root),
               "created": date.today().isoformat()}
        doc["ledgers"].append(row)
        _write_registry(doc, home_dir)
        return row


# ── 改名与删除（账本生命周期）────────────────────────────────────

def rename(lid, name, home=None):
    ""





    home_dir = _home(home)
    with registry_lock(home_dir):
        lid = str(lid or "")
        if not ID_RE.fullmatch(lid):
            raise WorkspaceError(f"账本编号非法：{lid or '（空）'}", "id")
        name = _clean_name(name)
        doc = load_registry(home_dir)
        row = next((r for r in doc["ledgers"] if r["id"] == lid), None)
        if row is None:
            raise WorkspaceError(f"没有这个账本：{lid}", "id")
        row["name"] = name
        _write_registry(doc, home_dir)
        return dict(row)


def trash_root(home=None):
    return _home(home) / TRASH_DIR


def _next_trash_path(home_dir, lid):
    """`<data_home>/trash/<id>-<序号>/`，序号从 1 起找第一个空位。

    带序号是因为同一个 id 可以被删第二次（删掉、重建同名、再删）——
    直接用 id 当目录名，第二次会把第一次的备份覆盖掉。
    """
    base = Path(home_dir) / TRASH_DIR
    n = 1
    while (base / f"{lid}-{n}").exists():
        n += 1
    return base / f"{lid}-{n}"


def unregister(lid, delete_dir=False, home=None):
    ""












    home_dir = _home(home)
    with registry_lock(home_dir):
        lid = str(lid or "")
        if not ID_RE.fullmatch(lid):
            raise WorkspaceError(f"账本编号非法：{lid or '（空）'}", "id")
        if lid in RESERVED_IDS:
            raise WorkspaceError("主账本与演示账本不能删除", "id")
        doc = load_registry(home_dir)
        row = next((r for r in doc["ledgers"] if r["id"] == lid), None)
        if row is None:
            raise WorkspaceError(f"没有这个账本：{lid}", "id")
        if doc.get("main") == lid:
            raise WorkspaceError("这是主账本，不能删除", "id")

        trashed = None
        if delete_dir:
            src = Path(row["root"])
            if src.exists():
                dest = _next_trash_path(home_dir, lid)
                _write_trash_readme(dest.parent)
                shutil.move(str(src), str(dest))
                trashed = str(dest)

        doc["ledgers"] = [r for r in doc["ledgers"] if r["id"] != lid]
        _write_registry(doc, home_dir)
        return {"id": lid, "name": row["name"], "root": row["root"],
                "trashed": trashed, "deleted_dir": bool(trashed)}


def register_main(root, home=None, name="主账本"):
    """把一个**已经存在**的数据根登记为主账本（`scripts/migrate_data.py`
    迁移完调用）。id 用保留字 `main`：它就是「主账本」这个位置本身，
    与工作区白名单里的 `main` 天然同义，切换语义零分叉。
    """
    home_dir = _home(home)
    with registry_lock(home_dir):
        root = Path(root)
        doc = load_registry(home_dir)
        row = {"id": MAIN_ID, "name": name, "root": str(root),
               "created": date.today().isoformat()}
        rest = [r for r in doc["ledgers"] if r["id"] != MAIN_ID]
        doc["ledgers"] = [row] + rest
        doc["main"] = MAIN_ID
        _write_registry(doc, home_dir)
        return row
