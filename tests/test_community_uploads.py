"""Account-specific community CSV uploads. All identities and records are invented."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pytest

import yaml

from core import account_identity, uploads
from core.adapters.root_lock import locked_workspace
from core.adapters.upload_files import upload_receipts
from core.application import channel_catalogue as channels, statement_sources
from core.statement_ownership import inspect_month
from community_fixtures import synthetic_institutions

pytestmark = pytest.mark.usefixtures("synthetic_institutions")


MONTH = "2026-01"
PROVIDER = "csv_north_demo"
BANK = "Assets:Test:Deposit"
SECOND = "Assets:Test:Reserve"
CSV = (Path(__file__).parents[1] / "incake_connectors/connectors/north-demo/fixtures/sample.csv").read_bytes()


def book(root, *, multiple=False):
    root.mkdir(exist_ok=True)
    (root / 'config').mkdir()
    names = [BANK, SECOND] if multiple else [BANK]
    (root / 'accounts.bean').write_text("".join(
        f'2025-01-01 open {account} USD\n  cn_l1: "银行存款"\n  cn_l2: "合成存款"\n'
        for account in names), encoding='utf-8')
    (root / "main.bean").write_text('include "accounts.bean"\n')
    (root / "config/policy.yaml").write_text("currencies: [CNY, USD]\n")
    with locked_workspace(root):
        rows = account_identity.ensure(root)
        ids = {account: next(r["id"] for r in rows if account in r["beancount_accounts"])
               for account in names}
        for account in names:
            statement_sources.attach_locked(root, ids[account], {
                'provider': PROVIDER, 'identity': 'DEMO-N' if account == BANK else 'DEMO-R',
                'start_month': MONTH,
            })
    return ids


def save(root, account_id, content=CSV, **kwargs):
    return uploads.save(root, MONTH, PROVIDER, 'original.csv', content,
                        account_id=account_id, **kwargs)


def rows(root):
    return {r['account_id']: r for r in uploads.state(root, MONTH)['channels'] if r.get('community_csv')}


def receipts(root):
    return upload_receipts(root / 'imports' / MONTH)


def test_account_filename_round_trip_and_no_accountless_alias():
    provider = channels.by_id(PROVIDER)
    assert provider['community_csv'] and provider['bind_existing']
    name = channels.statement_target(provider, MONTH, 'acct-0001')
    assert name == f"{PROVIDER}-acct-0001-{MONTH}.csv"
    assert channels.statement_identity(name) == (PROVIDER, 'acct-0001', MONTH)
    assert channels.filename_month(name) == MONTH and channels.owner_of(name) == (provider, None)
    assert channels.owner_of(name.replace('.csv', '.pdf')) == (None, None)
    assert channels.owner_of(f"{PROVIDER}-{MONTH}.csv") == (None, None)
    with pytest.raises(ValueError):
        channels.target_name(provider, MONTH)
    with pytest.raises(ValueError):
        channels.statement_target(provider, MONTH, '../account')


def test_two_manual_accounts_keep_independent_receipts_and_reject_wrong_owner(tmp_path):
    ids = book(tmp_path, multiple=True)
    first, second = ids[BANK], ids[SECOND]
    assert set(rows(tmp_path)) == {first, second}
    assert len({r['name'] for r in rows(tmp_path).values()}) == 2
    with pytest.raises(uploads.UploadError):
        save(tmp_path, second)
    assert not (tmp_path / 'imports' / MONTH).exists()
    result = save(tmp_path, first)
    row = rows(tmp_path)[first]
    assert row['uploaded'] and not rows(tmp_path)[second]['uploaded']
    assert row['target'] == result['name'] == f"{PROVIDER}-{first}-{MONTH}.csv"
    receipt = receipts(tmp_path)[row['target']]
    assert (receipt['source_account_id'], receipt['source_account']) == (first, BANK)
    assert receipt['sha256'] == sha256(CSV).hexdigest() and receipt['size'] == len(CSV)
    assert receipt['statement_summary'] == row['statement_summary'] == result['statement_summary']
    assert receipt['statement_summary']['mapping_sha256']
    assert row['file']['version'] == result['version']
    reserve = save(tmp_path, second, CSV.replace(b'DEMO-N', b'DEMO-R'))
    assert reserve['name'] != result['name']
    assert uploads.state(tmp_path, MONTH)['complete']
    assert inspect_month(tmp_path, MONTH).bound == {
        result['name']: (PROVIDER, first), reserve['name']: (PROVIDER, second)}
    assert set(receipts(tmp_path)) == {result['name'], reserve['name']}


def test_single_account_never_guessed_and_old_internal_format_not_accepted(tmp_path):
    selected = book(tmp_path)[BANK]
    for rid in (None, "", "acct-9999", "../other"):
        with pytest.raises(uploads.UploadError):
            save(tmp_path, rid)
    with pytest.raises(uploads.UploadError):
        save(tmp_path, selected, b"# ledger-demo v1\ntype,account\ntxn,Assets:Test:Deposit\n")
    with pytest.raises(uploads.UploadError):
        uploads.save(tmp_path, "2025-12", PROVIDER, "file.csv", CSV, account_id=selected)
    with pytest.raises(uploads.UploadError):
        uploads.save(tmp_path, MONTH, PROVIDER, "file.pdf", CSV, account_id=selected)
    with pytest.raises(uploads.UploadError):
        save(tmp_path, selected, slot="main")
    assert not (tmp_path / "imports").exists()


def test_retries_and_versioned_replacements_do_not_cross_workspaces(tmp_path):
    first, second = tmp_path / "a", tmp_path / "b"
    account_id = book(first)[BANK]
    assert book(second)[BANK] == account_id
    original = save(first, account_id)
    before = receipts(first)
    second_receipt = save(second, account_id)
    same = save(first, account_id)
    assert same["unchanged"] and same["version"] == original["version"]
    assert same["statement_summary"] == original["statement_summary"]
    assert before == receipts(first)
    changed = CSV.replace(b"Paper", b"Pens")
    with pytest.raises(uploads.AlreadyExists):
        save(first, account_id, changed)
    for invalid in (None, "", second_receipt["version"]):
        with pytest.raises(uploads.UploadError) as failure:
            save(first, account_id, changed, overwrite=True, expected_version=invalid)
        assert failure.value.status == 409
    replaced = save(first, account_id, changed, overwrite=True, expected_version=original["version"])
    assert replaced["version"] != original["version"]
    historical, = receipts(first)[original["name"]]["history"]
    assert historical["sha256"] == sha256(CSV).hexdigest()
    assert historical["statement_summary"] == original["statement_summary"]
    with pytest.raises(uploads.UploadError):
        uploads.remove(first, MONTH, original["name"], expected_version=original["version"])
    uploads.remove(first, MONTH, replaced["name"], expected_version=replaced["version"])
    assert receipts(first) == {} and rows(second)[account_id]["uploaded"]


@pytest.mark.parametrize("damage", ["file", "owner", "missing", "mapping"])
def test_invalid_original_is_visible_but_not_adopted(tmp_path, damage):
    account_id = book(tmp_path)[BANK]
    result = save(tmp_path, account_id)
    folder = tmp_path / "imports" / MONTH
    manifest = folder / uploads.MANIFEST_NAME
    path = folder / result["name"]
    if damage == "file":
        path.write_bytes(CSV.replace(b"Paper", b"Pens"))
    elif damage == "missing":
        manifest.unlink()
    else:
        data = yaml.safe_load(manifest.read_bytes())
        receipt = data["files"][result["name"]]
        if damage == "mapping":
            receipt["statement_summary"]["mapping_sha256"] = "0" * 64
        else:
            receipt["source_account_id"] = "acct-9999"
        manifest.write_text(yaml.safe_dump(data), encoding="utf-8")
    before = path.read_bytes()
    state = uploads.state(tmp_path, MONTH)
    row = rows(tmp_path)[account_id]
    orphan, = state["unknown"]
    assert not state["complete"] and not row["uploaded"] and row["file"] is None
    assert orphan["statement_error"] and row["statement_error"]
    assert row["existing_file"]["version"] == orphan["version"]
    assert "statement_summary" not in row
    with pytest.raises(uploads.UploadError):
        save(tmp_path, account_id, before, overwrite=True, expected_version=orphan["version"])
    assert path.read_bytes() == before


def test_expired_binding_keeps_original_visible(tmp_path):
    account_id = book(tmp_path)[BANK]
    result = save(tmp_path, account_id)
    (tmp_path / "accounts.bean").write_text("", encoding="utf-8")
    state = uploads.state(tmp_path, MONTH)
    assert not rows(tmp_path) and not state["complete"]
    orphan, = state["unknown"]
    assert orphan["statement_error"] and orphan["version"] == result["version"]
    with pytest.raises(uploads.UploadError):
        save(tmp_path, account_id)


def preview(root, account_id, raw=CSV):
    from core import community_statements
    binding, _, summary = community_statements.validate_upload(root, MONTH, PROVIDER, account_id, raw)
    return community_statements.preview_token(root, MONTH, binding, summary)


def test_preview_is_bound_to_bytes_workspace_and_observed_original(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    account_id = book(a)[BANK]
    assert book(b)[BANK] == account_id
    token = preview(a, account_id)
    for root, raw in ((b, CSV), (a, CSV.replace(b'Paper', b'Pens'))):
        with pytest.raises(uploads.UploadError) as err:
            save(root, account_id, raw, preview_token=token)
        assert err.value.field == "preview_token" and err.value.status == 409
        assert not (root / "imports" / MONTH).exists()
    original = save(a, account_id, preview_token=token)
    with pytest.raises(uploads.UploadError) as err:
        save(a, account_id, preview_token=token)
    assert err.value.status == 409
    same = save(a, account_id, preview_token=preview(a, account_id))
    assert same["unchanged"] and same["version"] == original["version"]


def test_mapping_upgrade_requires_repreview_and_explicit_replacement(tmp_path):
    account_id = book(tmp_path)[BANK]
    original = save(tmp_path, account_id)
    folder = tmp_path / "imports" / MONTH
    manifest = folder / uploads.MANIFEST_NAME
    receipt = yaml.safe_load(manifest.read_bytes())
    receipt["files"][original["name"]]["statement_summary"]["mapping_sha256"] = "0" * 64
    manifest.write_text(yaml.safe_dump(receipt), encoding="utf-8")
    stale = rows(tmp_path)[account_id]
    assert not stale["uploaded"] and stale["statement_error"]
    token = preview(tmp_path, account_id)
    with pytest.raises(uploads.AlreadyExists):
        save(tmp_path, account_id, preview_token=token)
    with pytest.raises(uploads.UploadError):
        save(tmp_path, account_id, overwrite=True, preview_token=token)
    with pytest.raises(uploads.UploadError):
        save(tmp_path, account_id, overwrite=True, expected_version=stale["existing_file"]["version"])
    assert yaml.safe_load(manifest.read_bytes()) == receipt
    new = save(tmp_path, account_id, overwrite=True, preview_token=token,
               expected_version=stale["existing_file"]["version"])
    assert new['replaced'] and new['version'] != original['version']
    assert new['statement_summary'] == original['statement_summary']
    assert rows(tmp_path)[account_id]['uploaded']
    old, = receipts(tmp_path)[new['name']]['history']
    assert old['statement_summary']['mapping_sha256'] == '0' * 64


def test_http_preview_is_read_only_and_required_before_receipt(tmp_path):
    from test_upload_api import make_app

    account_id = book(tmp_path)[BANK]
    client = make_app(tmp_path, Path(__file__).resolve().parents[1])
    url = f"/api/uploads/{MONTH}"

    def submit(endpoint, raw=CSV, **fields):
        return client.post(endpoint, data={
            "channel": PROVIDER, "account_id": account_id,
            "file": (BytesIO(raw), "bank.csv"), **fields,
        })

    assert submit(url).status_code == 409
    proposed = submit(url + "/statement-preview")
    assert proposed.status_code == 200, proposed.json
    assert b"DEMO-N" not in proposed.data and b"Paper" not in proposed.data
    token = proposed.json["preview_token"]
    assert submit(url, CSV.replace(b"Paper", b"Pens"), preview_token=token).status_code == 409
    assert not (tmp_path / "imports" / MONTH).exists()
    response = submit(url, preview_token=token)
    assert response.status_code == 201, response.json
    saved = response.json
    row, = client.get(url).json["channels"]
    assert row["account_id"] == account_id and row["uploaded"]
    assert row["statement_summary"] == saved["statement_summary"] == proposed.json["statement_summary"]
    assert row["file"]["version"] == saved["version"]
    assert submit(url, preview_token=token).status_code == 409
    removed = client.delete(f"{url}/{saved['name']}", query_string={"expected_version": saved['version']})
    assert removed.status_code == 200 and receipts(tmp_path) == {}


@pytest.mark.parametrize('redirect', ['imports', 'month', 'cycle'])
def test_upload_state_rejects_redirect_before_enumerating_originals(tmp_path, monkeypatch, redirect):
    from core import source_upload_state

    root = tmp_path / 'book'
    other = tmp_path / 'another-book'
    book(root)
    second = book(other)
    saved = save(other, second[BANK])
    target = other / 'imports' / MONTH / saved['name']
    assert uploads.state(root, MONTH)['unknown'] == []
    destination = root / 'imports'
    if redirect == 'imports':
        destination.symlink_to(other / 'imports', target_is_directory=True)
    else:
        destination.mkdir()
        link = destination / MONTH
        link.symlink_to(link if redirect == 'cycle' else target.parent, target_is_directory=True)
    monkeypatch.setattr(source_upload_state, '_visible_files',
                        lambda _: pytest.fail("redirected upload directory was enumerated"))
    with pytest.raises(uploads.UploadError) as exc:
        uploads.state(root, MONTH)
    assert exc.value.status == 409 and saved['name'] not in str(exc.value)
    assert target.read_bytes() == CSV
