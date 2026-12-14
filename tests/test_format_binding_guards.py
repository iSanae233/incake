import pytest

from core import close_archive, community_statements, workspaces
from core.adapters import community_catalog, format_store
from core.application import statement_formats
from core.contracts.account_record_paths import WALLET_CREATE_JOURNAL
from core.contracts.errors import WalletError
from scripts import close_month
from test_account_reconciliation import add, payload, read, write
from test_community_pipeline import client_for
from test_statement_formats_http import FIRST, PATH, bank, link, pin, post


pytestmark = pytest.mark.usefixtures('data_home')


def installed(root, bank):
    client = client_for(root)
    owner = add(client)['account_id']
    item = bank.publish()
    post(client, 'refresh')
    post(client, 'install', pin(item))
    return client, owner, item


def stopped(root, bank):
    client, owner, item = installed(root, bank)
    token = link(client, owner, item, FIRST)['preview_token']
    link(client, owner, item, FIRST, token=token)
    current = next(a['binding'] for a in client.get(PATH).json['accounts'] if a['account_id'] == owner)
    post(client, 'stop', dict(account_id=owner, expected_binding=current['revision'], start_month=FIRST))
    assert not community_statements.stored(root)
    return client, owner, item, token


def test_legacy_attach_cannot_skip_external_statement_review(tmp_path, bank):
    client, owner, item = installed(tmp_path, bank)
    provider = 'csv_' + item['format_id'].replace('-', '_')
    result = client.post(f'/api/accounts/id/{owner}/statement-source',
                         json=dict(provider=provider, currency='CNY', start_month=FIRST))
    assert result.status_code in (400, 409)
    assert not community_statements.stored(tmp_path)


def test_pending_wallet_operation_blocks_confirmation(tmp_path, bank):
    client, owner, item = installed(tmp_path, bank)
    token = link(client, owner, item, FIRST)['preview_token']
    (tmp_path / WALLET_CREATE_JOURNAL).touch()
    link(client, owner, item, FIRST, token=token, status=409)
    assert not community_statements.stored(tmp_path)


def test_stop_invalidates_same_month_preview_but_allows_new_review(tmp_path, bank):
    client, owner, item, token = stopped(tmp_path, bank)
    evidence = tmp_path / community_statements.BINDING_FILE
    before = evidence.read_bytes()
    link(client, owner, item, FIRST, token=token, status=409)
    assert evidence.read_bytes() == before and not community_statements.stored(tmp_path)
    fresh = link(client, owner, item, FIRST)['preview_token']
    assert fresh != token
    link(client, owner, item, FIRST, token=fresh)
    assert owner in community_statements.stored(tmp_path)


def test_replay_after_manual_close_preserves_binding_receipt_and_archive(tmp_path, bank, monkeypatch):
    client, owner, item, token = stopped(tmp_path, bank)
    monkeypatch.setattr(close_month, 'ROOT', tmp_path)
    row, = read(client)['accounts']
    assert write(client, payload(row))['complete']
    close_month.stage_close(FIRST, offline=True)
    archive = tmp_path / 'archives' / FIRST / 'v1'
    assert archive.is_dir() and not close_archive.verify(archive)
    evidence = tmp_path / community_statements.BINDING_FILE
    before = evidence.read_bytes()
    link(client, owner, item, FIRST, token=token, status=409)
    assert evidence.read_bytes() == before and not community_statements.stored(tmp_path)
    assert not close_archive.verify(archive)


def test_new_catalog_does_not_force_upgrade_before_offline_link(tmp_path, bank):
    client, owner, item = installed(tmp_path, bank)
    bank.publish(revision=2)
    assert post(client, 'refresh')['formats'][0]['revision'] == 2
    bank.online = False
    calls = len(bank.calls)
    provider = 'csv_' + item['format_id'].replace('-', '_')
    assert community_catalog.reviewed()[provider]['revision'] == 1
    token = link(client, owner, item, FIRST)['preview_token']
    link(client, owner, item, FIRST, token=token)
    assert community_statements.stored(tmp_path)[owner]['mapping_revision'] == 1
    assert len(bank.calls) == calls


def test_registered_main_at_current_root_can_remove_unused_version(tmp_path, bank):
    client, _, item = installed(tmp_path, bank)
    workspaces.register_main(tmp_path)
    assert post(client, 'remove', pin(item))['formats'][0]['installed_revision'] is None
    assert not format_store.installed()


def test_other_registered_ledger_protects_its_binding(tmp_path, bank):
    root = workspaces.data_home() / 'ledgers' / 'main'
    client, owner, item = installed(root, bank)
    token = link(client, owner, item, FIRST)['preview_token']
    link(client, owner, item, FIRST, token=token)
    workspaces.register_main(root)
    with pytest.raises(WalletError) as err:
        statement_formats.remove(tmp_path, statement_formats.selection(pin(item)))
    assert err.value.status == 409 and format_store.installed()
    assert owner in community_statements.stored(root)
