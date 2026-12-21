"""Check the release harness using only synthetic data and launcher replies."""
import json
import subprocess
import sys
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
                  installation=str(resources / "installation.json"), version="1.0.0-beta.7",
                  state="ready", architecture="arm64", mode="standalone-first-run")
    monkeypatch.setattr(upgrade.subprocess, "run",
                        lambda *a, **kw: SimpleNamespace(stdout=json.dumps(report)))
    upgrade.status(app, home, "1.0.0-beta.7")
    report[change] = "unexpected"
    with pytest.raises(RuntimeError):
        upgrade.status(app, home, "1.0.0-beta.7")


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


@pytest.mark.parametrize("change", ["none", "mode", "link", "contents", "extra-empty", "missing-empty",
                                    "directory-mode", "root-mode"])
def test_packaged_bundle_matches_original(tmp_path, change):
    original = tmp_path.resolve() / "incake Development.app"
    packaged = tmp_path.resolve() / "mounted.app"
    for app in (original, packaged):
        resources = app / "Contents/Resources"
        (resources / "empty").mkdir(parents=True)
        app.chmod(0o755)
        resources.chmod(0o755)
        for name in ("launcher", "copy"):
            (app / name).write_bytes(b"same bytes")
            (app / name).chmod(0o755)
        (app / "current").symlink_to("launcher")
    if change == "mode":
        (packaged / "launcher").chmod(0o644)
    elif change == "link":
        (packaged / "current").unlink()
        (packaged / "current").symlink_to("copy")
    elif change == "contents":
        (packaged / "launcher").write_bytes(b"changed")
    elif change == "extra-empty":
        (packaged / "Contents/Resources/extra-empty").mkdir()
    elif change == "missing-empty":
        (packaged / "Contents/Resources/empty").rmdir()
    elif change == "directory-mode":
        (packaged / "Contents/Resources").chmod(0o700)
    elif change == "root-mode":
        packaged.chmod(0o700)
    if change in {"extra-empty", "missing-empty", "directory-mode", "root-mode"}:
        # Published revision fingerprints intentionally exclude directory metadata.
        assert upgrade.app_fingerprint(original) == upgrade.app_fingerprint(packaged)
    result = subprocess.run([sys.executable, "-ISB", upgrade.__file__, "--compare-bundles", original, packaged],
                            capture_output=True, text=True)
    if change == "none":
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode != 0 and "packaged app differs" in result.stderr
