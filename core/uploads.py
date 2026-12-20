"""Bind the existing upload API to source observation, lock and sequencing."""

from functools import partial
import subprocess

from core import facts
from core.adapters.root_lock import locked_workspace
from core.adapters.registration_store import native_channels
from core.application import upload_commands as _commands
from core.application.upload_commands import (
    AlreadyExists, MANIFEST_NAME, MAX_UPLOAD_BYTES, UploadError, _load_manifest, _manifest_path,
    _parse_diagnose, _reason, _save, _visible_files, _write_manifest, identify,
)
from core.composition.source_reads import files as source_reads
from core import source_upload_state


state = partial(source_upload_state.state, reads=source_reads)
_state = partial(source_upload_state._state, reads=source_reads)


def save(root, month, channel_id, filename, data, overwrite=False, slot=None, account_id=None,
         *, expected_version=None, preview_token=None, currency=None, identity=None, mapping=None):
    return _commands.save(root, month, channel_id, filename, data, overwrite, slot, account_id,
                          lock=locked_workspace, next_sequence=facts.next_seq, upload_limit=MAX_UPLOAD_BYTES,
                          native_channels=native_channels,
                          expected_version=expected_version, preview_token=preview_token,
                          currency=currency, identity=identity, mapping=mapping)


def remove(root, month, name, *, expected_version=None):
    return _commands.remove(root, month, name, lock=locked_workspace, expected_version=expected_version)
