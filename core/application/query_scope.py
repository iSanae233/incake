"""Read-scope selection from an observed physical root."""
from contextlib import contextmanager
from functools import wraps

from core.application.ports.root_binding import RootBinding
from core.contracts.legacy_root_identity import (
    _account_day, _archive_identity, _identity_alias, alias_scope, resolved_key, select_voucher,
)
from core.contracts.query_scope import IdentityReadMapping, QueryScope


class ReadScopes:
    def __init__(self, roots: RootBinding):
        self._roots = roots

    def physical_identity(self, root):
        return self._roots.fresh_root(root).identity

    def root_key(self, root):
        return resolved_key(self._roots.read_root(root).path)

    @contextmanager
    def identity_scope(self, candidate, original):
        with alias_scope(self.physical_identity(candidate), self.physical_identity(original)):
            yield

    @contextmanager
    def archived_identity(self, root, month, archive):
        token = _archive_identity.set((self.root_key(root), month, archive))
        try:
            yield
        finally:
            _archive_identity.reset(token)

    @contextmanager
    def account_date(self, root, when):
        token = _account_day.set((self.root_key(root), when))
        try:
            yield
        finally:
            _account_day.reset(token)

    def historical_day(self, root):
        scoped = _account_day.get()
        return scoped[1] if scoped and scoped[0] == self.root_key(root) else None

    def current_scope(self, root, *, month=None, stage=None, as_of=None, archive=None):
        location = self._roots.read_root(root)
        alias, archived = _identity_alias.get(), _archive_identity.get()
        if archived and archived[0] == resolved_key(location.path):
            month = archived[1] if month is None else month
            archive = archived[2] if archive is None else archive
        return QueryScope(location.identity, self.historical_day(root) if as_of is None else as_of,
                          month, stage, archive, IdentityReadMapping(*alias) if alias else None)

    def voucher_selection(self, root, month, archive):
        """Use the matching archive read scope or infer a retained inputs directory."""
        return select_voucher(self._roots.read_root(root).path, month, archive)


def observe_publication(fn):
    """Observe the exact publication during a named, query-bound read."""
    @wraps(fn)
    def read(root, *args, queries, **kwargs):
        with queries.reading(root):
            return fn(root, *args, queries=queries, **kwargs)

    return read
