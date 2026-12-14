"""Workspace names and identifiers derived from an explicit registry snapshot."""
import re
import unicodedata

from core.contracts.errors import WorkspaceError

ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
RESERVED_IDS = {"main", "demo"}
MAIN_ID = "main"                  # 迁移脚本给主账本用的 id（保留字，用户铸不出）

NAME_MAX = 40


def _slug(name):
    """名字 → id 候选。中文等非 ASCII 名字没有可读的音译，直接退回
    `ledger`，由调用方补序号——id 是机器主键，可读性靠 name 那一列。"""
    norm = unicodedata.normalize("NFKD", name)
    ascii_only = "".join(c for c in norm if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", "-", ascii_only.lower()).strip("-")
    s = re.sub(r"-{2,}", "-", s)[:32].strip("-")
    # 「家庭2」这种只剩一个数字的残渣不配当 id——退回 ledger + 序号，
    # 可读性本来就该由 name 那一列负责
    if len(s) < 2 or not re.search(r"[a-z]", s):
        return ""
    if not ID_RE.fullmatch(s) or s in RESERVED_IDS:
        return ""
    return s


def mint_id(name, rows):
    taken = {r["id"] for r in rows} | RESERVED_IDS
    base = _slug(name) or "ledger"
    if base not in taken:
        return base
    for n in range(2, 1000):
        cand = f"{base[:28]}-{n}"
        if cand not in taken:
            return cand
    raise WorkspaceError("账本太多了，起不出新的 id", "name")


def clean_name(name):
    name = str(name or "").strip()
    if not name:
        raise WorkspaceError("账本要有名字", "name")
    if len(name) > NAME_MAX:
        raise WorkspaceError(f"账本名最长 {NAME_MAX} 个字", "name")
    # 名字会进 main.bean 的 option "title"，引号与控制字符会毁掉整份账本
    if '"' in name or any(ord(c) < 32 for c in name):
        raise WorkspaceError("账本名不能包含引号或换行", "name")
    return name
