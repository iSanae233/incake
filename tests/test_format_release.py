import base64
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from core.adapters import format_protocol as wire, format_store as store
from incake_connectors import check
from tools import format_release as release


def seed(path):
    key = Ed25519PrivateKey.generate()
    with path.open("xb") as stream:
        os.chmod(path, 0o600)
        stream.write(key.private_bytes_raw())
    return release.public(key)


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")


def reviewed(root, revision=1, *, revoked=None, empty=False):
    root.mkdir()
    entries, catalog, notes = [], [], {}
    if not empty:
        slug = "alder-test"
        mapping = dict(id=slug, product="deposit", encoding="utf-8", revision=revision,
                       date="YMD", delimiter=",", decimal=".",
                       columns=dict(booking_date="Day",description="Note",delta="Value"))
        raw = wire.canonical(mapping)
        pin = dict(revision=revision, mapping_sha256=sha256(raw).hexdigest())
        folder = root / "connectors" / slug
        samples = folder / "fixtures"
        samples.mkdir(parents=True)
        (folder / "mapping.json").write_bytes(raw)
        name = dict(name="测试格式", name_en="Example export")
        save(folder / "manifest.json",name)
        (samples / "sample.csv").write_bytes(b"Day,Note,Value\n2026-02-01,Paper,-3.00\n")
        save(samples / "expected.json", dict(schema_version="1.0-draft.1", source_ref="source-1",
             identity_evidence=None,currency="EUR",record_count=1,
             transactions=[dict(row=2,booking_date="2026-02-01",description="Paper",
                                account_delta="-3.00",native_id=None)],
             coverage=dict(declared=[],observed=dict(start="2026-02-01",end="2026-02-01"))))
        catalog.append(dict(id=slug, **pin, **name))
        entries.append(dict(institution_id="alder",region="CA",name="合成桤木银行",name_en="Test Alder",
                         aliases=["Alder"],product="deposit",format_id=slug,
                         export_name=name["name"],export_name_en=name["name_en"],status="active",
                         holder_verified=True,posting_verified=True,distribution_reviewed=True,**pin))
        notes[slug]=dict(changes="测试修订",guide="CSV 示例")
    save(root / "catalog.json",dict(version=1,formats=catalog))
    save(root / "institutions.json",dict(version=1,formats=entries))
    save(root / "publication.json",dict(version=1,formats=notes,withdraw=revoked or []))
    return entries


def build(root, key, output, **changes):
    return release.build_site(root, output, key_file=key, **changes)


def test_rehearsal_and_offline_replacement_use_no_network(tmp_path, monkeypatch):
    monkeypatch.setenv("LEDGER_DATA_HOME", str(tmp_path/"user"))
    folder = tmp_path/"rehearsal"
    tool = Path(release.__file__)
    result = subprocess.run([sys.executable,"-IB",str(tool),"--rehearse",str(folder)],
                            capture_output=True,check=True)
    root = bytes.fromhex(result.stdout.decode().strip())
    monkeypatch.setattr(store,"_SOURCE",store.Source(root))
    snapshot = store.import_bundle((folder/"offline.json").read_bytes())
    row, = snapshot["formats"]
    assert row["revision"] == 2 and not store.installed()
    key = row["format_id"],2,row["mapping_sha256"]
    raw = store.fetch(*key)
    assert check.parse(raw, release.SyntheticRepository.sample(2),currency_hint="CAD")["record_count"] == 2
    assert len(list(folder.rglob("*.json"))) == 3
    store.install(*key)
    assert store.installed_revision(*key[:2])[1] == raw


def test_cli_review_sign_refresh_fetch_without_exposing_key_or_fixture(tmp_path,monkeypatch):
    monkeypatch.setenv("LEDGER_DATA_HOME",str(tmp_path/"user"))
    path, out, key = tmp_path/"reviewed", tmp_path/"v1", tmp_path/"temporary.seed"
    root = seed(key)
    descriptor, = reviewed(path)
    args = [sys.executable,"-IB",str(Path(release.__file__)),"--reviewed",str(path),
            "--key-file",str(key),"--output",str(out)]
    cmd = subprocess.run(args, capture_output=True,check=True)
    summary=json.loads(cmd.stdout)
    assert summary["sequence"]==summary["formats"]==1
    assert summary["catalog_sha256"]==wire.digest((out/"catalog.json").read_bytes())
    assert not cmd.stderr
    files={p.relative_to(out).as_posix():p.read_bytes() for p in out.rglob("*") if p.is_file()}
    target=f'formats/alder-test/1/{descriptor["mapping_sha256"]}.json'
    assert set(files)=={"catalog.json","offline.json",target}
    private=key.read_bytes()
    for content in [*files.values(),cmd.stdout]:
        assert not any(token in content for token in [private, private.hex().encode(),base64.b64encode(private),
                                                      b"Paper",str(tmp_path).encode()])
    monkeypatch.setattr(store,"_SOURCE",store.Source(root,lambda path,limit:files[path]))
    assert store.refresh()["formats"][0]["revision"]==1
    store.install("alder-test",1,descriptor["mapping_sha256"])
    assert store.installed()["csv_alder_test"]==(descriptor,files[target])
    again=subprocess.run(args,capture_output=True)
    assert again.returncode == 2 and again.stderr.strip()==b"output_exists"


def test_publish_rotate_and_revoke_prior_version(tmp_path,monkeypatch):
    monkeypatch.setenv("LEDGER_DATA_HOME",str(tmp_path/"user"))
    old, new = tmp_path/"old",tmp_path/"new"
    root=seed(old)
    seed(new)
    path=tmp_path/"reviewed"
    first, = reviewed(path)
    v1,v2,v3=tmp_path/"r1",tmp_path/"r2",tmp_path/"r3"
    build(path,old,v1)
    monkeypatch.setattr(store,"_SOURCE",store.Source(root))
    store.import_bundle((v1/"offline.json").read_bytes())
    identity="alder-test",1,first["mapping_sha256"]
    store.install(*identity)
    path=tmp_path/"second"
    reviewed(path,2,revoked=[dict(format_id=identity[0], revision=identity[1], mapping_sha256=identity[2])])
    build(path,new,v2,previous=v1,previous_key_file=old,root_public_key=root.hex())
    updated=store.import_bundle((v2/"offline.json").read_bytes())
    assert updated["formats"][0]["revision"]==2 and store.revoked(*identity)
    assert not store.installed()
    build(path,new,v3,previous=v2,root_public_key=root.hex())
    store.import_bundle((v3/"offline.json").read_bytes())
    with pytest.raises(store.StoreError,match="rollback"):
        store.import_bundle((v2/"offline.json").read_bytes())


@pytest.mark.parametrize("bad",["unreviewed","sample","identity","script","demo","undeclared"])
def test_bad_inputs_never_publish_any_outputs(tmp_path,bad):
    folder,key,out=tmp_path/"reviewed",tmp_path/"temporary",tmp_path/"out"
    seed(key)
    reviewed(folder)
    rows=json.loads((folder/"institutions.json").read_bytes())
    row=rows["formats"][0]
    if bad=="unreviewed":
        row["distribution_reviewed"]=False
    elif bad=="demo":
        row["status"]="example"
    elif bad=="identity":
        row["mapping_sha256"]="0"*64
    elif bad=="sample":
        (folder/"connectors/alder-test/fixtures/sample.csv").write_bytes(b"PRIVATE")
    elif bad=="script":
        (folder/"connectors/alder-test/extra.py").write_text('raise Exception("PRIVATE")')
    else:
        save(folder/"publication.json",dict(version=1,formats={},withdraw=[]))
    save(folder/"institutions.json",rows)
    with pytest.raises(store.StoreError) as ex:
        build(folder,key,out)
    assert not out.exists() and "PRIVATE" not in str(ex.value)


def test_valid_empty_release_is_distinct_from_not_published(tmp_path,monkeypatch):
    monkeypatch.setenv("LEDGER_DATA_HOME",str(tmp_path/"user"))
    folder,key,out=tmp_path/"reviewed",tmp_path/"temporary",tmp_path/"out"
    root=seed(key)
    reviewed(folder,empty=True)
    build(folder,key,out)
    monkeypatch.setattr(store,"_SOURCE",store.Source(root,lambda path,limit:(out/path).read_bytes()))
    status=store.refresh()
    assert status["status"]=="ready" and not status["formats"] and status["revision"]


def test_protected_seed_location_and_permissions(tmp_path):
    folder,key,out=tmp_path/"reviewed",tmp_path/"temporary",tmp_path/"out"
    reviewed(folder)
    seed(folder/"PRIVATE")
    with pytest.raises(store.StoreError, match="key_location"):
        build(folder,folder/"PRIVATE",out)
    key.write_bytes(b"PRIVATE")
    with pytest.raises(store.StoreError, match="key_file"):
        build(folder,key,out)
    if os.name=="posix":
        key.unlink()
        seed(key)
        key.chmod(0o644)
        with pytest.raises(store.StoreError, match="key_permissions"):
            build(folder,key,out)
    assert not out.exists()


def test_invalid_bundle_does_not_replace_cache(tmp_path,monkeypatch):
    monkeypatch.setenv("LEDGER_DATA_HOME",str(tmp_path/"user"))
    repo=release.SyntheticRepository()
    monkeypatch.setattr(store,"_SOURCE",repo.source)
    repo.publish()
    first=store.refresh()
    repo.publish(revision=2)
    payload=json.loads(repo.bundle())
    location=next(iter(payload["packages"]))
    for files in [{"../test":"AA=="},{location:"not_base64"},{location:"AAAA"}]:
        with pytest.raises(store.StoreError):
            store.import_bundle(wire.canonical({**payload,"packages":files}))
        assert store.snapshot()==first


def test_static_update_keeps_prior_objects_and_rejects_reuse_of_revision(tmp_path):
    key = tmp_path/"temporary"
    root = seed(key)
    first, second = tmp_path/"v1", tmp_path/"v2"
    source = tmp_path/"source"
    reviewed(source)
    build(source,key,first)
    path, = (first/"formats").rglob("*.json")
    source = tmp_path/"next"
    reviewed(source,2)
    build(source,key,second,previous=first)
    assert (second/path.relative_to(first)).read_bytes()==path.read_bytes()
    assert len(json.loads((second/"offline.json").read_bytes())["packages"])==1
    plan = json.loads((source/"publication.json").read_bytes())
    plan["formats"]["alder-test"]["guide"]="Changed metadata"
    save(source/"publication.json", plan)
    with pytest.raises(store.StoreError,match="conflict"):
        build(source,key,tmp_path/"bad",previous=second)
    assert not (tmp_path/"bad").exists()
    assert wire.verify_catalog((second/"catalog.json").read_bytes(),root).signed["sequence"]==2
