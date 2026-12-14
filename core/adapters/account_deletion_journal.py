"""Saved retirement progress with independent read and formal write operations."""
import os
from pathlib import Path

import yaml


JOURNAL_FILE = "delete-journal.yaml"


def journal_path(root):
    return Path(root) / "config" / JOURNAL_FILE


def load_journal(root):
    """未完成的删除日志；没有、坏了、或形状不对一律当**没有**。

    当「没有」而不是报错：日志的作用是让半截活儿能接着干，它自己坏掉不该
    把这个账本的删除功能整个锁死（用户还有正常的 plan/delete 两段式可走）。
    """
    p = journal_path(root)
    if not p.is_file():
        return None
    try:
        doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(doc, dict) or not isinstance(doc.get("plan"), dict):
        return None
    if not isinstance(doc.get("steps"), list) or not doc["steps"]:
        return None
    if not doc.get("token"):
        return None
    return doc


def save_journal(root, j):
    """原子落盘（`.part` → `os.replace`）。

    原子是必须的：这份文件正是用来对付「写到一半断了」的，它自己被写到
    一半就什么都不剩了。
    """
    p = journal_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(j, allow_unicode=True, sort_keys=False, width=100)
    tmp = p.with_name(p.name + ".part")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, p)
    return j


def clear_journal(root):
    """全部步骤打完勾——日志功成身退。**留着才是说谎**（会被读成「还没删完」）。"""
    p = journal_path(root)
    if p.is_file():
        p.unlink()
    return None
