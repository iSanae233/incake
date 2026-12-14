"""Read and atomically replace operational records in their existing on-disk format."""
from datetime import datetime, timezone
import errno
import json
import os
from pathlib import Path
import time

from core.adapters.storage_atomic import AtomicReplaceError, replace_bytes


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def read_json(path, default=None):
    p = Path(path)
    for attempt in range(5):
        try:
            return json.loads(p.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return default
        except PermissionError as exc:
            # Windows can briefly refuse an open while the worker replaces a
            # draft. Python's file open can expose this as EACCES alone.
            if (os.name != 'nt' or exc.errno != errno.EACCES
                    or getattr(exc, 'winerror', None) not in (None, 5, 32, 33) or attempt == 4):
                raise
            time.sleep(.01 * (attempt + 1))


def atomic_json(path, value):
    atomic_bytes(path, (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)+'\n').encode())



def atomic_bytes(path, content):
    try:
        replace_bytes(path, content, sharing_attempts=5, mode_policy='legacy-temp')
    except AtomicReplaceError as exc:
        raise exc.original_error from None
