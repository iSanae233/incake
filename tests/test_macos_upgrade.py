"""Check the release harness using only synthetic data and launcher replies."""
import json
from pathlib import Path
from types import SimpleNamespace
import pytest

from tools import check_macos_upgrade as upgrade


@pytest.mark.parametrize("change", ["book", "data_home", "runtime", "installation", "version",
                                    "state", "architecture", "mode"])
def test_launcher_rejects_unexpected_target(tmp_path, monkeypatch, change):
    home, app = tmp_path / "home", tmp_path / "incake.app"
    resources = app / "Contents/Resources"
    data = home / upgrade.DATA
    report = dict(book=str(data / "ledgers/main"), data_home=str(data), runtime=str(resources / upgrade.PYTHON),
                  installation=str(resources / "installation.json"), version=upgrade.CANDIDATE,
                  state="ready", architecture="arm64", mode="standalone-first-run")
    monkeypatch.setattr(upgrade.subprocess, "run",
                        lambda *a, **kw: SimpleNamespace(stdout=json.dumps(report)))
    upgrade.status(app, home, upgrade.CANDIDATE)
    report[change] = "unexpected"
    with pytest.raises(RuntimeError):
        upgrade.status(app, home, upgrade.CANDIDATE)


@pytest.mark.parametrize("change", ["registry.yaml", "ledgers/main/main.bean", "ledgers/main/archives/statement"])
def test_snapshot_covers_the_registered_book(tmp_path, change):
    target = tmp_path / change
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"before")
    previous = upgrade.snapshot(tmp_path)
    target.write_bytes(b"after")
    assert previous != upgrade.snapshot(tmp_path)


def test_reject_redirected_book(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    data = tmp_path / "data"
    data.mkdir()
    (data / "book").symlink_to(outside, target_is_directory=True)
    with pytest.raises(RuntimeError, match="link"):
        upgrade.snapshot(data)


def test_reject_non_fixture_replay(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(RuntimeError, match="fixture"):
        upgrade.replay(Path("incake.app/Contents/Resources"))
