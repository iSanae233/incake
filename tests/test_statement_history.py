from hashlib import sha256
import json

import pytest

from core import community_statements as csv, uploads
from core.adapters import community_catalog as catalog
from core.adapters.root_lock import locked_workspace
from core.application import statement_sources as service, statement_recovery
from core.composition.ledger_queries import queries
from core.contracts.errors import WalletError
from core.contracts.statement_csv import StatementError
from test_account_reconciliation import add
from test_community_pipeline import client_for


PROVIDER = 'csv_north_demo'
FIRST, NEXT, LAST = '2026-08', '2026-09', '2026-10'


@pytest.fixture
def bank(monkeypatch):
    original, raw = catalog.verified(PROVIDER)
    versions = {}
    for revision, field in [(1,'Amount'), (2,'Delta'), (3,'Change')]:
        spec = json.loads(raw)
        spec['revision'] = revision
        spec['columns']['delta'] = field
        mapping = json.dumps(spec).encode()
        info = {**original, 'revision':revision, 'mapping_sha256':sha256(mapping).hexdigest()}
        versions[revision] = catalog.describe(info, mapping), mapping
    state = dict(installed=1, revoked=set())
    verified = catalog.verified
    monkeypatch.setattr(catalog, 'verified', lambda p: versions[state['installed']] if p == PROVIDER else verified(p))
    monkeypatch.setattr(catalog, 'reviewed', lambda:{PROVIDER:dict(
        versions[state['installed']][0], institution_id='fiction', region='ZZ', aliases=[],
        export_name='合成', export_name_en='Synthetic', format_id='north-demo')})
    monkeypatch.setattr(catalog, 'revoked', lambda key,rev,h: (key,rev,h) in state['revoked'], raising=False)
    return state, versions


def setup(root, count=1):
    client = client_for(root)
    return client, [add(client, key=f'sample-{i}', opening='100')['account_id'] for i in range(count)]


def body(bank, revision, month, identity='DEMO-A', *, action='link', current=None):
    meta = bank[1][revision][0]
    request = dict(provider=PROVIDER, start_month=month, currency='CNY', mapping_revision=revision,
                   mapping_sha256=meta['mapping_sha256'], action=action)
    if identity is not None:
        request['identity'] = identity
    if current:
        request['expected_binding'] = current['revision']
    return request


def raw(month, field='Amount', identity='DEMO-A'):
    return (f'Account,Currency,Date,Reference,Description,{field}\n'
            f'{identity},CNY,{month}-04,X1,Shop,-12.50\n').encode()


def change(root, owner, request):
    with locked_workspace(root):
        return service.change_locked(root, owner, request, queries=queries)


def put(root, owner, month, data):
    view = csv.preview(root, month, PROVIDER, owner, data, review=True, queries=queries)
    return uploads.save(root, month, PROVIDER, 'file.csv', data, account_id=owner,
                        preview_token=view['preview_token'])


def test_preview_link_update_stop_and_replay(tmp_path, bank):
    _, (owner, second) = setup(tmp_path, 2)
    req = body(bank, 1, FIRST)
    view = service.preview_change(tmp_path, owner, req, raw(FIRST), queries=queries)
    assert view['can_save'] and view['statement_summary']['outflow']=='12.50'
    assert 'DEMO-A' not in json.dumps(view)
    assert not (tmp_path / csv.BINDING_FILE).exists()
    first = change(tmp_path, owner, req)['provider']['binding']
    assert change(tmp_path, owner, req)['provider']['binding'] == first
    change(tmp_path, second, body(bank, 1, FIRST, 'DEMO-B'))
    original = put(tmp_path, owner, FIRST, raw(FIRST))
    revision = csv.input_revision(tmp_path, FIRST, PROVIDER, owner)
    update = body(bank, 2, NEXT, action='update', current=first)
    preview = service.preview_change(tmp_path, owner, update, raw(NEXT,'Delta'),
                                     definition=bank[1][2], queries=queries)
    assert preview['can_save']
    with pytest.raises(WalletError):
        change(tmp_path, owner, update)
    bank[0]['installed'] = 2
    current = change(tmp_path, owner, update)['provider']['binding']
    assert change(tmp_path, owner, update)['provider']['binding'] == current
    assert service.current_binding(tmp_path, owner, FIRST)['mapping_revision'] == 1
    assert service.current_binding(tmp_path, owner, NEXT)['mapping_revision'] == 2
    assert service.current_binding(tmp_path, second, NEXT)['mapping_revision'] == 1
    assert csv.input_revision(tmp_path, FIRST, PROVIDER, owner) == revision
    p = tmp_path / 'imports' / FIRST / original['name']
    assert csv.read_statement(tmp_path, FIRST, PROVIDER, owner, p)[2] == original['statement_summary']
    put(tmp_path, owner, NEXT, raw(NEXT, 'Delta'))
    put(tmp_path, second, NEXT, raw(NEXT, identity='DEMO-B'))
    stop = body(bank, 2, LAST, None, action='stop', current=current)
    assert change(tmp_path, owner, stop) == change(tmp_path, owner, stop) == {'stopped': True}
    assert service.current_binding(tmp_path, owner) is None
    assert service.scheduled_stop(tmp_path, owner) == LAST
    assert service.scheduled_stop(tmp_path, second) is None
    assert csv.ever_bound(tmp_path) == {owner, second}
    assert service.current_binding(tmp_path, owner, NEXT)['mapping_revision'] == 2
    assert service.current_binding(tmp_path, owner, LAST) is None
    assert {r['account_id']:r['mode'] for r in statement_recovery.month_sources(tmp_path,LAST)}[owner]=='manual'
    assert {r[1] for r in csv.references(tmp_path)} == {1,2}
    with pytest.raises(StatementError):
        put(tmp_path,owner,LAST,raw(LAST,'Delta'))


def test_upgrade_guard_and_revocation(tmp_path, bank):
    _, (owner, other) = setup(tmp_path,2)
    first = change(tmp_path,owner,body(bank,1,FIRST))['provider']['binding']
    with pytest.raises(WalletError):
        change(tmp_path,other,body(bank,1,FIRST))
    file = put(tmp_path,owner,NEXT,raw(NEXT))
    before = (tmp_path/csv.BINDING_FILE).read_bytes()
    bank[0]['installed'] = 2
    req = body(bank,2,NEXT,action='update',current=first)
    for bad in (req, {**req,'start_month':LAST,'identity':'OTHER'},
                {**req,'start_month':LAST,'expected_binding':'0'*64},
                {**req,'start_month':LAST,'mapping_revision':1},
                {**req,'start_month':LAST,'mapping_sha256':'0'*64}):
        with pytest.raises(WalletError):
            change(tmp_path,owner,bad)
    assert before==(tmp_path/csv.BINDING_FILE).read_bytes()
    bank[0]['revoked'].add(('north-demo',1,bank[1][1][0]['mapping_sha256']))
    with pytest.raises(StatementError):
        put(tmp_path,owner,LAST,raw(LAST))
    path = tmp_path/'imports'/NEXT/file['name']
    assert csv.read_statement(tmp_path,NEXT,PROVIDER,owner,path)[2]==file['statement_summary']


@pytest.mark.parametrize('scoped', [False, True])
def test_mixed_versions_adopted_in_one_month(tmp_path, bank, monkeypatch, scoped):
    from scripts import close_month
    from core.application import extraction_versions
    from core import source_extract
    from core.journal import loader
    from core.journal.core.data import Transaction

    client, (a, b) = setup(tmp_path, 2)
    monkeypatch.setattr(close_month, 'ROOT', tmp_path)
    first = change(tmp_path, a, body(bank, 1, FIRST))['provider']['binding']
    change(tmp_path, b, body(bank, 1, FIRST, 'DEMO-B'))
    bank[0]['installed'] = 2
    change(tmp_path, a, body(bank, 2, NEXT, action='update', current=first))
    put(tmp_path, a, NEXT, raw(NEXT, 'Delta'))
    put(tmp_path, b, NEXT, raw(NEXT, identity='DEMO-B'))
    def directory():
        return source_extract.sources(tmp_path, NEXT, queries=queries)
    def only(owner):
        state = directory()
        row, = [r for r in state['sources'] if r['account_id']==owner]
        return dict(revision=state['revision'], source_ids=[row['id']])
    if scoped:
        close_month.stage_extract(NEXT, only(a))
        close_month.stage_extract(NEXT, only(b))
    else:
        close_month.stage_extract(NEXT)
    for owner in (None, b, a):
        if owner:
            close_month.stage_extract(NEXT, only(owner))
        assert not extraction_versions.check(tmp_path, NEXT, for_write=True)['flag']
        rows = {r['account_id']: r for r in directory()['sources']}
        assert {r['status'] for r in rows.values()} == {'current'}
        assert rows[a]['last_success']['statement_summary']['mapping_revision'] == 2
        assert rows[b]['last_success']['statement_summary']['mapping_revision'] == 1
    path = '/api/queue/'+NEXT
    queue = client.get(path).json
    decisions = {r['id']:dict(account='Expenses:Food') for r in queue['groups']}
    assert client.patch(path, json=dict(rev=queue['rev'], decisions=decisions)).status_code==200
    close_month.stage_apply(NEXT)
    close_month.stage_apply(NEXT)
    entries, errors, _ = loader.load_file(tmp_path / 'main.bean')
    assert not errors
    posted = [t for t in entries if isinstance(t, Transaction) and t.date.isoformat()[:7] == NEXT]
    assert len(posted) == 2
    assert len({t.postings[0].account for t in posted}) == 2


def test_legacy_binding_and_receipt_survive_an_upgrade(tmp_path, bank, monkeypatch):
    from test_community_pipeline import BANK
    c = client_for(tmp_path)
    owner, = [r['id'] for r in c.get('/api/setup?view=accounts').json['accounts']
              if BANK in r['beancount_accounts']]
    with locked_workspace(tmp_path):
        service.attach_locked(tmp_path, owner, dict(provider=PROVIDER, start_month=FIRST,
                                                 identity='DEMO-A', currency='CNY'), queries=queries)
    legacy = csv.stored(tmp_path)[owner]
    assert 'selection_version' not in legacy
    saved = put(tmp_path, owner, FIRST, raw(FIRST))
    previous = service.current_binding(tmp_path, owner)
    snapshot = csv.input_revision(tmp_path, FIRST, PROVIDER, owner)
    monkeypatch.setattr(catalog,'verified_revision',lambda key, rev: bank[1][rev],raising=False)
    bank[0]['installed'] = 2
    change(tmp_path, owner, body(bank, 2, NEXT, None, action='update', current=previous))
    assert csv.stored(tmp_path, FIRST)[owner] == legacy
    path = tmp_path/'imports'/FIRST/saved['name']
    assert csv.read_statement(tmp_path,FIRST,PROVIDER,owner,path)[2] == saved['statement_summary']
    assert csv.input_revision(tmp_path,FIRST,PROVIDER,owner) == snapshot
    assert service.current_binding(tmp_path,owner,NEXT)['mapping_revision'] == 2
    assert csv.ever_bound(tmp_path) == {owner}


def test_change_scope_dates_history_and_interrupted_response(tmp_path, bank, monkeypatch):
    from core.adapters import json_files
    from core.application import statement_recovery
    a, b = tmp_path / 'a', tmp_path / 'b'
    _, (owner,) = setup(a)
    _, (other,) = setup(b)
    first = change(a,owner,body(bank,1,FIRST))['provider']['binding']
    change(b,other,body(bank,1,FIRST))
    bank[0]['installed'] = 2
    req = body(bank,2,NEXT,action='update',current=first)
    with pytest.raises(WalletError):
        change(b,other,req)
    with monkeypatch.context() as scope:
        scope.setattr(statement_recovery,'issued_months',lambda *args:[LAST])
        answer = service.preview_change(a, owner, req, raw(NEXT,'Delta'), queries=queries)
        assert not answer['can_save'] and answer['closed_months'] == [LAST]
        with pytest.raises(WalletError):
            change(a,owner,req)
    path = a/csv.BINDING_FILE
    before = path.read_bytes()
    publish = json_files.atomic_json
    def lost_reply(p, data):
        publish(p, data)
        raise OSError('lost response')
    with monkeypatch.context() as scope:
        scope.setattr(json_files,'atomic_json',lost_reply)
        with pytest.raises(OSError, match='lost response'):
            change(a,owner,req)
    after = path.read_bytes()
    assert after != before
    retried = change(a,owner,req)['provider']['binding']
    assert retried['mapping_revision'] == 2 and path.read_bytes()==after
    assert service.current_binding(b,other)['mapping_revision'] == 1
    doc = json.loads(after)
    doc['history'][owner][0]['until'] = LAST
    path.write_text(json.dumps(doc))
    with pytest.raises(WalletError):
        csv.stored(a)
    path.write_text(json.dumps(csv._seal(doc)))
    with pytest.raises(WalletError):
        csv.stored(a)


def test_identity_evidence_cannot_be_downgraded(tmp_path, bank):
    _, (owner,) = setup(tmp_path)
    original = change(tmp_path,owner,body(bank,1,FIRST))['provider']['binding']
    before = (tmp_path/csv.BINDING_FILE).read_bytes()
    update = body(bank,2,NEXT,None,action='update',current=original)
    with pytest.raises(WalletError):
        service.preview_change(tmp_path,owner,update,raw(NEXT,'Delta','DEMO-B'),
                               definition=bank[1][2],queries=queries)
    meta, data = bank[1][2]
    spec = json.loads(data)
    del spec['columns']['identity']
    data = json.dumps(spec).encode()
    update['mapping_sha256'] = sha256(data).hexdigest()
    bank[1][2] = ({**meta,'mapping_sha256':update['mapping_sha256']},data)
    bank[0]['installed'] = 2
    with pytest.raises(WalletError) as err:
        change(tmp_path,owner,update)
    assert err.value.field == 'identity'
    assert (tmp_path/csv.BINDING_FILE).read_bytes() == before


def test_stop_gap_relink_and_no_implicit_first_binding(tmp_path, bank):
    _, (owner,) = setup(tmp_path)
    first = change(tmp_path,owner,body(bank,1,FIRST))['provider']['binding']
    change(tmp_path,owner,body(bank,1,NEXT,None,action='stop',current=first))
    with pytest.raises(WalletError):
        change(tmp_path,owner,body(bank,1,FIRST))
    with pytest.raises(WalletError), locked_workspace(tmp_path):
        service.attach_locked(tmp_path,owner,dict(provider=PROVIDER, start_month=NEXT,
                                                currency='CNY',identity='DEMO-A'), queries=queries)
    assert service.scheduled_stop(tmp_path,owner) == NEXT
    bank[0]['installed'] = 2
    change(tmp_path,owner,body(bank,2,LAST))
    assert not service.scheduled_stop(tmp_path,owner)
    assert service.current_binding(tmp_path,owner,FIRST)['mapping_revision']==1
    assert service.current_binding(tmp_path,owner,NEXT) is None
    assert service.current_binding(tmp_path,owner,LAST)['mapping_revision']==2


def test_first_link_preview_preserves_ambiguous_manual_entries(tmp_path,bank):
    from core import entries
    _, (owner,) = setup(tmp_path)
    for _ in range(2):
        entries.create(tmp_path,dict(kind='expense',date=FIRST+'-04',amount='12.50',currency='CNY',
                                     account_id=owner,category='Expenses:Food'),queries=queries)
    preview = service.preview_change(tmp_path,owner,body(bank,1,FIRST),raw(FIRST),queries=queries)
    assert preview['recovery']['counts']['ambiguous']==1
    assert len(preview['recovery']['rows'][0]['manual_ids'])==2
    assert not (tmp_path/csv.BINDING_FILE).exists()


def test_manual_month_decision_changes_with_the_binding(tmp_path, bank):
    _, (owner,) = setup(tmp_path)
    first = change(tmp_path,owner,body(bank,1,FIRST))['provider']['binding']
    source, = statement_recovery.month_sources(tmp_path, NEXT, queries=queries)
    with locked_workspace(tmp_path):
        statement_recovery.set_method_locked(tmp_path,NEXT,dict(account_id=owner, currency='CNY',mode='manual',
                                                    revision=source['revision']),queries=queries)
    assert not csv.preview(tmp_path,NEXT,PROVIDER,owner,raw(NEXT),review=True,queries=queries)['can_save']
    bank[0]['installed'] = 2
    change(tmp_path,owner,body(bank,2,NEXT,action='update',current=first))
    current, = statement_recovery.month_sources(tmp_path, NEXT, queries=queries)
    preview = csv.preview(tmp_path,NEXT,PROVIDER,owner,raw(NEXT,'Delta'),review=True,queries=queries)
    assert current['can_upload'] == preview['can_save']
    assert current['mode'] == 'automatic'
    assert put(tmp_path,owner,NEXT,raw(NEXT,'Delta'))['account_id']==owner


def test_stop_from_first_month_and_pending_original_are_not_lost(tmp_path, bank):
    _, (owner,) = setup(tmp_path)
    first = change(tmp_path,owner,body(bank,1,FIRST))['provider']['binding']
    stop = body(bank,1,FIRST,None,action='stop',current=first)
    target = csv._target(tmp_path,FIRST,PROVIDER,owner)
    target.parent.mkdir(parents=True)
    pending = target.with_name(target.name+'.part')
    pending.write_bytes(raw(FIRST))
    with pytest.raises(WalletError):
        change(tmp_path, owner, stop)
    pending.unlink()
    assert change(tmp_path, owner, stop)['stopped']
    assert service.scheduled_stop(tmp_path, owner)==FIRST
    assert service.current_binding(tmp_path,owner,FIRST) is None
    assert owner in csv.ever_bound(tmp_path)


def test_install_does_not_relabel_prior_movements(tmp_path, bank):
    from importers.community_csv import Importer

    _, (owner,) = setup(tmp_path)
    change(tmp_path, owner, body(bank,1,FIRST))
    saved = put(tmp_path,owner,FIRST,raw(FIRST))
    path = tmp_path/'imports'/FIRST/saved['name']
    bank[0]['installed'] = 2
    importer = Importer(tmp_path,FIRST,dict(id=PROVIDER,name='Another name'),{})
    transaction, = importer.extract(path)
    assert transaction.meta['payment_method'] == bank[1][1][0]['name']


def test_external_definition_cannot_use_unreviewed_legacy_entry(tmp_path, bank, monkeypatch):
    from test_community_pipeline import BANK

    client, (owner,) = setup(tmp_path)
    installed = service._providers()
    monkeypatch.setattr(service, '_providers', lambda: installed)
    monkeypatch.setattr(catalog, '_bundled', lambda: {}, raising=False)
    request = dict(provider=PROVIDER, start_month=FIRST, currency='CNY', identity='DEMO-A')
    reply = client.post(f'/api/accounts/id/{owner}/statement-source', json=request)
    assert reply.status_code == 409
    legacy, = [r['id'] for r in client.get('/api/setup?view=accounts').json['accounts']
               if BANK in r['beancount_accounts']]
    with pytest.raises(StatementError):
        csv.preview(tmp_path,FIRST,PROVIDER,legacy,raw(FIRST),currency='CNY',identity='DEMO-A',review=True)
    assert not csv.stored(tmp_path)
    reviewed = body(bank,1,FIRST)
    proposal = service.preview_change(tmp_path, owner, reviewed, raw(FIRST), queries=queries)
    assert proposal['can_save']
    assert change(tmp_path,owner,reviewed)['provider']['binding']['account_id'] == owner
