"""Reviewed institution exports. Reads only the bundled directory, never a book."""
from hashlib import sha256
import json
from pathlib import Path
import re
import stat

if __package__:
    from .check import mapping
else:
    # Offline checks can also run from the standalone, unpacked project.
    import runpy
    mapping = runpy.run_path(str(Path(__file__).resolve().with_name("check.py")))["mapping"]


ROOT = Path(__file__).resolve().parent
_PRODUCTS = ("deposit", "credit_card")
_REVIEWS = ("holder_verified", "posting_verified", "distribution_reviewed")
_LABELS = ("name", "name_en", "export_name", "export_name_en")
_KEYS = {"institution_id", "region", "product", "format_id", "revision", "mapping_sha256",
         "aliases", "status", *_REVIEWS, *_LABELS}
_EXAMPLES = {"harbor-card", "harbor-currency", "harbor-deposit", "harbor-identified",
             "north-demo", "south-demo"}


class Unavailable(ValueError):
    """The caller decides how to recover. Errors contain no paths or source fields."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _need(ok, reason):
    if not ok:
        raise Unavailable(reason)


def _id(value):
    return (isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9-]{0,63}", value)
            and not re.fullmatch(r"con|prn|aux|nul|com[1-9]|lpt[1-9]|local", value))


def _proof(format_id, revision, digest):
    _need(_id(format_id), "format_id")
    _need(type(revision) is int and 0 < revision < 2**31, "revision")
    _need(isinstance(digest, str) and re.fullmatch("[a-f0-9]{64}", digest), "digest")


def _read(root, parts, limit):
    path = Path(root)
    try:
        for part in ("", *parts):
            path /= part
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise Unavailable("unsafe_path")
        _need(stat.S_ISREG(info.st_mode) and info.st_size <= limit, "invalid_file")
        with path.open("rb") as stream:
            raw = stream.read(limit + 1)
        _need(len(raw) <= limit, "invalid_file")
        return raw
    except OSError:
        raise Unavailable("missing_file") from None


def _checked(raw, format_id, revision, digest, product):
    _proof(format_id, revision, digest)
    _need(product in _PRODUCTS, "product")
    _need(type(raw) is bytes and len(raw) <= 16384, "invalid_file")
    _need(sha256(raw).hexdigest() == digest, "digest")
    try:
        definition = mapping(raw)
    except (TypeError, ValueError, RecursionError, OverflowError):
        raise Unavailable("invalid_mapping") from None
    _need(definition["id"] == format_id, "format_id")
    _need(definition["revision"] == revision, "revision")
    _need(definition.get("product", "deposit") == product, "product")
    return definition


def read_pinned(raw, *, format_id, revision, mapping_sha256, product):
    """Check a historical copy against its original receipt, independently of today's list."""
    _checked(raw, format_id, revision, mapping_sha256, product)
    return raw


def _object(pairs):
    item = dict(pairs)
    # Invalidating just the malformed object keeps separate formats available.
    return item if len(item) == len(pairs) else None


def _index(root, name, key, *, strict=False):
    raw = _read(root, (name,), 262144)
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
    except (ValueError, RecursionError):
        raise Unavailable("invalid_directory") from None
    _need(isinstance(document, dict) and set(document) == {"version", "formats"}
          and type(document["version"]) is int and document["version"] == 1
          and type(document["formats"]) is list, "invalid_directory")
    rows = {}
    for item in document["formats"]:
        slug = item.get(key) if type(item) is dict else None
        if not _id(slug):
            _need(not strict, "format_id")
            continue
        if slug in rows:
            _need(not strict, "duplicate_format")
            rows[slug] = None
        else:
            rows[slug] = item
    return rows


def _label(value):
    return (type(value) is str and 0 < len(value) <= 80 and value.strip() == value
            and value.isprintable())


def _resolve(root, key, directory, catalog):
    item, row = directory.get(key), catalog.get(key)
    _need(item and row, "unknown_format")
    _need(set(item) == _KEYS and _id(item["institution_id"]), "invalid_directory")
    _need(set(row) == {"id", "revision", "mapping_sha256", "name", "name_en"}
          and _label(row["name"]) and _label(row["name_en"]), "invalid_catalog")
    _need(all(_label(item[k]) for k in _LABELS), "label")
    names = item["aliases"]
    _need(type(names) is list and len(names) <= 20 and all(map(_label, names)), "aliases")
    region = item["region"]
    _need(type(region) is str and re.fullmatch("[A-Z]{2}", region), "region")
    status = item["status"]
    _need(status in ("example", "candidate", "active", "withdrawn"), "status")
    _need(all(type(item[k]) is bool for k in _REVIEWS), "review")
    if status == "active":
        _need(all(item[k] for k in _REVIEWS), "review")
        _need(key not in _EXAMPLES and region != "ZZ", "example")
    _proof(key, row["revision"], row["mapping_sha256"])
    _proof(key, item["revision"], item["mapping_sha256"])
    _need(item["revision"] == row["revision"], "revision")
    _need(item["mapping_sha256"] == row["mapping_sha256"], "digest")
    raw = _read(root, ("connectors", key, "mapping.json"), 16384)
    definition = _checked(raw, key, row["revision"], row["mapping_sha256"], item["product"])
    cols = definition["columns"]
    details = dict(item, identity_required="identity" in cols, currency_required="currency" not in cols,
                   capabilities=dict(transactions=True, period="start" in cols,
                                     opening="opening" in cols, closing="closing" in cols))
    return details, raw


def _list(root, status, region, product):
    try:
        directory = _index(root, "institutions.json", "format_id")
        catalog = _index(root, "catalog.json", "id")
    except Unavailable:
        return []
    results = []
    for key, row in directory.items():
        if not row or row.get("status") != status:
            continue
        if region is not None and row.get("region") != region:
            continue
        if product is not None and row.get("product") != product:
            continue
        try:
            details, _ = _resolve(root, key, directory, catalog)
        except Unavailable:
            continue
        results.append(details)
    return results


def available(*, region=None, product=None, root=ROOT):
    """Return only reviewed formats eligible for new use, one per export."""
    return _list(root, "active", region, product)


def examples(*, root=ROOT):
    """Developer-only demonstration data, never offered for account setup."""
    return _list(root, "example", None, None)


def lookup(format_id, *, revision, mapping_sha256, root=ROOT):
    """Get the exact reviewed mapping bytes or fail without selecting a substitute."""
    _proof(format_id, revision, mapping_sha256)
    directory = _index(root, "institutions.json", "format_id")
    catalog = _index(root, "catalog.json", "id")
    item = directory.get(format_id)
    _need(item, "unknown_format")
    if item.get("status") in ("example", "candidate", "withdrawn"):
        raise Unavailable(item["status"])
    details, raw = _resolve(root, format_id, directory, catalog)
    _need(details["revision"] == revision, "revision")
    _need(details["mapping_sha256"] == mapping_sha256, "digest")
    return raw


def validate_directory(*, root=ROOT):
    """Release builds must account for the whole reviewed directory."""
    directory = _index(root, "institutions.json", "format_id", strict=True)
    catalog = _index(root, "catalog.json", "id", strict=True)
    _need(directory.keys() == catalog.keys(), "catalog_mismatch")
    for key in directory:
        _resolve(root, key, directory, catalog)
