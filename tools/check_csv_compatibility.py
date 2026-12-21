"""Replay all pinned CSV layouts against synthetic ledgers on Linux and macOS."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET


def run_tests(name, args, expected=None):
    report = Path(os.environ["RUNNER_TEMP"]) / (name + ".xml")
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                    "--junitxml", str(report), *args], check=True)
    tests = ET.parse(report).findall(".//testcase")
    if not tests or any(t.find("skipped") is not None for t in tests):
        raise RuntimeError(f"{name}: missing or skipped tests")
    if expected is not None and len(tests) != expected:
        raise RuntimeError(f"{name}: expected {expected} tests, got {len(tests)}")


def replay(cases):
    ids = [case["format_id"] for case in cases]
    if len(ids) != 180 or len(set(ids)) != 180:
        raise ValueError("Expected 180 unique CSV formats")

    def verify(k):
        names = [f"tests/test_csv_trials.py::test_trial_and_closing[{key}]" for key in ids[k::4]]
        run_tests(f"batch-{k}", names, len(names))

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(verify, range(4)))
    run_tests("other", [
        "-k", "not trial_and_closing", "tests/test_confirmed_csv.py", "tests/test_csv_service.py",
        "tests/test_macos_upgrade.py", "tests/test_csv_trials.py", "tests/test_csv_closing.py",
        "tests/test_statement_formats_http.py", "tests/test_format_store.py", "tests/test_csv_compatibility.py",
    ])


if __name__ == "__main__":
    replay(json.loads(Path("core/adapters/csv_trials.json").read_bytes())["formats"])
