"""Verify a candidate data tree using only the local trusted reader."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import stat
import sys


ROOT = Path(__file__).resolve().parent
# This path always belongs to the trusted copy, including in proposal mode.
TOOLS = runpy.run_path(str(ROOT / "build_catalog.py"))
BUDGET = 16 * 1024 * 1024
LIMITS = {
    "mapping.json": 16384, "manifest.json": 2048,
    "fixtures/sample.csv": 65536, "fixtures/expected.json": 262144,
}
PUBLIC = {
    ".gitattributes", "__init__.py", "build_catalog.py", "catalog.json", "check.py",
    "convert.py", "test_convert.py", "test_layout.py",
    "manual_csv.py", "institutions.py", "institutions.json",
    "test_manual_csv.py", "test_institutions.py",
    "facts.schema.json", "review.py", "test_review.py", "verify.py", "VERSION",
    "README.md", "GUIDE.md", "CONTRIBUTING.md", "SECURITY.md", "LICENSE", "RELEASE_NOTES.md",
    ".github/workflows/verify.yml", ".github/pull_request_template.md",
    ".github/ISSUE_TEMPLATE/config.yml", ".github/ISSUE_TEMPLATE/bug.yml",
    ".github/ISSUE_TEMPLATE/format.yml",
}


def require(ok):
    if not ok:
        raise ValueError("review_failed")


def kind(path):
    info = path.lstat()
    require(not (getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)))
    if stat.S_ISDIR(info.st_mode):
        return "directory"
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    return "file"


def bounded(path, limit):
    require(kind(path) == "file")
    return TOOLS["read"](path, limit)


def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def inventory(root, names):
    """Check exact path membership, including unexpected files in subdirectories."""
    subdirs = {parent for name in names for parent in Path(name).parents}
    pending = [root]
    found = {}
    while pending:
        folder = pending.pop()
        require(kind(folder) == "directory")
        for path in folder.iterdir():
            relative = path.relative_to(root)
            if kind(path) == "directory":
                require(relative in subdirs)
                pending.append(path)
            else:
                require(relative.as_posix() in names)
                found[relative.as_posix()] = sha256(bounded(path, 1024 * 1024)).hexdigest()
    require(found.keys() == names)
    return dict(sorted(found.items()))


def data_review(root, *, proposal=False):
    require(kind(root) == "directory")
    formats = root / "connectors"
    require(kind(formats) == "directory")
    remaining = BUDGET
    for folder in formats.iterdir():
        require(kind(folder) == "directory" and re.fullmatch("[a-z][a-z0-9-]{0,63}", folder.name))
        require({p.name for p in folder.iterdir()} == {"manifest.json", "mapping.json", "fixtures"})
        fixtures = folder / "fixtures"
        require(kind(fixtures) == "directory")
        require({p.name for p in fixtures.iterdir()} == {"sample.csv", "expected.json"})
        for name, limit in LIMITS.items():
            path = folder / name
            require(kind(path) == "file" and path.stat().st_size <= limit)
            remaining -= path.stat().st_size
            require(remaining >= 0)
    # The trusted builder checks invented account markers or a required
    # null when there is no account column. All rows still need manual review.
    catalog = TOOLS["catalog"](root)
    payload = encode(catalog)
    require(len(payload) <= 262144)
    if proposal:
        baseline = {item["id"]: item for item in TOOLS["catalog"](ROOT)["formats"]}
        proposed = {item["id"]: item for item in catalog["formats"]}
        require(baseline.keys() <= proposed.keys())
        for key, old in baseline.items():
            new = proposed[key]
            if old["mapping_sha256"] != new["mapping_sha256"]:
                require(new["revision"] > old["revision"])
    else:
        require(payload == bounded(root / "catalog.json", 262144))
    return catalog


def manifest(root):
    catalog = data_review(root)
    # Execute only the trusted local implementation. Candidate rows are data.
    institution_tools = runpy.run_path(str(ROOT / "institutions.py"))
    institution_tools["validate_directory"](root=root)
    names = PUBLIC | {"connectors/" + row["id"] + "/" + name
                      for row in catalog["formats"] for name in LIMITS}
    if (root / "RELEASE.json").exists():
        names.add("RELEASE.json")
    entries = inventory(root, names)
    entries.pop("RELEASE.json", None)
    version = bounded(root / "VERSION", 64).decode("ascii").strip()
    require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-rc\.[1-9][0-9]*)?", version))
    schema = json.loads(bounded(root / "facts.schema.json", 65536))["properties"]["schema_version"]["const"]
    for row in catalog["formats"]:
        facts = root / "connectors" / row["id"] / "fixtures" / "expected.json"
        require(json.loads(bounded(facts, LIMITS["fixtures/expected.json"]))["schema_version"] == schema)
    return {"version": version, "schema_version": schema, "catalog_version": catalog["version"], "sha256": entries}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    commands.add_parser("proposal").add_argument("root", type=Path)
    for name in ("catalog", "release", "manifest"):
        commands.add_parser(name)
    args = parser.parse_args()
    try:
        if args.mode == "proposal":
            data_review(args.root.absolute(), proposal=True)
        elif args.mode == "catalog":
            data_review(ROOT)
        else:
            raw = encode(manifest(ROOT))
            if args.mode == "manifest":
                sys.stdout.buffer.write(raw)
                return
            require(raw == bounded(ROOT / "RELEASE.json", 1024 * 1024))
    except (ValueError, TypeError, OSError, ArithmeticError, RecursionError, KeyError, IndexError, AttributeError):
        # Never log candidate-controlled paths, field values or parser tracebacks.
        sys.exit("Review failed. Check the layout, synthetic fixtures, revisions and catalog locally.")
    print("Review passed.")


if __name__ == "__main__":
    main()
