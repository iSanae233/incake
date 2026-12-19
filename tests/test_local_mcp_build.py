"""Exercise the offline builder with synthetic SDK trees; never launch the app."""
from pathlib import Path
import runpy
import sys
import zipfile

import pytest


PACKAGING = Path(__file__).resolve().parents[1] / "packaging"
BUILDER = PACKAGING / "build_local_mcp.py"
builder = runpy.run_path(str(BUILDER))
VERSION = "20260101-12345678"
INFO = "mcp-1.30.0.dist-info"


def write(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def sdk(tmp_path):
    source = tmp_path / "synthetic-sdk"
    write(source, f"{INFO}/METADATA", "Name: mcp\nVersion: 1.30.0\nLicense-Expression: MIT\n")
    write(source, "mcp/__init__.py", "raise AssertionError('do not import the SDK')\n")
    return source


def test_offline_cli_preserves_launch_layout_licenses_and_manifest(sdk, tmp_path, monkeypatch):
    write(sdk, f"{INFO}/licenses/LICENSE", "synthetic notice")
    write(sdk, "safe-1.dist-info/METADATA", 'Name: safe\nRequires-Dist: fava; extra == "unused"\n')
    write(sdk, "safe/beangulp.py", "# package-local adapter")
    skipped = ("bin/mcp", ".lock", "mcp/__pycache__/module.pyc", "stale.pyc", f"{INFO}/direct_url.json")
    for name in skipped:
        write(sdk, name, "not shipped")
    output = tmp_path / "companion.zip"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", [str(BUILDER), "--sdk-dir", sdk.name, "--version", VERSION,
                                      "--output", output.name])
    runpy.run_path(str(BUILDER), run_name="__main__")
    with zipfile.ZipFile(output) as archive:
        archive.extractall(tmp_path)
    bundle = tmp_path / "LedgerMCP"
    manifest = runpy.run_path(str(PACKAGING / "install_local_mcp.py"))["validate"](bundle)
    assert manifest["version"] == VERSION
    assert (bundle / "install.py").read_bytes() == (PACKAGING / "install_local_mcp.py").read_bytes()
    assert not (bundle / "server").exists()
    assert manifest["format"] == 2
    assert manifest["sdk"] == "1.30.0"
    assert (bundle / "install.sh").is_file()
    assert (bundle / "LICENSE").is_file()
    assert (bundle / "sdk/mcp/__init__.py").is_file()
    assert (bundle / "sdk/safe/beangulp.py").is_file()
    assert (bundle / f"sdk/{INFO}/licenses/LICENSE").read_text() == "synthetic notice"
    for name in skipped:
        assert (sdk / name).is_file() and not (bundle / "sdk" / name).exists()


@pytest.mark.parametrize("name", ["BeanCount", "BeanGulp", "beanprice", "beanquery", "Fava", "PyMuPDF",
                                  "PyMuPDFb", "fitz", "tariochbctools", "camelot", "Camelot_Py"])
def test_rejects_legacy_modules_without_metadata(sdk, tmp_path, name):
    write(sdk, f"{name}/__init__.py", "# synthetic")
    with pytest.raises(ValueError, match="遗留依赖"):
        builder["copy_sdk"](sdk, tmp_path / "out")


@pytest.mark.parametrize(("name", "data", "error"), [
    ("fitz.cpython-312-darwin.so", "synthetic", "遗留依赖"),
    ("Fava-1.dist-info/METADATA", "Name: other\n", "遗留依赖"),
    ("alias-1.dist-info/METADATA", "Name: Camelot.Py\n", "installed camelot-py"),
    ("other.egg-info/PKG-INFO", "Name: other\nRequires-Dist: PyMuPDF[extra]>=1\n", "Requires-Dist pymupdf"),
    ("other.egg-info", "Name: other\nLicense-Expression: AGPL-3.0-only\n", "GPL/AGPL"),
    ("other-1.dist-info/METADATA", "Name: other\nLicense: GPLv3\n", "GPL/AGPL"),
    ("broken-1.dist-info/WHEEL", "synthetic", "missing or linked metadata"),
    ("nested/old-1.dist-info/METADATA", "Name: old\n", "未检查的分发包"),
    ("alias-1.DIST-INFO/METADATA", "Name: beancount\n", "未检查的分发包"),
    ("cache/old-1-py3-none-any.whl", "synthetic", "未检查的分发包"),
    ("old.egg/EGG-INFO/PKG-INFO", "Name: beancount\n", "未检查的分发包"),
])
def test_dirty_sdk_never_produces_zip(sdk, tmp_path, name, data, error):
    write(sdk, name, data)
    output = tmp_path / "rejected.zip"
    with pytest.raises(ValueError, match=error):
        builder["build"](output, sdk, VERSION)
    assert not output.exists()


def test_rejects_wrong_sdk_version(sdk, tmp_path):
    (sdk / INFO).rename(sdk / "mcp-1.29.0.dist-info")
    with pytest.raises(ValueError, match="版本"):
        builder["copy_sdk"](sdk, tmp_path / "out")


def test_requires_pinned_metadata_file(sdk, tmp_path):
    (sdk / INFO / "METADATA").unlink()
    write(sdk, "other-1.dist-info/METADATA", "Name: other\n")
    with pytest.raises(ValueError, match="missing or linked metadata"):
        builder["copy_sdk"](sdk, tmp_path / "out")


def test_does_not_follow_linked_payload(sdk, tmp_path):
    sibling = write(tmp_path, "other/fixture.py", "# synthetic")
    try:
        (sdk / "mcp/linked.py").symlink_to(sibling)
    except OSError:
        pytest.skip("test symlinks unavailable")
    with pytest.raises(ValueError, match="链接"):
        builder["copy_sdk"](sdk, tmp_path / "out")
