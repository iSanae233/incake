import json
from pathlib import Path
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
