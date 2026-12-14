"""Compatibility bindings for exact refund reads and the traditional lock name."""
from contextlib import contextmanager
from functools import partial

from core.adapters.root_lock import locked_workspace
from core.application import refund_queries as model
from core.application.refund_queries import (
    CAPACITY, STALE, RefundLinkError, _FIELD, _PROOF_FIELDS, _image_reference, _leg, _merchant_match, _plain, _posted_ref,
    _proof_key, _retention_sources, _txn_basis, approved_restatement_scope, invalidate_read_scope, read_scope,
)
from core.composition.refund_queries import files, candidates_payload, resolve_original, saved_original_references


_Context = partial(model._Context,files=files)
_posted = files.posted


@contextmanager
def write_lock(root):
    with locked_workspace(root):
        yield
