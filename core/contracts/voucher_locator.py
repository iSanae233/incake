"""Encode v1 voucher evidence without looking up a ledger or granting authority."""
from base64 import urlsafe_b64decode, urlsafe_b64encode
import json


def encode_locator(payload):
    return urlsafe_b64encode(json.dumps(payload, sort_keys=True).encode()).decode().rstrip("=")


def decode_locator(locator):
    return json.loads(urlsafe_b64decode(locator + "=" * (-len(locator) % 4)))


def rebind_proof(ref, locator_root, owner):
    payload = decode_locator(ref["locator"])
    payload.pop("context_owner", None)
    payload.pop("context_key", None)
    payload.update(root=locator_root, voucher_proof_owner=owner)
    return {**ref, "locator": encode_locator(payload)}
