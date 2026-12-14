"""Build the reviewed definitions index offline. Never scan user statements."""
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re
import runpy
import tempfile

ROOT = Path(__file__).resolve().parent
# Resolve the trusted reader relative to this tool even under python -I.
reader = runpy.run_path(str(ROOT / "check.py"))
mapping, parse_fixture, read, unique = (reader[k] for k in ("mapping", "parse_fixture", "read", "unique"))


def _synthetic_token(value):
    if not isinstance(value, str) or not re.fullmatch(r"DEMO-[A-Z0-9-]{1,32}", value):
        raise ValueError("invalid synthetic identifier")


def check_example(definition, sample, expected):
    """Missing account evidence must stay null. Present identifiers must be invented."""
    columns = definition["columns"]
    if not isinstance(expected, dict) or "identity_evidence" not in expected:
        raise ValueError("invalid fixture")
    identity = expected["identity_evidence"]
    if "identity" in columns:
        _synthetic_token(identity)
    elif identity is not None:
        raise ValueError("unexpected identity evidence")
    if "identity_check" in columns:
        # The secondary identifier is not serialized in the expected facts.
        stream = StringIO(sample.decode(definition["encoding"]), newline="")
        records = csv.reader(stream, delimiter=definition["delimiter"], strict=True)
        for _, fields in reader["records"](records, definition):
            _synthetic_token(fields["identity_check"])


def catalog(root=ROOT):
    rows = []
    directories = root / 'connectors'
    if directories.is_symlink():
        raise ValueError("invalid connector directory")
    for item in sorted(directories.iterdir()):
        if item.is_symlink() or not item.is_dir() or (item / 'fixtures').is_symlink():
            raise ValueError("invalid connector layout")
        raw = read(item / 'mapping.json', 16384)
        meta = json.loads(read(item / 'manifest.json', 2048), object_pairs_hook=unique)
        m = mapping(raw)
        if (item.name != m['id'] or not re.fullmatch('[a-z][a-z0-9-]{0,63}', item.name)
                or re.fullmatch(r'con|prn|aux|nul|com[1-9]|lpt[1-9]', item.name)
                or not isinstance(meta, dict)
                or ('identity' not in m['columns'] and 'product' not in m)
                or m['revision'] >= 2**31
                or set(meta) != {'name', 'name_en'}
                or any(not isinstance(s, str) or not 1 <= len(s) <= 80 or not s.isprintable()
                       for s in meta.values())):
            raise ValueError("invalid connector manifest")
        expected = json.loads(read(item / 'fixtures/expected.json', 16*1024*1024), object_pairs_hook=unique)
        sample = read(item / 'fixtures/sample.csv', 4*1024*1024)
        actual = parse_fixture(raw, sample, expected)
        check_example(m, sample, expected)
        if json.dumps(expected, sort_keys=True) != json.dumps(actual, sort_keys=True):
            raise ValueError("fixture mismatch")
        rows.append(dict(id=m['id'], revision=m['revision'], mapping_sha256=sha256(raw).hexdigest(), **meta))
    if not rows:
        raise ValueError("no approved formats")
    return {'version': 1, 'formats': rows}


def build(root=ROOT):
    target = root / "catalog.json"
    raw = (json.dumps(catalog(root), ensure_ascii=False, indent=2) + "\n").encode()
    if len(raw) > 262144:
        raise ValueError("catalog too large")
    if target.is_symlink():
        raise ValueError("invalid catalog destination")
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(raw)
    try:
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == '__main__':
    build()
