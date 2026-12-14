"""Compatibility names for the explicitly assembled ledger query service."""
from core.adapters.ledger_files import SIG_FILES, SIG_GLOBS, legacy_signature as signature
from core.application.ledger_queries import Ledger
from core.composition.ledger_queries import queries


load = queries.load
derive = queries.derive
month_digest = queries.month_digest
observe_entries = queries.observe_entries
observe_query = queries.observe_query
validate_observations = queries.validate_observations
invalidate = queries.invalidate
stats = queries.stats
