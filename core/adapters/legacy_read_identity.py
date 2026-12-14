"""Physical read identity for legacy locators, independent of write admission."""
from contextlib import contextmanager

from core.adapters.root_binding import FileRootBinding
from core.contracts.legacy_root_identity import _identity_alias, alias_scope, resolved_key, select_voucher


_roots = FileRootBinding()


def physical_identity(root):
    return _roots.fresh_root(root).identity


def resolved_path(root):
    return _roots.read_root(root).path


def root_key(root):
    return resolved_key(resolved_path(root))


@contextmanager
def identity_scope(candidate, original):
    with alias_scope(physical_identity(candidate), physical_identity(original)):
        yield


def voucher_selection(root, month, archive):
    return select_voucher(resolved_path(root), month, archive)
