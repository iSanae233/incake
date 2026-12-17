import base64
from dataclasses import dataclass
from hashlib import sha256
import json
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


CATALOG_LIMIT = 2 * 1024 * 1024
PACKAGE_LIMIT = 16384
BUNDLE_LIMIT = 32 * 1024 * 1024
LIFETIME = 31 * 86400
SUPPORTED_PROTOCOLS = (1, 2)
CATALOG_DOMAIN = b"incake.csv.catalog.v1\0"
ROTATION_DOMAIN = b"incake.csv.rotation.v1\0"


class StoreError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def require(ok, code="invalid_catalog"):
    if not ok:
        raise StoreError(code)


def number(value, minimum=1):
    return type(value) is int and minimum <= value < 2**53


def canonical(value):
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                          allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError, OverflowError):
        raise StoreError("invalid_json") from None


def _unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "invalid_json")
    return result


def _bad_number(value):
    raise StoreError("invalid_json")


def decode(data, limit):
    require(type(data) is bytes and 0 < len(data) <= limit, "size")
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_unique,
                          parse_float=_bad_number, parse_constant=_bad_number)
    except (ValueError, RecursionError, OverflowError):
        raise StoreError("invalid_json") from None


def unbase64(text):
    require(type(text) is str, "invalid_bundle")
    try:
        return base64.b64decode(text, validate=True)
    except ValueError:
        raise StoreError("invalid_bundle") from None


def digest(raw):
    return sha256(raw).hexdigest()


def _hex(value, length):
    require(type(value) is str and re.fullmatch(f"[0-9a-f]{{{length * 2}}}", value), "signature")
    return bytes.fromhex(value)


def verify(key, signature, message):
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(_hex(signature, 64), message)
    except (ValueError, InvalidSignature):
        raise StoreError("signature") from None


def rotation_message(previous, new, version):
    return ROTATION_DOMAIN + canonical(dict(previous=previous.hex(), key=new.hex(), version=version))


def trusted_key(root, rotations):
    require(type(root) is bytes and len(root) == 32, "unconfigured")
    require(type(rotations) is list and len(rotations) <= 64, "rotation")
    key, seen = root, {root}
    for version, part in enumerate(rotations, 2):
        require(type(part) is dict and set(part) == {"version", "key", "old", "new"}
                and number(part["version"]) and part["version"] == version, "rotation")
        new = _hex(part["key"], 32)
        require(new not in seen, "rotation")
        message = rotation_message(key, new, version)
        verify(key, part["old"], message)
        verify(new, part["new"], message)
        seen.add(new)
        key = new
    return key


def pin(format_id, revision, mapping_sha256):
    from incake_connectors import institutions
    try:
        institutions._proof(format_id, revision, mapping_sha256)
    except institutions.Unavailable:
        raise StoreError("invalid_selection") from None
    return format_id, revision, mapping_sha256


def item_pin(item):
    row = item["row"]
    return pin(row["format_id"], row["revision"], row["mapping_sha256"])


def package_path(item):
    slug, revision, checksum = item_pin(item)
    return f"formats/{slug}/{revision}/{checksum}.json"


def _text(value, limit):
    return type(value) is str and value.strip() == value and 0 < len(value) <= limit and value.isprintable()


def validate_item(item):
    from incake_connectors import institutions
    require(type(item) is dict and set(item) == {"row", "length", "protocol", "changes", "guide", "withdrawn"})
    row = item["row"]
    require(type(row) is dict and set(row) == institutions._KEYS)
    key = item_pin(item)
    require(row["status"] == "active" and all(row[k] is True for k in institutions._REVIEWS)
            and key[0] not in institutions._EXAMPLES, "unreviewed")
    require(institutions._id(row["institution_id"]) and row["product"] in ("deposit", "credit_card"))
    region = row["region"]
    require(type(region) is str and re.fullmatch("[A-Z]{2}", region) and region != "ZZ")
    require(all(institutions._label(row[k]) for k in institutions._LABELS))
    names = row["aliases"]
    require(type(names) is list and len(names) <= 20 and all(map(institutions._label, names)))
    require(number(item["length"]) and item["length"] <= PACKAGE_LIMIT, "size")
    require(number(item["protocol"]) and type(item["withdrawn"]) is bool)
    require(_text(item["guide"], 2048) and _text(item["changes"], 512))
    return key


def _definition(raw):
    from core.adapters.csv_service import public_definition
    try:
        return public_definition(raw)
    except ValueError as error:
        raise StoreError("service_unavailable" if str(error) == "service_unavailable"
                         else "invalid_mapping") from None


def mapping_protocol(raw):
    return _definition(raw)["date_protocol"]


def verify_package(item, raw):
    require(item["protocol"] in SUPPORTED_PROTOCOLS, "incompatible")
    require(type(raw) is bytes and len(raw) == item["length"], "length")
    key, revision, checksum = item_pin(item)
    require(digest(raw) == checksum, "digest")
    meta = _definition(raw)
    require(item["protocol"] == meta["date_protocol"], "incompatible")
    require((key, revision, item["row"]["product"]) ==
            (meta["id"], meta["revision"], meta["product"]), "invalid_mapping")
    return raw


@dataclass(frozen=True)
class Catalog:
    envelope: dict
    entries: dict
    latest: dict

    @property
    def signed(self):
        return self.envelope["signed"]

    def fresh(self, now):
        require(self.signed["issued"] <= now, "future")
        require(now < self.signed["expires"], "expired")


def verify_catalog(raw, root):
    envelope = decode(raw, CATALOG_LIMIT)
    require(type(envelope) is dict and set(envelope) == {"signed", "signature"})
    doc = envelope["signed"]
    require(type(doc) is dict and set(doc) == {"schema", "sequence", "issued", "expires", "rotations", "formats"})
    key = trusted_key(root, doc["rotations"])
    verify(key, envelope["signature"], CATALOG_DOMAIN + canonical(doc))
    require(number(doc["schema"]) and doc["schema"] == 1, "protocol")
    require(number(doc["sequence"]) and number(doc["issued"], 0) and number(doc["expires"]))
    require(0 < doc["expires"] - doc["issued"] <= LIFETIME, "expiry")
    require(type(doc["formats"]) is list and len(doc["formats"]) <= 2048)
    entries, latest, identities = {}, {}, {}
    for item in doc["formats"]:
        slug, version, _ = validate_item(item)
        require((slug, version) not in entries, "conflict")
        identity = tuple(item["row"][k] for k in ("region", "institution_id", "product"))
        require(identities.setdefault(slug, identity) == identity, "conflict")
        entries[slug, version] = item
        if slug not in latest or latest[slug]["row"]["revision"] < version:
            latest[slug] = item
    return Catalog(envelope, entries, latest)


def advance(previous, candidate, now):
    candidate.fresh(now)
    if previous is None:
        return
    old, new = previous.signed, candidate.signed
    require(new["sequence"] >= old["sequence"] and new["issued"] >= old["issued"], "rollback")
    if new["sequence"] == old["sequence"]:
        require(new == old, "conflict")
        return
    require(new["rotations"][:len(old["rotations"])] == old["rotations"], "rotation")
    for key, item in previous.entries.items():
        replacement = candidate.entries.get(key)
        require(replacement is not None, "rollback")
        require(not item["withdrawn"] or replacement["withdrawn"], "rollback")
        require({**item, "withdrawn": replacement["withdrawn"]} == replacement, "conflict")
    for key in candidate.entries.keys() - previous.entries.keys():
        slug, revision = key
        require(slug not in previous.latest or revision > previous.latest[slug]["row"]["revision"], "rollback")
