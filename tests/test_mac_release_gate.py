"""No network or native login required for release selection tests."""
import pytest

from tools import macos_release_gate as gate


def release(version):
    name = f"incake-{version}-macos-arm64.zip"
    return dict(tag_name="v"+version, draft=False, assets=[dict(
        name=name, state="uploaded", digest="sha256:"+"a"*64,
        browser_download_url=f"{gate.RELEASES}/download/v{version}/{name}")])


def test_catalog_orders_patches_and_accepts_stable():
    rows = [release("1.0.0-beta.10"), release("1.0.0-beta.2"), {"draft":True}]
    assert list(gate.history("1.0.0", lambda _:rows)) == ["1.0.0-beta.2", "1.0.0-beta.10"]
    with pytest.raises(RuntimeError):
        gate.history("1.0.0-beta.9", lambda _:rows)


@pytest.mark.parametrize("field", ["name", "state", "digest", "browser_download_url"])
def test_missing_or_redirected_asset_is_not_skipped(field):
    r = release("1.0.0")
    r["assets"][0][field] = "unexpected"
    with pytest.raises(RuntimeError):
        gate.history("1.1.0", lambda _: [r])


def test_missing_or_duplicate_history_aborts():
    r = release("1.0.0")
    for rows in ([], [r, r], [dict(r, tag_name="malformed")]):
        with pytest.raises(RuntimeError):
            gate.history("2.0.0", lambda _: rows)


def test_catalog_credentials_are_scoped_to_the_release_api(monkeypatch):
    import io
    import json
    import os

    calls = []

    class TestAPI:
        def open(self, request, timeout):
            assert "INCAKE_RELEASES_TOKEN" not in os.environ
            assert request.full_url == gate.API + "&page=1"
            assert request.get_header("Authorization") == "Bearer fixture"
            assert "Authorization" not in request.headers
            calls.append(request.full_url)
            return io.BytesIO(json.dumps([release("1.0.0")]).encode())

    monkeypatch.setenv("INCAKE_RELEASES_TOKEN", "fixture")
    monkeypatch.setattr(gate, "build_opener", lambda policy: TestAPI())
    assert list(gate.history("1.0.1")) == ["1.0.0"]
    assert len(calls) == 1
    assert gate._catalog_reader() is gate.fetch
