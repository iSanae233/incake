"""Location and request-scoped reading of the per-month review document."""
import hashlib
import os

import yaml


from core.contracts.operation_paths import queue_path


def load_queue(root, month):
    """读队列；不存在返回 {}。"""
    from core import read_context

    p = queue_path(root, month)
    if read_context.path_kind(p) == "missing":
        return {}
    return read_context.yaml_document(p) or {}


def rev_of(path):
    from core import read_context

    if read_context.path_kind(path) == "missing":
        return ""
    return hashlib.sha256(read_context.file_bytes(path)).hexdigest()[:16]


def queue_revision(root, month):
    """The content revision of the selected month's saved review document."""
    return rev_of(queue_path(root, month))


def write_queue(path, doc, *, writer=None):
    """原子落盘，且与 generate_queue 的写法逐字节同构。"""
    text = yaml.safe_dump(doc, allow_unicode=True, sort_keys=False, width=100)
    if writer is None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        # 注意：不传 newline —— 与 close_month.generate_queue 一致
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    else:
        writer.replace(path, text.replace("\n", os.linesep).encode("utf-8"))
