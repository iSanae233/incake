import json
from pathlib import Path
import subprocess
from zipfile import ZipFile

import pytest

from tools import check_desktop_release as pair


def test_versioned_sibling_and_release_scope(tmp_path):
    base = tmp_path / "incake-1.2.3-macos-arm64.zip"
    assert pair.pair_path(base, "1.2.3").name == "incake-1.2.3-mcp-macos-arm64.zip"
    with pytest.raises(RuntimeError, match="desktop archive"):
        pair.check_archives("1.2.4", base)


@pytest.mark.parametrize("extra", ["LedgerMCP/../escape", "/LedgerMCP/sdk/a", "foreign/setup", "LedgerMCP/SDK/NAME"])
def test_reject_external_and_aliased_paths(tmp_path, extra):
    p = pair.pair_path(tmp_path/"app", "1.2.3")
    with ZipFile(p,"w") as z:
        z.writestr("LedgerMCP/sdk/name","data")
        z.writestr(extra,"data")
    with pytest.raises(RuntimeError, match="member"):
        pair.unpack_pair(p,"1.2.3",tmp_path)
    assert not (tmp_path/"LedgerMCP").exists()


@pytest.mark.parametrize("version,sdk,reason", [("1.2.2", pair.SDK_VERSION, "version"),
                          ("1.2.3","unverified","version"),("1.2.3",pair.SDK_VERSION,"audited")])
def test_wrong_sdk_or_package_rejected(tmp_path, version, sdk, reason):
    p = pair.pair_path(tmp_path/"app","1.2.3")
    with ZipFile(p,"w") as z:
        z.writestr("LedgerMCP/manifest.json",json.dumps(dict(version=version,sdk=sdk,format=2,sha256={})))
    with pytest.raises(RuntimeError, match=reason):
        pair.unpack_pair(p,"1.2.3",tmp_path)


def test_mcp_never_shadowed_by_standalone_server(tmp_path,monkeypatch):
    monkeypatch.setattr(pair, "SDK_TREE", pair.content_digest({}))
    p = pair.pair_path(tmp_path/"app","1.2.3")
    with ZipFile(p,"w") as z:
        z.writestr("LedgerMCP/server/mcp_backend.py", "bad")
        z.writestr("LedgerMCP/manifest.json", json.dumps(dict(version="1.2.3",sdk=pair.SDK_VERSION,
                    format=2,sha256={"server/mcp_backend.py":"bad"})))
    with pytest.raises(RuntimeError,match="only the audited"):
        pair.unpack_pair(p,"1.2.3",tmp_path)


@pytest.mark.parametrize("source", ["packaging/build_macos_dev.sh", ".github/workflows/verify.yml"])
def test_lipo_input_precedes_verify_arch(source):
    # Xcode 16.4 treats every argument after -verify_arch as an architecture.
    lines = (pair.ROOT / source).read_text().splitlines()
    command, = (line.strip() for line in lines if line.strip().startswith("lipo "))
    probe = """
    binary="incake Development.app/Contents/MacOS/CSVBroker"
    lipo() {
        [[ $# == 3 && $1 == "$binary" && $2 == -verify_arch && $3 == arm64 ]]
    }
    """
    subprocess.run(["bash", "-c", probe + command], check=True)


def test_mcp_native_checks_keep_binary_path_intact(tmp_path, monkeypatch):
    sdk = tmp_path / "Sample SDK"
    sdk.mkdir()
    binary = sdk / "extension.so"
    binary.touch()
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: calls.append((args, kw["check"])))
    pair.check_native_extensions(sdk)
    assert calls == [
        (["/usr/bin/lipo", binary, "-verify_arch", "arm64"], True),
        (["/usr/bin/codesign", "--verify", "--strict", binary], True),
    ]


@pytest.mark.parametrize("check", [True, False])
def test_matching_sdk_cannot_override_a_mismatched_desktop_version(tmp_path, monkeypatch, check):
    from types import SimpleNamespace
    from core.composition import desktop_upgrade

    monkeypatch.syspath_prepend(str(pair.ROOT / "packaging"))
    import install_local_mcp as bridge

    res = tmp_path / "incake.app/Contents/Resources"
    res.mkdir(parents=True)
    bundle = tmp_path / "releases/1.0.0"
    bundle.mkdir(parents=True)
    (bundle / "manifest.json").write_text("{}")
    conf = dict(version="1.0.1", data_home=str(tmp_path / "data"))
    contract = dict(version=conf["version"], sdk=bridge.SDK, abi="cpython-312", format=2)
    (res / "mcp-compatibility.json").write_text(json.dumps(contract))
    binding = dict(format=2, version=bundle.name, manifest=bridge.digest(bundle / "manifest.json"),
                   identifier="fixture", installation=str(res / "installation.json"),
                   runtime=str(res / bridge.RUNTIME), data_home=conf["data_home"])
    (tmp_path / "active.json").write_text(json.dumps(binding))
    monkeypatch.setattr(bridge, "app_info", lambda app: (res, conf, "fixture"))
    monkeypatch.setattr(bridge, "validate", lambda path: {"version": bundle.name})
    monkeypatch.setattr(bridge, "sys", SimpleNamespace(executable=binding["runtime"], path=[],
                                                      implementation=SimpleNamespace(cache_tag="cpython-312")))
    monkeypatch.setattr(desktop_upgrade, "prepare", lambda *a, **kw: pytest.fail("opened data"))
    with pytest.raises(ValueError, match="matching MCP package"):
        bridge.start(bundle, "read", check)


def test_standalone_rejects_data_inside_system_app_before_assembly(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(pair.ROOT / "packaging"))
    import build_macos

    monkeypatch.setattr(build_macos, "candidate_home", lambda path: Path("/Applications/incake.app/data"))
    monkeypatch.setattr(build_macos, "assemble", lambda *a, **kw: pytest.fail("started assembly"))
    output = tmp_path / "candidate/incake.app"
    with pytest.raises(ValueError, match="数据位置无效"):
        build_macos.build_standalone(output, tmp_path / "runtime", "~/data", "1.0.0", "fixture")
    assert not output.parent.exists()
