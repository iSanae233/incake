"""Logical names and relative locations of issued archive records."""
import json
from pathlib import Path
import re


ARCHIVES = "archives"
MANIFEST = "manifest.yaml"
STATEMENTS = "outputs/statements.json"
_NAME_RE = re.compile(r"^v([0-9]+)$")


class ArchiveError(RuntimeError):
    """归档写入/读取失败。结账**不吞**它——口径存档是结账承诺的一部分。"""


def is_archive_name(name):
    """归档版本名是否合法（v1、v2…）。路由拿它挡住路径穿越。"""
    return bool(_NAME_RE.fullmatch(str(name or "")))


def archives_root(root):
    return Path(root) / ARCHIVES


def month_root(root, month):
    return archives_root(root) / month


def archive_dir(root, month, name):
    if not is_archive_name(name):
        raise ArchiveError(f"归档版本号应形如 v1，收到 {name!r}")
    return month_root(root, month) / name


def inputs_root(root, month, name):
    ""




    return archive_dir(root, month, name) / "inputs"


def statement_bytes(payload):
    """Stable issued statement bytes for publication and verified replay."""
    return (json.dumps(payload,ensure_ascii=False,indent=2)+"\n").encode("utf-8")


def comparison_path(root, month, archive):
    return Path(root) / "archive_context" / month / archive / "comparison.json"
