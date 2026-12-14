"""Rollback a bounded set of accounting outputs when a write stage fails.

Callers hold the workspace write lock. Raw imports, reports and archives are
never part of an apply transaction. The pending marker lets an interrupted
process be distinguished from a successfully stamped import.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import sys
import tempfile

from core.contracts.errors import RollbackError


def native_apply_platform():
    """Durable apply is enabled only on platforms with an integrated metadata adapter."""
    return sys.platform == 'darwin'


@contextmanager
def file_transaction(paths, pending, *, publication_epoch=None):
    paths = [Path(p) for p in paths]
    pending = Path(pending)
    saved = {p: (p.read_bytes(), p.stat()) if p.exists() else None
             for p in [*paths, pending]}
    pending.parent.mkdir(parents=True, exist_ok=True)
    pending.write_text("入账尚未完成，请重新入账。\n", encoding="utf-8")
    try:
        if publication_epoch is not None:
            publication_epoch('publishing')
        yield
        if publication_epoch is not None:
            publication_epoch('committed')
    except BaseException:
        # Restore the marker last: a failed rollback must remain incomplete.
        try:
            for p, before in saved.items():
                if p == pending and publication_epoch is not None:
                    publication_epoch('rolled_back')
                if before is None:
                    p.unlink(missing_ok=True)
                else:
                    content, st = before
                    if not p.exists() or p.read_bytes() != content:
                        fd, name = tempfile.mkstemp(dir=p.parent, prefix=p.name + ".restore-")
                        try:
                            with os.fdopen(fd, "wb") as out:
                                out.write(content)
                            os.replace(name, p)
                        finally:
                            Path(name).unlink(missing_ok=True)
                    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
        except OSError as error:
            raise RollbackError("自动恢复入账文件失败，请保留日志并重新入账。") from error
        raise
    else:
        pending.unlink(missing_ok=True)
