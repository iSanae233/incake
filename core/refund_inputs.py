"""Compatibility bindings for posted refund source facts."""
from core.contracts.errors import RefundLinkError
from core.domain.refund_reference import _leg, _posted_ref
from core.composition.refund_queries import files, saved_original_references


_posted = files.posted
