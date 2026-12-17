import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from core.adapters import format_protocol as wire, format_store as store
from incake_connectors import check
from tools.format_release import SyntheticRepository


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("LEDGER_DATA_HOME", str(tmp_path / "user"))
    now = [1800000000]
    monkeypatch.setattr(store, "_now", lambda: now[0])
    repo = SyntheticRepository(lambda: now[0])
    monkeypatch.setattr(store, "_SOURCE", repo.source)
    return repo, now


def select(row):
    return row["format_id"], row["revision"], row["mapping_sha256"]


def prepared(repo):
    row = repo.publish()
    store.refresh()
    return select(row)


def resign(repo, change):
    envelope = json.loads(repo.files["catalog.json"])
    change(envelope["signed"])
    message = wire.CATALOG_DOMAIN + wire.canonical(envelope["signed"])
    envelope["signature"] = repo.key.sign(message).hex()
    repo.files["catalog.json"] = wire.canonical(envelope)


def test_no_network_or_user_files_without_a_configured_root(monkeypatch, tmp_path):
    monkeypatch.setenv("LEDGER_DATA_HOME", str(tmp_path / "absent"))
    monkeypatch.setattr(store, "_SOURCE", None)
    assert store.snapshot() == store.refresh() == dict(formats=[], revision="", status="unconfigured")
    assert store.installed() == {}
    assert store.installed_revision("name", 1) is None
    assert not store.revoked("name", 1, "a"*64)
    for fn in (store.fetch, store.install, store.remove):
        with pytest.raises(store.StoreError, match="unconfigured"):
            fn("name", 1, "a"*64)
    with pytest.raises(store.StoreError, match="unconfigured"):
        store.import_bundle(b"{}")
    assert not (tmp_path / "absent").exists()


def test_browse_preview_install_update_remove_and_replay(sandbox, monkeypatch):
    repo, now = sandbox
    assert store.snapshot()["status"] == "empty"
    assert not repo.calls
    assert store.refresh()["status"] == "not_published"
    one = prepared(repo)
    first = store.snapshot()
    assert first["status"] == "ready"
    assert first["formats"][0]["installed_revision"] is None
    raw = store.fetch(*one)
    assert not store.installed() and store.installed_revision(*one[:2]) is None
    assert check.parse(raw, repo.sample(), currency_hint="CAD")["identity_evidence"] is None
    assert store.snapshot() == first
    current = store.install(*one)
    assert first["revision"] != current["revision"]
    assert store.install(*one) == current
    assert store.installed()["csv_spruce_deposit"] == (repo.entries[one[:2]]["row"], raw)
    assert repo.calls == ["catalog.json", "catalog.json", wire.package_path(repo.entries[one[:2]])]
    now[0] += 86400
    assert store.snapshot() == current
    assert repo.calls.count("catalog.json") == 2
    repo.rotate()
    two = select(repo.publish(revision=2))
    update = store.refresh()
    assert update["formats"][0]["revision"] == 2
    assert update["formats"][0]["installed_revision"] == 1
    assert update["formats"][0]["installed_mapping_sha256"] == one[2]
    assert store.installed()["csv_spruce_deposit"][1] == raw
    with pytest.raises(store.StoreError, match="stale"):
        store.install(*one)
    assert store.install(*two)["formats"][0]["installed_revision"] == 2
    with pytest.raises(store.StoreError, match="stale"):
        store.remove(*one)
    repo.online = False
    assert store.refresh()["status"] == "offline"
    assert store.installed_revision(*one[:2])[1] == raw
    assert check.parse(store.fetch(*two), repo.sample(2), currency_hint="CAD")["record_count"] == 2
    final = store.remove(*two)
    assert final == store.remove(*two)
    assert not store.installed()
    assert store.installed_revision(*two[:2])[1] == store.fetch(*two)
    assert store.installed_revision(*one[:2])[1] == raw


def test_offline_bundle_same_root_no_implicit_install(sandbox, monkeypatch):
    repo, _ = sandbox
    one = select(repo.publish())
    monkeypatch.setattr(store, "_SOURCE", store.Source(repo.source.root))
    assert store.refresh()["status"] == "not_published"
    assert store.snapshot()["status"] == "not_published"
    snap = store.import_bundle(repo.bundle())
    assert snap["formats"][0]["installed_revision"] is None
    assert not store.installed()
    store.install(*one)
    assert store.installed_revision(*one[:2]) == store.installed()["csv_spruce_deposit"]
    assert not repo.calls
    other = SyntheticRepository(repo.clock)
    other.publish()
    with pytest.raises(store.StoreError, match="signature"):
        store.import_bundle(other.bundle())
    assert store.installed_revision(*one[:2])


def test_rollback_same_sequence_fork_and_expiry_keep_last_install(sandbox):
    repo, now = sandbox
    one = prepared(repo)
    store.install(*one)
    original = repo.files["catalog.json"]
    two = select(repo.publish(revision=2, ttl=100))
    snap = store.refresh()
    later = repo.files["catalog.json"]
    repo.files["catalog.json"] = original
    with pytest.raises(store.StoreError, match="rollback"):
        store.refresh()
    repo.files["catalog.json"] = later
    resign(repo, lambda d: d.update(expires=d["expires"]+1))
    with pytest.raises(store.StoreError, match="conflict"):
        store.refresh()
    assert store.snapshot() == snap
    repo.files["catalog.json"] = later
    now[0] += 100
    for op in [store.refresh, lambda:store.fetch(*two), lambda:store.install(*two)]:
        with pytest.raises(store.StoreError, match="expired"):
            op()
    assert store.snapshot()["status"] == "expired"
    assert store.installed_revision(*one[:2]) is not None
    repo.publish(revision=3)
    assert store.refresh()["status"] == "ready"


def test_version_withdrawal_blocks_installs_without_deleting_bytes(sandbox):
    repo, _ = sandbox
    one = prepared(repo)
    raw = store.fetch(*one)
    store.install(*one)
    path = store._directory(repo.source) / wire.package_path(repo.entries[one[:2]])
    repo.publish(withdraw=True)
    info = store.refresh()["formats"][0]
    assert info["withdrawn"] and info["installed_withdrawn"]
    assert store.revoked(*one) and not store.installed()
    assert store.installed_revision(*one[:2]) is None
    for op in (store.fetch, store.install):
        with pytest.raises(store.StoreError, match="withdrawn"):
            op(*one)
    assert path.read_bytes() == raw
    two = select(repo.publish(revision=2))
    assert not store.refresh()["formats"][0]["withdrawn"]
    assert not store.revoked(*two) and store.revoked(*one)
    store.install(*two)
    assert store.installed_revision(*two[:2])
    resign(repo, lambda doc: (doc.update(sequence=8),doc["formats"][0].update(withdrawn=False)))
    with pytest.raises(store.StoreError, match="rollback"):
        store.refresh()
    assert store.revoked(*one)


def test_two_rotations_and_old_retired_key_cannot_supply_new_catalog(sandbox):
    repo, _ = sandbox
    prepared(repo)
    old = repo.key
    repo.rotate()
    repo.rotate()
    repo.publish(revision=2)
    before = store.refresh()
    repo.key = old
    resign(repo, lambda doc: doc.update(sequence=10, rotations=[]))
    with pytest.raises(store.StoreError, match="rotation"):
        store.refresh()
    assert store.snapshot() == before


@pytest.mark.parametrize("side", ["old", "new"])
def test_rotation_must_have_both_signatures(sandbox, side):
    repo, _ = sandbox
    prepared(repo)
    repo.rotate()
    repo.publish(revision=2)
    resign(repo, lambda doc:doc["rotations"][0].update({side:"00"*64}))
    with pytest.raises(store.StoreError, match="signature"):
        store.refresh()
    assert store.snapshot()["formats"][0]["revision"] == 1


@pytest.mark.parametrize("field,value,code", [
    ("sequence", True, "invalid_catalog"), ("schema", 2, "protocol"),
    ("expires", 1800000000, "expiry"), ("issued", 1800000001, "future"),
    ("formats", {}, "invalid_catalog")
])
def test_signed_invalid_headers(sandbox, field, value, code):
    repo, _ = sandbox
    repo.publish()
    resign(repo, lambda doc:doc.update({field:value}))
    with pytest.raises(store.StoreError, match=code):
        store.refresh()
    assert store.snapshot()["status"] == "empty"


@pytest.mark.parametrize("overrides", [
    {"status":"candidate"}, {"holder_verified":False}, {"distribution_reviewed":0},
    {"posting_verified":False}, {"format_id":"harbor-card"}, {"format_id":"../PRIVATE"},
    {"product":"broker"}, {"region":"ZZ"}, {"mapping_sha256":"xyz"}, {"revision":False},
    {"custom_command":"PRIVATE"}, {"aliases":[{}]}
])
def test_metadata_does_not_authorize_unreviewed_packages(sandbox, overrides):
    repo, _ = sandbox
    repo.publish()
    resign(repo, lambda doc:doc["formats"][0]["row"].update(overrides))
    with pytest.raises(store.StoreError) as err:
        store.refresh()
    assert "PRIVATE" not in str(err.value)
    assert store.installed() == {}


def test_mixed_protocol_offline_bundle_preserves_both_readers(sandbox, monkeypatch):
    repo, _ = sandbox
    simple = select(repo.publish())
    timed = select(repo.publish(format_id="timed", date_style="YMD_HMS"))
    assert [repo.entries[k[:2]]["protocol"] for k in (simple, timed)] == [1, 2]
    payload = repo.bundle()
    monkeypatch.setattr(store, "_SOURCE", store.Source(repo.source.root))
    assert all(row["compatible"] for row in store.import_bundle(payload)["formats"])
    for key in (simple, timed):
        store.install(*key)
    assert store.installed_revision(*simple[:2])
    raw = store.installed_revision(*timed[:2])[1]
    rows = b"Date,Description,Amount\n2026-12-31 23:59:59,Tea,-3.00\n"
    assert check.parse(raw, rows, currency_hint="CAD")["transactions"][0]["booking_date"] == "2026-12-31"
    assert not repo.calls


def test_extended_dates_cannot_be_advertised_as_legacy(sandbox):
    repo, _ = sandbox
    before = prepared(repo)
    store.install(*before)
    bad = select(repo.publish(revision=2, protocol=1, date_style="D_MON_Y"))
    store.refresh()
    with pytest.raises(store.StoreError, match="incompatible"):
        store.install(*bad)
    assert store.installed_revision(*before[:2])
    assert store.snapshot()["formats"][0]["installed_revision"] == 1


def test_incompatible_current_version_does_not_replace_installed_format(sandbox):
    repo, _ = sandbox
    before = prepared(repo)
    store.install(*before)
    unsupported = select(repo.publish(revision=2, protocol=3))
    assert not store.refresh()["formats"][0]["compatible"]
    with pytest.raises(store.StoreError, match="incompatible"):
        store.install(*unsupported)
    assert store.installed_revision(*before[:2]) and len(repo.calls) == 3


@pytest.mark.parametrize("change,code", [
    (lambda raw:raw[:-1], "length"),
    (lambda raw:b"x"+raw[1:], "digest"),
    (lambda raw:raw+b"x", "size")
])
def test_failed_package_check_preserves_an_older_install(sandbox, change, code):
    repo, _ = sandbox
    one = prepared(repo)
    store.install(*one)
    two = select(repo.publish(revision=2))
    before = store.refresh()
    target = wire.package_path(repo.entries[two[:2]])
    repo.files[target] = change(repo.files[target])
    with pytest.raises(store.StoreError, match=code):
        store.install(*two)
    assert store.snapshot() == before
    assert store.installed_revision(*one[:2]) and not store.installed_revision(*two[:2])


def test_unsafe_payload_rejected_even_if_corresponding_metadata_is_signed(sandbox):
    repo, _ = sandbox
    row = repo.publish()
    item = repo.entries[row["format_id"],1]
    raw = wire.canonical({**json.loads(repo.files[wire.package_path(item)]), "script": "PRIVATE"})
    def alter(doc):
        entry = doc["formats"][0]
        entry["length"] = len(raw)
        entry["row"]["mapping_sha256"] = wire.digest(raw)
        repo.files[wire.package_path(entry)] = raw
    resign(repo, alter)
    result = store.refresh()["formats"][0]
    with pytest.raises(store.StoreError, match="invalid_mapping"):
        store.install(*select(result))
    assert not store.installed()


def test_user_directories_are_independent_and_no_selection_is_sent(sandbox, monkeypatch, tmp_path):
    repo, _ = sandbox
    one = prepared(repo)
    store.install(*one)
    calls = repo.calls.copy()
    with monkeypatch.context() as change:
        change.setenv("LEDGER_ROOT", str(tmp_path / "PRIVATE"))
        assert store.installed_revision(*one[:2])
        store.install(*one)
        change.setenv("LEDGER_DATA_HOME", str(tmp_path / "different"))
        assert not store.installed()
    assert repo.calls == calls and len(calls) == 2
    assert store.installed_revision(*one[:2])
    assert not (tmp_path / "PRIVATE").exists()


def test_interrupt_new_install_and_retry(sandbox, monkeypatch):
    repo, _ = sandbox
    first = prepared(repo)
    store.install(*first)
    second = select(repo.publish(revision=2))
    prior = store.refresh()
    original = store.replace_bytes
    def interrupted(path, data, **options):
        if path.name == "state.json":
            raise OSError()
        return original(path, data, **options)
    with monkeypatch.context() as change:
        change.setattr(store, "replace_bytes", interrupted)
        with pytest.raises(store.StoreError, match="storage"):
            store.install(*second)
    assert store.snapshot() == prior
    assert store.installed_revision(*first[:2]) and store.installed_revision(*second[:2]) is None
    repo.online = False
    store.install(*second)
    assert store.installed_revision(*second[:2])


def test_lost_return_after_replace_checks_published_file(sandbox, monkeypatch):
    repo, _ = sandbox
    row = prepared(repo)
    original = store.replace_bytes
    def lost(path, data, **options):
        original(path, data, **options)
        raise OSError()
    monkeypatch.setattr(store, "replace_bytes", lost)
    assert store.install(*row) == store.install(*row)
    assert store.installed_revision(*row[:2])


def test_concurrent_refresh_during_fetch_cannot_install_a_revoked_item(sandbox, monkeypatch):
    repo, _ = sandbox
    row = prepared(repo)
    def swap(path, limit):
        data = repo.read(path, limit)
        if path != "catalog.json":
            repo.publish(withdraw=True)
            store.refresh()
        return data
    monkeypatch.setattr(store, "_SOURCE", store.Source(repo.source.root, swap))
    with pytest.raises(store.StoreError, match="withdrawn"):
        store.install(*row)
    assert store.revoked(*row) and not store.installed()


def test_parallel_clients_preserve_both_activations(sandbox):
    repo, _ = sandbox
    deposit = select(repo.publish())
    card = select(repo.publish(format_id="spruce-card", product="credit_card"))
    store.refresh()
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(store.install, *key) for key in [deposit,card]*4]
        for f in futures:
            f.result()
    assert set(store.installed()) == {"csv_spruce_deposit", "csv_spruce_card"}
    assert store.snapshot()["revision"] == store.install(*card)["revision"]


def test_corrupt_object_isolated_and_repaired(sandbox):
    repo, _ = sandbox
    deposit = select(repo.publish())
    card = select(repo.publish(format_id="spruce-card", product="credit_card"))
    store.import_bundle(repo.bundle())
    for key in (deposit,card):
        store.install(*key)
    path = store._directory(repo.source) / wire.package_path(repo.entries[deposit[:2]])
    path.write_bytes(b"bad")
    assert set(store.installed()) == {"csv_spruce_card"}
    store.install(*deposit)
    assert len(store.installed()) == 2


def test_unsafe_cache_links_fail_closed(sandbox, tmp_path):
    repo, _ = sandbox
    row = prepared(repo)
    outside = tmp_path / "unrelated"
    outside.mkdir()
    parent = store._directory(repo.source) / "formats"
    try:
        parent.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Directory links unavailable")
    with pytest.raises(store.StoreError, match="unsafe_path"):
        store.install(*row)
    assert not list(outside.iterdir())


def test_damaged_state_does_not_reset_trust_or_undo_withdrawal(sandbox):
    repo, _ = sandbox
    key = prepared(repo)
    store.install(*key)
    repo.publish(withdraw=True)
    store.refresh()
    path = store._directory(repo.source) / "state.json"
    path.write_bytes(b"{}")
    assert store.snapshot()["status"] == "invalid"
    assert not store.installed()
    with pytest.raises(store.StoreError, match="invalid_state"):
        store.install(*key)
    with pytest.raises(store.StoreError, match="invalid_state"):
        store.refresh()


def test_restart_after_process_exit_between_object_and_activation(sandbox, tmp_path):
    import os
    from pathlib import Path
    import subprocess
    import sys
    repo, now = sandbox
    active = prepared(repo)
    store.install(*active)
    newer = select(repo.publish(revision=2))
    store.refresh()
    origin = tmp_path / "feed"
    origin.mkdir()
    target = origin / wire.package_path(repo.entries[newer[:2]])
    target.parent.mkdir(parents=True)
    target.write_bytes(repo.files[wire.package_path(repo.entries[newer[:2]])])
    program = """
import os, sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from core.adapters import format_store as store
folder=Path(sys.argv[2])
store._SOURCE=store.Source(bytes.fromhex(sys.argv[3]),lambda p,n: (folder/p).read_bytes())
store._now=lambda: int(sys.argv[4])
real=store.replace_bytes
def interrupt(path, data, **opts):
    if path.name=="state.json":
        os._exit(87)
    real(path,data,**opts)
store.replace_bytes=interrupt
store.install(sys.argv[5],int(sys.argv[6]),sys.argv[7])
"""
    command = [sys.executable, "-IB", "-c", program, str(Path(__file__).resolve().parents[1]),
               str(origin), repo.source.root.hex(), str(now[0]), *map(str,newer)]
    assert subprocess.run(command, env={**os.environ, "LEDGER_DATA_HOME":str(tmp_path/"user")}).returncode == 87
    assert store.installed()["csv_spruce_deposit"][0]["revision"] == 1
    assert not store.installed_revision(*newer[:2])
    repo.online = False
    assert store.install(*newer)["formats"][0]["installed_revision"] == 2


def test_https_catalog_and_content_only(sandbox, monkeypatch):
    repo, _ = sandbox
    calls = []
    prefix = "/publisher/project/catalog/v1/"
    responses = [404, 302, 200, 200]
    class Connection:
        def __init__(self, host, port, timeout, context):
            assert context.check_hostname and context.verify_mode == 2
            assert host == "raw.githubusercontent.com" and not port and timeout > 0

        def request(self, method, url, headers):
            assert method == "GET" and headers == {"Accept":"application/json"}
            assert url.startswith(prefix)
            self.path = url.removeprefix(prefix)
            calls.append(self.path)

        def getresponse(self):
            self.status = responses.pop(0)
            self.data = repo.files.get(self.path, b"")
            self.length = len(self.data)
            return self

        def read(self, size):
            return self.data[:size]

        def close(self):
            pass

    monkeypatch.setattr(store.http.client, "HTTPSConnection", Connection)
    monkeypatch.setattr(store,"_SOURCE",store.https_source(repo.source.root,
                       "https://raw.githubusercontent.com"+prefix))
    assert store.refresh()["status"] == "not_published"
    assert store.refresh()["status"] == "offline"
    row = select(repo.publish())
    store.refresh()
    store.install(*row)
    assert calls == ["catalog.json"] * 3 + [wire.package_path(repo.entries[row[:2]])]
    for bad in ("http://example.invalid/", "https://example.invalid/?query=test", "https://user@example.invalid/"):
        with pytest.raises(store.StoreError, match="unconfigured"):
            store.https_source(repo.source.root, bad)


def test_rollback_of_signed_history_and_revision_substitution(sandbox):
    repo, _ = sandbox
    prepared(repo)
    repo.publish(revision=2)
    saved = store.refresh()
    baseline = repo.files["catalog.json"]
    for change, code in [
        (lambda doc:doc["formats"].pop(0), "rollback"),
        (lambda doc:doc["formats"][0]["row"].update(mapping_sha256="1"*64), "conflict"),
        (lambda doc:doc["formats"].extend(doc["formats"][:1]), "conflict"),
        (lambda doc:doc["formats"][1]["row"].update(product="credit_card"), "conflict")
    ]:
        repo.files["catalog.json"] = baseline
        resign(repo, lambda doc:(doc.update(sequence=3),change(doc)))
        with pytest.raises(store.StoreError, match=code):
            store.refresh()
        assert store.snapshot()==saved


def test_unsigned_tampering_and_duplicate_keys(sandbox):
    repo, _ = sandbox
    prepared(repo)
    wire_data = repo.files["catalog.json"]
    for data, code in [(wire_data.replace(b'"sequence":1', b'"sequence":2'),"signature"),
                       (wire_data.replace(b'"sequence":1', b'"sequence":1,"sequence":1'),"invalid_json"),
                       (b"{"*10, "invalid_json")]:
        repo.files["catalog.json"] = data
        with pytest.raises(store.StoreError, match=code):
            store.refresh()
        assert store.snapshot()["status"] == "ready"


def test_expired_during_offline_import_never_switches_catalog(sandbox, monkeypatch):
    repo, now = sandbox
    original = prepared(repo)
    before = store.install(*original)
    repo.publish(revision=2, ttl=10)
    data = repo.bundle()
    write = store._write
    def delayed(path, raw):
        write(path, raw)
        if path.name != "state.json":
            now[0] += 10
    monkeypatch.setattr(store, "_write", delayed)
    with pytest.raises(store.StoreError, match="expired"):
        store.import_bundle(data)
    assert store.snapshot() == before
    assert store.installed_revision(*original[:2])


def test_rejected_first_install_does_not_change_the_active_set(sandbox, monkeypatch):
    repo, _ = sandbox
    key = prepared(repo)
    before = store.snapshot()
    def fail(path, data, **kwargs):
        raise OSError()
    monkeypatch.setattr(store, "replace_bytes", fail)
    with pytest.raises(store.StoreError, match="storage"):
        store.install(*key)
    assert store.snapshot() == before
    assert not store.installed() and store.installed_revision(*key[:2]) is None


def test_legacy_and_full_artifacts_share_one_signed_history(sandbox, tmp_path, monkeypatch):
    from tools import format_release
    import json
    repo, now = sandbox
    old = select(repo.publish(format_id='legacy-bank'))
    new = select(repo.publish(format_id='timestamp-bank', date_style='YMD_HMS'))
    out = tmp_path / 'candidate'
    format_release.export(out, repo.files['catalog.json'], repo.packages(), root=repo.source.root, now=now[0])
    legacy, full = [(out/name).read_bytes() for name in ('offline.json', 'offline-full.json')]
    assert json.loads(legacy)['catalog'] == json.loads(full)['catalog']
    with monkeypatch.context() as ctx:
        ctx.setattr(wire, 'SUPPORTED_PROTOCOLS', (1,))
        store.import_bundle(legacy)
        store.install(*old)
        with pytest.raises(wire.StoreError, match='incompatible'):
            store.import_bundle(full)
        assert store.installed_revision(*old[:2])
    repo.online = False
    store.import_bundle(full)
    store.install(*new)
    assert store.installed_revision(*new[:2])
