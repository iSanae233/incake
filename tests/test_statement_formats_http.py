from io import BytesIO

import pytest

from core import community_statements
from core.adapters import format_store
from tools.format_release import SyntheticRepository
from test_account_reconciliation import add
from test_community_pipeline import client_for

pytestmark = pytest.mark.usefixtures('data_home')

PATH = '/api/statement-formats'
FIRST = '2026-08'
SECOND = '2026-09'


@pytest.fixture
def bank(monkeypatch):
    repo = SyntheticRepository()
    monkeypatch.setattr(format_store, '_SOURCE', repo.source)
    return repo


def post(client, action, body=None, status=200):
    r = client.post(PATH + '/' + action, json=body or {})
    assert r.status_code == status, r.json
    return r.json


def pin(row):
    return {k:row[k] for k in ('format_id', 'revision','mapping_sha256')}


def link(client, owner, row, month, prior=None, token=None, content=None, status=200):
    column = 'Amount' if row['revision'] == 1 else 'Change'
    raw = content or f'Date,Description,{column}\n{month}-08,Shop,-7.00\n{month}-09,Reversal,1.00\n'.encode()
    form = {**pin(row), 'action':'update' if prior else 'link', 'currency':'CNY',
            'file':(BytesIO(raw),'sample.csv'), 'account_id':owner, 'start_month':month}
    if prior:
        form['expected_binding'] = prior['revision']
    if token:
        form['preview_token'] = token
    response = client.post(PATH + ('/confirm' if token else '/preview'), data=form)
    assert response.status_code == status, response.json
    return response.json


def test_catalog_trial_install_update_offline_and_stop(tmp_path, bank):
    c = client_for(tmp_path)
    first = add(c, 'first')['account_id']
    other = add(c, 'second')['account_id']
    assert c.get(PATH).json['formats'] == [] and not bank.calls
    assert post(c,'refresh')['status'] == 'unconfigured'
    item = bank.publish()
    fresh = post(c,'refresh')
    assert fresh['formats'][0]['installed_revision'] is None
    assert {first,other} <= {row['account_id'] for row in fresh['accounts']}
    view = link(c,first,item,FIRST)
    assert view['record_count']==2 and view['outflow']=='7.00'
    assert not format_store.installed() and not community_statements.stored(tmp_path)
    link(c,other,item,FIRST,token=view['preview_token'],status=409)
    assert not format_store.installed()
    confirmed = link(c,first,item,FIRST,token=view['preview_token'])
    assert confirmed['account_id']==first and confirmed['upload_href'].startswith('/app/month/')
    assert not (tmp_path/'imports'/FIRST).exists()
    current = c.get(PATH).json
    assert current['formats'][0]['installed_revision']==1
    prior = next(a['binding'] for a in current['accounts'] if a['account_id']==first)
    next_item = bank.publish(revision=2)
    assert post(c,'refresh')['formats'][0]['revision']==2
    update = link(c,first,next_item,SECOND,prior)
    link(c,first,next_item,SECOND,prior,update['preview_token'])
    assert community_statements.stored(tmp_path,FIRST)[first]['mapping_revision']==1
    latest = community_statements.stored(tmp_path,SECOND)[first]
    assert latest['mapping_revision']==2
    assert other not in community_statements.stored(tmp_path)
    bank.online = False
    assert post(c,'refresh')['status']=='offline'
    post(c,'remove',pin(next_item),409)
    latest_view = next(a['binding'] for a in c.get(PATH).json['accounts'] if a['account_id']==first)
    assert post(c,'stop',dict(account_id=first,expected_binding=latest_view['revision'],start_month='2026-10'))['stopped']
    assert first not in community_statements.stored(tmp_path,'2026-10')
    assert community_statements.stored(tmp_path,SECOND)[first]==latest


def test_signed_date_upgrade_keeps_prior_month_and_reader(tmp_path, bank):
    from core.adapters import community_catalog
    client = client_for(tmp_path)
    account = add(client, "first")["account_id"]
    old = bank.publish()
    post(client, "refresh")
    preview = link(client, account, old, FIRST)
    link(client, account, old, FIRST, token=preview["preview_token"])
    new = bank.publish(revision=2, date_style="YMD_HMS")
    directory = post(client, "refresh")
    assert directory["formats"][0]["compatible"]
    prior = next(a["binding"] for a in directory["accounts"] if a["account_id"] == account)
    data = b"Date,Description,Change\n2026-09-01 00:00:00,Tea,-1.25\n"
    view = link(client, account, new, SECOND, prior, content=data)
    link(client, account, new, SECOND, prior, view["preview_token"], content=data)
    bank.online = False
    for month, revision, reader in [(FIRST, 1, 2), (SECOND, 2, 3)]:
        stored = community_statements.stored(tmp_path, month)[account]
        assert stored["mapping_revision"] == revision
        meta, _ = community_statements._pinned(stored)
        assert community_catalog.reader_version(meta) == reader


def test_offline_directory_is_not_an_implicit_install(tmp_path,bank):
    c=client_for(tmp_path)
    item=bank.publish()
    r=c.post(PATH+'/import',data={'file':(BytesIO(bank.bundle()),'offline.json')})
    assert r.status_code==200, r.json
    assert r.json['formats'][0]['installed_revision'] is None
    assert not bank.calls
    assert post(c,'install',pin(item))['formats'][0]['installed_revision']==1
    assert post(c,'remove',pin(item))['formats'][0]['installed_revision'] is None
    assert not bank.calls


def test_changed_file_and_stale_revision_do_not_link(tmp_path,bank):
    c=client_for(tmp_path)
    account=add(c)['account_id']
    item=bank.publish()
    post(c,'refresh')
    preview=link(c,account,item,FIRST)
    link(c,account,item,FIRST,token=preview['preview_token'],content=b'Date,Description,Amount\n2026-08-03,Test,-2\n',status=409)
    assert not format_store.installed()
    bank.publish(revision=2)
    post(c,'refresh')
    link(c,account,item,FIRST,token=preview['preview_token'],status=409)
    assert not community_statements.stored(tmp_path)


def test_native_lists_skip_optional_csv_discovery(monkeypatch):
    from core.adapters import community_catalog
    from core.application import channel_catalogue as channels

    def unexpected():
        pytest.fail('native lists should not query CSV providers')

    monkeypatch.setattr(community_catalog, 'providers', unexpected)
    assert channels.enrichment_channels()
    assert channels.api_channels()
    assert channels.supported_channels()
