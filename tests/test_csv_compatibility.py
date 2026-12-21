import json
from pathlib import Path
import subprocess

import pytest

from tools import check_csv_compatibility as csv


CASES = json.loads((Path(__file__).resolve().parents[1] / "core/adapters/csv_trials.json").read_bytes())["formats"]


def test_replay_covers_each_format_once(monkeypatch):
    calls = {}

    def record(name, args, expected=None):
        calls[name] = args, expected

    monkeypatch.setattr(csv, "run_tests", record)
    csv.replay(CASES)
    for k in range(4):
        names, count = calls[f"batch-{k}"]
        assert count == len(names) == 45
        assert names == [f"tests/test_csv_trials.py::test_trial_and_closing[{c['format_id']}]" for c in CASES[k::4]]
    assert calls["other"][0][:2] == ["-k", "not trial_and_closing"]


@pytest.mark.parametrize("cases", [CASES[:-1], CASES[:-1] + CASES[:1]])
def test_invalid_inventory(cases):
    with pytest.raises(ValueError, match="180 unique"):
        csv.replay(cases)


@pytest.mark.parametrize(
    "body,expected,error",
    [
        pytest.param("", None, "missing or skipped tests", id="empty-report"),
        pytest.param("<testcase><skipped/></testcase>", 1, "missing or skipped tests", id="skipped"),
        pytest.param("<testcase/>", 2, "expected 2 tests, got 1", id="wrong-count"),
    ],
)
def test_incomplete_reports_fail(tmp_path, monkeypatch, body, expected, error):
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: None)
    (tmp_path / "batch.xml").write_text(f"<testsuite>{body}</testsuite>")
    with pytest.raises(RuntimeError, match=error):
        csv.run_tests("batch", [], expected=expected)


def test_worker_failure_propagates(monkeypatch, tmp_path):
    def fail(args, *, check):
        assert check
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(subprocess.CalledProcessError):
        csv.replay(CASES)
