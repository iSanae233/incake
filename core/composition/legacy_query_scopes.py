"""Bind the retained standalone query identity helpers."""
from core.adapters.root_binding import FileRootBinding
from core.application.query_scope import ReadScopes
from core.contracts.legacy_root_identity import _account_day, _archive_identity, _identity_alias


scopes = ReadScopes(FileRootBinding())
root_key = scopes.root_key
physical_identity = scopes.physical_identity
identity_scope = scopes.identity_scope
archived_identity = scopes.archived_identity
account_date = scopes.account_date
historical_day = scopes.historical_day
current_scope = scopes.current_scope
cache_identity = current_scope
voucher_selection = scopes.voucher_selection
