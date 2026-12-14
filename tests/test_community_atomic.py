"""A failed statement edit must not invalidate a previously usable receipt."""
from pathlib import Path

import pytest


from core import community_statements, uploads
from core.application import upload_commands as commands
from test_community_uploads import BANK, SECOND, MONTH, PROVIDER, CSV, book, preview, save, rows
from community_fixtures import synthetic_institutions

pytestmark = pytest.mark.usefixtures("synthetic_institutions")


@pytest.mark.parametrize("operation", ["create", "replace", "delete"])
@pytest.mark.parametrize("failure", ["stage", "sequence", "receipt", "original", "after_original"])
def test_failed_edit_restores_other_accounts_and_original_result(tmp_path, monkeypatch, operation, failure):
    ids = book(tmp_path, multiple=True)
    account = ids[BANK]
    folder = tmp_path / 'imports' / MONTH
    neighbor = save(tmp_path, ids[SECOND], CSV.replace(b'DEMO-N', b'DEMO-R'))
    prior = None if operation == 'create' else save(tmp_path, account)
    old = {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}
    filename = rows(tmp_path)[account]['target']
    path = folder / filename
    receipt = folder / uploads.MANIFEST_NAME
    source = CSV.replace(b'Paper', b'Pencils')
    token = preview(tmp_path, account, source)
    original = commands.os.replace
    injected = []

    def fail(*args, **kwargs):
        injected.append(True)
        raise OSError('synthetic failure')

    def replace(src, dst):
        if failure == 'receipt' and Path(dst) == receipt:
            fail()
        if (Path(src) == path if operation == 'delete' else Path(dst) == path) and not injected:
            if failure == 'original':
                fail()
            if failure == 'after_original':
                original(src, dst)
                fail()
        return original(src, dst)

    with monkeypatch.context() as patch:
        if failure == 'stage':
            patch.setattr(commands, '_write_manifest', fail)
        elif failure == 'sequence':
            if operation == 'delete':
                # Deletion allocates no sequence. Fail after the receipt rename.
                def receipt_after(src, dst):
                    original(src, dst)
                    if Path(dst) == receipt and not injected:
                        fail()
                patch.setattr(commands.os, 'replace', receipt_after)
            else:
                patch.setattr(uploads.facts, 'next_seq', fail)
        else:
            patch.setattr(commands.os, 'replace', replace)
        with pytest.raises(OSError, match='synthetic failure'):
            if operation == 'delete':
                uploads.remove(tmp_path, MONTH, filename, expected_version=prior['version'])
            else:
                save(tmp_path, account, source, preview_token=token, overwrite=prior is not None,
                     expected_version=prior and prior['version'])
    assert injected
    assert {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()} == old
    assert not list(folder.parent.glob('.statement-*'))
    assert rows(tmp_path)[ids[SECOND]]['file']['version'] == neighbor['version']
    if prior:
        assert rows(tmp_path)[account]['uploaded']
        _, _, summary = community_statements.read_statement(tmp_path, MONTH, PROVIDER, account, path)
        assert summary == prior['statement_summary']
    else:
        assert not path.exists() and not rows(tmp_path)[account]['uploaded']


def test_failed_first_receipt_does_not_leave_an_original_or_stale_manifest(tmp_path, monkeypatch):
    account = book(tmp_path)[BANK]
    folder = tmp_path / 'imports' / MONTH
    token = preview(tmp_path, account)
    replace = commands.os.replace

    def fail_original(src, dst):
        if Path(dst).suffix == '.csv':
            raise OSError('synthetic failure')
        replace(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(commands.os, 'replace', fail_original)
        with pytest.raises(OSError, match='synthetic failure'):
            save(tmp_path, account, preview_token=token)
    assert not list(folder.iterdir())
    assert save(tmp_path, account, preview_token=token)['statement_summary']['transaction_count'] == 3


@pytest.mark.parametrize('action', ['replace', 'delete'])
def test_foreign_replacement_during_publication_is_preserved(tmp_path, monkeypatch, action):
    account = book(tmp_path)[BANK]
    old = save(tmp_path, account)
    folder = tmp_path / 'imports' / MONTH
    dest = folder / old['name']
    manifest = folder / uploads.MANIFEST_NAME
    before = manifest.read_bytes()
    original = commands.os.replace
    foreign = b'other writer'
    injected = []

    def replace(src, dst):
        original(src, dst)
        if Path(dst) == manifest and not injected:
            injected.append(True)
            dest.write_bytes(foreign)

    monkeypatch.setattr(commands.os, 'replace', replace)
    with pytest.raises(uploads.UploadError) as error:
        if action == 'replace':
            data = CSV.replace(b'Paper', b'Other')
            save(tmp_path, account, data, overwrite=True, expected_version=old['version'],
                 preview_token=preview(tmp_path, account, data))
        else:
            uploads.remove(tmp_path, MONTH, old['name'], expected_version=old['version'])
    assert error.value.status == 409 and dest.read_bytes() == foreign
    assert manifest.read_bytes() == before


def test_legacy_duplicate_screenshot_keeps_its_original_version(tmp_path):
    first = uploads.save(tmp_path, MONTH, 'wechathk_shots', 'sample.png', b'synthetic screenshot')
    retry = uploads.save(tmp_path, MONTH, 'wechathk_shots', 'retry.png', b'synthetic screenshot')
    assert retry['unchanged'] and retry['version'] == first['version']
    assert 'statement_summary' not in retry


def test_post_commit_external_change_cannot_be_overwritten_by_rollback(tmp_path, monkeypatch):
    account = book(tmp_path)[BANK]
    old = save(tmp_path, account)
    directory = tmp_path / 'imports' / MONTH
    target = directory / old['name']
    manifest = (directory / uploads.MANIFEST_NAME).read_bytes()
    replace = commands.os.replace
    foreign = b'concurrent edit of installed file'

    def mutate_after_install(src, dst):
        replace(src, dst)
        if Path(dst) == target:
            target.write_bytes(foreign)

    monkeypatch.setattr(commands.os, 'replace', mutate_after_install)
    changed = CSV.replace(b'Paper', b'Pens')
    with pytest.raises(uploads.UploadError) as error:
        save(tmp_path, account, changed, preview_token=preview(tmp_path, account, changed),
             overwrite=True, expected_version=old['version'])
    assert error.value.status == 409
    assert target.read_bytes() == foreign
    assert (directory / uploads.MANIFEST_NAME).read_bytes() == manifest
    backup, = directory.parent.glob('.statement-*/original')
    assert backup.read_bytes() == CSV


def test_wrong_month_directory_cannot_remove_other_books_original(tmp_path):
    first, second = tmp_path / 'a', tmp_path / 'b'
    book(first)
    account = book(second)[BANK]
    original = save(second, account)
    directory = second / 'imports' / MONTH
    before = {f.name: f.read_bytes() for f in directory.iterdir() if f.is_file()}
    (first / 'imports').mkdir()
    (first / 'imports' / MONTH).symlink_to(directory, target_is_directory=True)
    with pytest.raises(uploads.UploadError):
        uploads.remove(first, MONTH, original['name'], expected_version=original['version'])
    assert {f.name: f.read_bytes() for f in directory.iterdir() if f.is_file()} == before
