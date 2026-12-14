"""The old locator root key over a supplied, resolved path."""
from contextlib import contextmanager
from contextvars import ContextVar
import os
import re

from core.contracts.legacy_hash import correction_digest
from core.contracts.archive_paths import is_archive_name


_account_day = ContextVar("correction_account_day", default=None)
_archive_identity = ContextVar("correction_archive_identity", default=None)
_identity_alias = ContextVar("correction_identity_alias", default=None)
_MONTH = re.compile(r"(?!0000)[0-9]{4}-(?:0[1-9]|1[0-2])")
_ARCHIVE = re.compile(r"^v([0-9]+)$")


def resolved_key(path):
    if (path.name == "inputs" and path.parent.parent.parent.name == "archives"
            and _ARCHIVE.fullmatch(path.parent.name) and _MONTH.fullmatch(path.parent.parent.name)):
        path = path.parents[3]
    physical = os.path.normcase(str(path))
    alias = _identity_alias.get()
    return correction_digest(alias[1] if alias and alias[0] == physical else physical)


@contextmanager
def alias_scope(candidate_identity, original_identity):
    """Associate already observed identities for reads inside this scope."""
    token = _identity_alias.set((candidate_identity, original_identity))
    try:
        yield
    finally:
        _identity_alias.reset(token)


def select_voucher(path, month, archive):
    locator_root = resolved_key(path)
    scoped = _archive_identity.get()
    if archive is None and scoped and scoped[:2] == (locator_root, month):
        archive = scoped[2]
    if (archive is None and path.name == "inputs" and path.parent.parent.parent.name == "archives"
            and is_archive_name(path.parent.name) and path.parent.parent.name == month):
        archive = path.parent.name
    return locator_root, archive
