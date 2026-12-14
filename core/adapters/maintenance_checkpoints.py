"""Exact physical maintenance snapshots and restoration of archive high-water receipts."""
import hashlib
from pathlib import Path
import shutil

from core.adapters.archive_index import finish_index_restore, restore_index_values
from core.adapters.json_files import atomic_json as save_checkpoint, read_json as read_checkpoint
from core.contracts.errors import RestatementError


def snapshot(root):
    root=Path(root)
    return {p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob('*')) if p.is_file()}


def restore_files(root, backup, expected_after):
    original=snapshot(backup)
    indexes = restore_index_values(root,backup,original,expected_after)
    for rel in sorted(set(expected_after)-set(original),reverse=True):
        (root/rel).unlink()
    for rel in original:
        if expected_after.get(rel)!=original[rel]:
            dest=root/rel;dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(backup/rel,dest)
    try:
        finish_index_restore(root,backup,indexes)
    except ValueError as error:
        raise RestatementError(str(error)) from error
    restored=snapshot(root)
    if {k:v for k,v in restored.items() if k not in indexes}!={k:v for k,v in original.items() if k not in indexes}:
        raise RestatementError('备份恢复核对失败，请保留全部证据')
