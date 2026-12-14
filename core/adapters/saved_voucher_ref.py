"""Rebind trusted persisted voucher proofs to their ledger's read identity."""
from core.adapters.legacy_read_identity import root_key
from core.contracts.voucher_locator import decode_locator, rebind_proof


def bind_saved(root, ref, owner):
    return rebind_proof(ref, root_key(root), owner)


def internal_reference(root, ref):
    """Rebase a trusted stored proof after copying a workspace; never a request."""
    owner = decode_locator(ref["locator"]).get("voucher_proof_owner")
    return bind_saved(root, ref, owner) if owner else ref
