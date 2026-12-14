"""Inspect prepared replacement bytes and finish directory entry durability.

A caller owns the journal, physical lock, fixed target set and lifecycle.
These operations cannot admit a pathname or start, replay or commit a journal.
"""
import base64
import hashlib
import os
import sys


class DirectoryEntryError(OSError):
    def __init__(self, path, stage, entry_changed, cause):
        super().__init__(cause.errno, f'publication directory operation failed at {stage}: {cause}', str(path))
        self.entry_changed = entry_changed


def hash_bytes(blob):
    return hashlib.sha256(blob).hexdigest() if blob is not None else None


def checked_replacements(files, *, target_of, read_digest, conflict):
    """Verify payload and before/after for every owner-approved target."""
    planned = []
    for name, row in files.items():
        path = target_of(name)
        data = base64.b64decode(row["after"],validate=True) if row["after"] is not None else None
        if hash_bytes(data) != row["after_hash"]:
            raise ValueError("bad payload")
        actual = read_digest(path) if path.exists() else None
        if actual not in (row["before_hash"],row["after_hash"]):
            raise conflict()
        planned.append((path,data,actual != row["after_hash"]))
    return planned


def finish_entry(path, *, remove=False, error_type):
    """Delete or confirm a directory entry and retry of immediate-parent sync.

    Darwin opens the parent BEFORE unlink, then fsyncs even if already absent.
    Recover also syncs unchanged after-targets to retry a previous post-replace
    sync failure. No ancestor mkdir durability or power-loss guarantee is made.
    Other platforms retain the old unlink/no-directory-sync semantics.
    """
    if sys.platform != 'darwin':
        if remove:
            path.unlink(missing_ok=True)
        return
    fd, changed, stage, failure = None, False, 'directory-open', None
    try:
        try:
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        except FileNotFoundError:
            if not remove and not path.parent.exists():
                return  # absent deletion target whose parent was never created
            raise
        if remove:
            stage, changed = 'unlink', None
            path.unlink(missing_ok=True)
            changed = True
        stage = 'directory-sync'
        os.fsync(fd)
        stage = 'directory-close'
        closing, fd = fd, None
        os.close(closing)
    except OSError as exc:
        failure = error_type(path, stage, changed, exc)
        raise failure from exc
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError as exc:
                if failure is not None:
                    failure.add_note(f'directory close also failed: {exc}')
                else:
                    raise error_type(path, 'directory-close', changed, exc) from exc
