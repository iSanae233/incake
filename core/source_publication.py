"""Journaled source publication and explicit recovery: the sole I/O owner.

Journal v1, allowed targets, before/after validation, lock and epoch ordering
are preserved. Reading a source directory never invokes this module's work.
"""
from core.adapters import json_files
from core.contracts.errors import CorrectionError
from pathlib import Path
import base64
import json
import os
import sys
from core.adapters import publication_storage, storage_atomic
from core.adapters.publication_storage import hash_bytes as _hash_bytes
from core.adapters.root_lock import locked_workspace
from core.contracts.source_evidence import PUBLICATION, error
from core.source_evidence import file_digest


def _replace_bytes(path, data):
    # This module is the source-publication storage adapter. Non-Darwin hosts
    # retain legacy temp permissions; their platform migration is NOT complete.
    darwin = sys.platform == 'darwin'
    storage_atomic.replace_bytes(path, data, sharing_attempts=5,
                                 mode_policy='preserve-posix' if darwin else 'legacy-temp',
                                 sync_directory=darwin)


def _json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()


def _replace_json(path, value):
    _replace_bytes(path, _json_bytes(value))


class PublicationDirectoryError(OSError):
    """Directory completion failed; entry_changed is False/None/True.

    False: unlink not entered; None: unlink raised (outcome unknown);
    True: unlink returned. For sync-only completion it is False: that call
    changes no entry, NOT an assertion that earlier publication did not occur.
    The journal/epoch and fresh target hashes remain the recovery authority.
    """

    def __init__(self, path, stage, entry_changed, cause):
        super().__init__(cause.errno, f'source publication failed at {stage}: {cause}', str(path))
        self.stage, self.entry_changed = stage, entry_changed



def _finish_entry(path, *, remove=False):
    publication_storage.finish_entry(path,remove=remove,error_type=PublicationDirectoryError)


def recover_idle(root):
    """Recover after a process restart without racing an active publisher."""
    from core.adapters.run_records import require_idle
    with locked_workspace(root):
        if not (Path(root) / PUBLICATION).is_file():
            return
        require_idle(root)
        recover(root)


def _publication_target(root, name):
    if not isinstance(name, str):
        raise error("来源恢复记录含无效目标。")
    # All paths are derived by the server. The recovery journal cannot name an
    # original statement, credentials, a month ledger or any outside file.
    import re
    if not re.fullmatch(
        r"(?:ledger/extracted-[0-9]{4}-[0-9]{2}\.bean|ledger/source-extraction/[0-9]{4}-[0-9]{2}\.json|"
        r"review/[0-9]{4}-[0-9]{2}(?:-matching|-enrich|-alipayhk)?\.yaml|"
        r"evidence/wise-original-currency\.yaml|runs/(?:source-attempts-|native-conflicts-)[0-9]{4}-[0-9]{2}\.json|"
        r"runs/[0-9]{4}-[0-9]{2}-(?:extract|all)-[0-9]+\.sources\.json)", name
    ):
        raise error("来源恢复记录含不允许的目标。")
    path = root / name
    if not path.resolve().is_relative_to(root.resolve()):
        raise error("来源恢复目标超出本账本。")
    return path


def recover(root):
    """Finish a prepared publication, checking all targets before any write."""
    from core.contracts.operation_paths import PUBLICATION_EPOCH
    root = Path(root)
    marker = root / PUBLICATION
    with locked_workspace(root):
        if not marker.is_file():
            return False
        try:
            journal = json_files.read_json(marker)
            if journal.get("version") != 1 or not journal["files"]:
                raise ValueError("bad journal")
            planned = publication_storage.checked_replacements(
                journal["files"], target_of=lambda name: _publication_target(root,name),
                read_digest=file_digest,
                conflict=lambda: error("识别中断后资料已有外部改动，请保留记录后核查。"),
            )
        except (TypeError, AttributeError, KeyError, ValueError, OSError) as exc:
            if isinstance(exc, CorrectionError):
                raise
            raise error("来源发布恢复记录无法核实，请保留记录后核查。") from None
        _replace_json(root / PUBLICATION_EPOCH, {"source": journal["identity"], "phase": "publishing"})
        for path, data, changed in planned:
            if changed:
                if data is None:
                    _finish_entry(path, remove=True)
                else:
                    _replace_bytes(path, data)
            else:
                _finish_entry(path)
        _replace_json(root / PUBLICATION_EPOCH, {"source": journal["identity"], "phase": "complete"})
        _finish_entry(marker, remove=True)
        return True


def publish(root, changes):
    """Make the complete staged aggregate recoverable before replacing any file."""
    import uuid
    root = Path(root)
    with locked_workspace(root):
        marker = root / PUBLICATION
        if marker.exists():
            raise error("请先恢复上次识别结果。")
        rows = {}
        for name, blob in changes.items():
            path = _publication_target(root, name)
            before = file_digest(path) if path.is_file() else None
            after = _hash_bytes(blob)
            if before != after:
                rows[name] = dict(before_hash=before, after_hash=after,
                                  after=base64.b64encode(blob).decode("ascii") if blob is not None else None)
        if rows:
            _replace_json(marker, dict(version=1, identity=uuid.uuid4().hex, files=rows))
            recover(root)
