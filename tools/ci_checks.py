"""Check the source inventory and select CI suites for the PR merge result."""

import hashlib
import os
from pathlib import Path
import subprocess
import sys

ALL = {"docs", "frontend", "backend", "native"}
PYTHON = {"backend", "native"}
# The statement HTTP tests import helpers from other test modules.
INTEGRATION_TESTS = {
    "tests/test_desktop_continuity.py", "tests/test_desktop_release_pair.py",
    "tests/test_mcp_install_binding.py", "tests/test_statement_formats_http.py",
    "tests/test_account_reconciliation.py", "tests/test_community_pipeline.py",
    "tests/test_scoped_extraction.py", "tests/community_fixtures.py",
    "tests/month_workflow_fixture.py", "tests/conftest.py",
}


def backend_test(path):
    file = Path(path)
    return path.startswith("tests/") and (file.match("test_*.py") or file.match("*_test.py"))


def backend_shard(paths, shard, total):
    if not 1 <= shard <= total:
        raise ValueError("Invalid backend shard")
    files = sorted(path for path in paths if backend_test(path))
    selected = files[shard - 1::total]
    if not selected:
        raise ValueError("Empty backend shard")
    return selected


def suites(path):
    if path.startswith("docs/screenshots/") and path.endswith(".png"):
        return {"docs"}
    if path in {"README.md", "SECURITY.md"} or (path.startswith("docs/") and path.endswith(".md")):
        if path == "docs/interfaces/local-mcp.md":
            return PYTHON | {"docs"}
        return {"docs"}
    if path.startswith("web/") or (path.startswith("tests/frontend_") and path.endswith(".mjs")):
        return {"frontend"}
    if path in INTEGRATION_TESTS:
        return PYTHON
    if backend_test(path) or (path.startswith(("core/engines/", "tests/fixtures/")) and path.endswith(".py")):
        return {"backend"}
    if (
        path == "core/adapters/csv_trials.json"
        or path.startswith(("scripts/api_", "scripts/webapp.", "core/contracts/"))
        or (path.startswith("scripts/") and path.endswith("_routes.py"))
    ):
        return PYTHON | {"frontend"}
    if path.startswith(("core/", "importers/", "packaging/", "scripts/mcp_",
                        "tools/check_macos_", "tools/check_csv_", "tools/macos_")) or path in {
        "tools/prepare_csv_xpc.py", "tools/check_desktop_release.py", "tools/verify_mcp_pair.py",
        "import.py", "requirements.txt", "requirements-test.txt",
        "scripts/desktop.py", "scripts/ledger_mcp.py", "BRANDING.md", "NOTICE.md",
    }:
        return PYTHON
    return ALL


def select(paths, manifest):
    changed = set(paths) - {manifest}
    return set().union(*(suites(path) for path in changed)) or ALL


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging"))
    from build_portable import CODE_ROOT, MANIFEST, _manifest
    from public_files import _tracked

    if sys.argv[1:] == ["--backend"]:
        paths = (p.as_posix() for p in _tracked(CODE_ROOT, "tests"))
        files = backend_shard(paths, int(os.environ["SHARD"]), int(os.environ["TOTAL"]))
        os.execv(sys.executable, [sys.executable, "-B", "-m", "pytest", "-q", "-rs",
                                  "--durations=5", "-p", "no:cacheprovider", *files])

    hashes = _manifest()
    mismatch = _tracked(CODE_ROOT) ^ (hashes.keys() | {MANIFEST})
    if mismatch:
        raise SystemExit(f"Source inventory mismatch: {sorted(mismatch)!r}")
    for path, expected in hashes.items():
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise SystemExit(f"Source checksum mismatch: {path!r}")

    selected = ALL
    if os.environ["GITHUB_EVENT_NAME"] == "pull_request":
        # The first parent is the base. Count both sides of a rename.
        diff = subprocess.check_output(["git", "diff", "--no-renames", "--name-only", "-z", "HEAD^1", "HEAD"])
        selected = select(diff.decode().split("\0")[:-1], str(MANIFEST))
    print("Selected suites:", ", ".join(sorted(selected)))
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        for suite in sorted(ALL):
            print(f"{suite}={str(suite in selected).lower()}", file=output)


if __name__ == "__main__":
    main()
