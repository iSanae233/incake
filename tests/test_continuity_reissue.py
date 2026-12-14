""
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import time

from flask import Flask
import pytest

from core import close_archive, runs
from core.journal.core.data import Transaction
from core.composition.ledger_queries import queries
from scripts import api_ops, close_month, report_routes
from community_fixtures import synthetic_institutions

MARCH, APRIL, MAY = '2026-03', '2026-04', '2026-05'
BANK = 'Assets:Manual:Deposit'
LATE = dict(kind='expense', account_id=BANK, amount='100', category='Expenses:Food',
            currency='CNY', date=MARCH+'-15', note='Travel')
REASON = dict(code='other', text='A missing March receipt found in May.', confirmed=True)
BATCH = '/api/entries/manual-csv/'


def checked(response, status=200):
    assert response.status_code == status, response.json
    return response.json


def snapshots(root):
    return {str(p.relative_to(root)):sha256(p.read_bytes()).hexdigest() for p in root.rglob('*')
            if p.is_file() and p.relative_to(root).parts[0] not in ('corrections','runs')}


@pytest.fixture
def issued(tmp_path, monkeypatch, request):
    root = tmp_path
    monkeypatch.setenv('LEDGER_CORRECTION_OFFLINE','1')
    monkeypatch.setattr(close_month,'ROOT',root)
    (root/'config').mkdir()
    (root/'ledger').mkdir()
    base = 'USD' if getattr(request, 'param', None) == 'usd' else 'CNY'
    units = 'CNY, USD' if base == 'USD' else 'CNY'
    (root/'config/policy.yaml').write_text(f'currencies: [{units}]\nfunctional_currency: {base}\nfx:\n  base_month: 2026-02\n  first_month: 2026-03\n')
    (root/'config/durables.yaml').write_text('[]\n')
    (root/'config/rules.yaml').write_text('rules: []\n')
    accounts = [(BANK,'银行存款'),('Equity:Opening','期初权益'),('Income:FXGainLoss','汇兑损益'),
                ('Equity:FXTranslation','外币折算对冲'),('Expenses:Food','生活费用')]
    (root/'accounts.bean').write_text(''.join(
        f'2026-01-01 open {account} {base if account in ("Income:FXGainLoss", "Equity:FXTranslation") else "CNY"}\n  cn_l1: "{label}"\n  cn_l2: "Synthetic"\n'
        for account,label in accounts),encoding='utf-8')
    (root/'opening.bean').write_text(f'2026-02-28 * "Initial"\n  {BANK} 1000 CNY\n  Equity:Opening -1000 CNY\n')
    includes = ['accounts','opening','prices','ledger/depreciation','ledger/fairvalue','ledger/fxreval']
    for name in includes[2:]:
        (root/f'{name}.bean').touch()
    if base == 'USD':
        (root/'prices.bean').write_text(''.join(f'{day} price USD 5 CNY\n' for day in ('2026-02-28','2026-03-31','2026-04-30')))
    (root/'main.bean').write_text(''.join(f'include "{name}.bean"\n' for name in includes))
    app=Flask(__name__)
    app.config['TESTING']=True
    commands=api_ops.register(app,root,scripts_root=Path(__file__).resolve().parents[1])
    report_routes.ReportRoutes(commands.queries,commands.list_archives,api_ops.resolve_root).register(app)
    client=app.test_client()
    for month,amount in [(MARCH,'10'),(APRIL,'20'),(MAY,'30')]:
        checked(client.post('/api/entries',json=dict(LATE,date=month+'-05',amount=amount,note=month)))
        if month!=MAY:
            if getattr(request,'param',None)=='statement_balance':
                day,amount=('2026-04-01','990') if month==MARCH else ('2026-05-01','970')
                with (root/'main.bean').open('a') as out:
                    out.write(f'\n{day} balance {BANK} {amount}.00 CNY\n')
            close_month.stage_close(month,offline=True)
            assert close_archive.latest_archive(root,month)=='v1'
    return root,client


def catchup(client, mechanism):
    if mechanism=='single':
        attempted=checked(client.post('/api/entries',json=LATE),409)
        assert attempted['code']=='correction_required' and attempted['closed_months']==[MARCH,APRIL]
        body=dict(idempotency_key='new-single',reason=REASON,operations=[attempted['suggested_operation']])
        first=checked(client.post('/api/corrections',json=body),201)['correction']
        assert checked(client.post('/api/corrections',json=body))['correction']['id']==first['id']
        return first
    rows=checked(client.get(BATCH+'options?month='+MARCH))['accounts']
    target,=[r for r in rows if r['product']=='deposit']
    def post(stage,**kwargs):
        csv=b'Date,Description,Amount\n2026-03-15,Travel,-100\n'
        fields=dict(file=(BytesIO(csv),'manual.csv'),account_id=target['account_id'],currency='CNY',
                    month=MARCH,product='deposit',reason=REASON['text'],
                    decisions=json.dumps([dict(row=2,kind='expense',category='Expenses:Food')]),**kwargs)
        return checked(client.post(BATCH+stage,data=fields))
    trial=post('preview')
    assert trial['mode']=='correction' and trial['affected_months']==[MARCH,APRIL]
    receipt=post('confirm',preview_token=trial['preview_token'],confirmed='true')
    assert receipt['mode']=='draft' and not receipt['entry_ids']
    cid=receipt['correction_id']
    assert post('confirm',preview_token=trial['preview_token'],receipt_only='true')['correction_id']==cid
    return checked(client.get('/api/corrections/'+cid))['correction']


def wait(client,root,path,expected):
    deadline=time.monotonic()+110
    while time.monotonic()<deadline:
        response=client.get(path)
        if response.status_code==200:
            result=response.json
            if not runs.active(root) and result['correction']['state'] in (expected,'failed','recovery_required'):
                assert result['correction']['state']==expected,result['correction'].get('error')
                return result
        else:
            assert response.status_code in (409,503),response.json
        time.sleep(.1)
    pytest.fail('Correction worker timed out')


def preview(client,root,draft):
    path='/api/corrections/'+draft['id']
    checked(client.post(path+'/preview',json=dict(revision=draft['revision'],idempotency_key='preview-late')),202)
    return path,wait(client,root,path,'ready')


def confirmation(ready):
    p=ready['preview']
    return dict(revision=ready['correction']['revision'],preview_id=p['preview_id'],
                preview_token=p['preview_token'],confirmed=True,idempotency_key='confirm-late')


@pytest.mark.parametrize('mechanism',['single','csv'])
def test_may_catchup_reissues_only_march_and_april(issued,mechanism):
    root,client=issued
    before=snapshots(root)
    draft=catchup(client,mechanism)
    assert snapshots(root)==before
    path,ready=preview(client,root,draft)
    assert snapshots(root)==before
    p=ready['preview']
    assert p['can_execute'],p['blockers']
    assert [r['month'] for r in p['months']]==[MARCH,APRIL]
    for r in p['months']:
        assert Decimal(r['diff']['net_profit'])==(-100 if r['month']==MARCH else 0)
        assert Decimal(r['diff']['assets'])==-100
        assert Decimal(r['diff']['cash'])==-100
    body=confirmation(ready)
    checked(client.post(path+'/execute',json=dict(body,confirmed=False)),400)
    assert snapshots(root)==before
    run=checked(client.post(path+'/execute',json=body),202)
    done=wait(client,root,path,'completed')
    assert done['execution']['committed']
    assert done['execution']['accounting_effect']['reissue_months']==[MARCH,APRIL]
    after=snapshots(root)
    assert checked(client.post(path+'/execute',json=body))['execution_id']==run['execution_id']
    assert snapshots(root)==after
    old={k:v for k,v in before.items() if k.startswith('archives/') and '/v1/' in k}
    assert old and old.items() <= after.items()
    assert close_archive.latest_archive(root,MAY) is None
    for month,start,end,net in [(MARCH,1000,890,-110),(APRIL,890,870,-20)]:
        assert close_archive.latest_archive(root,month)=='v2'
        for version in ('v1','v2'):
            assert close_archive.verify(root/'archives'/month/version)==[]
            report=checked(client.get('/api/statements',query_string=dict(month=month,asof=version)))
            prior=version=='v1'
            assert report['bs']['a_cny']==end+(100 if prior else 0)
            assert report['is']['net']==net+(100 if prior and month==MARCH else 0)
            assert report['cf'][0]['cny']==start+(100 if prior and month==APRIL else 0)
    postings=[(str(t.date),p.units.number) for t in queries.load(root).entries if isinstance(t,Transaction)
              for p in t.postings if p.account==BANK]
    assert sum(n for day,n in postings if day<MAY)==870
    assert [(d,n) for d,n in postings if d.startswith(MAY)]==[(MAY+'-05',-30)]
    assert sum(n for _,n in postings)==840
    assert postings.count((LATE['date'],-100))==1


@pytest.mark.parametrize('mechanism',['single','csv'])
def test_outdated_confirmation_then_cancel_preserves_both_editions(issued,mechanism):
    root,client=issued
    before=snapshots(root)
    path,ready=preview(client,root,catchup(client,mechanism))
    assert snapshots(root)==before
    with (root/'config/rules.yaml').open('a') as stream:
        stream.write('\n# New synthetic rule version\n')
    changed=snapshots(root)
    rejected=checked(client.post(path+'/execute',json=confirmation(ready)),409)
    assert rejected['code']=='preview_stale'
    assert checked(client.get(path))['execution'] is None
    rev=checked(client.get(path))['correction']['revision']
    cancelled=checked(client.post(path+'/cancel',json=dict(revision=rev)))
    assert cancelled['correction']['state']=='cancelled'
    assert snapshots(root)==changed
    assert not (root/'archives'/MARCH/'v2').exists()
    assert not (root/'archives'/APRIL/'v2').exists()


@pytest.mark.parametrize('issued',['statement_balance'],indirect=True)
def test_original_independent_balance_contradicts_late_entry(issued):
    root,client=issued
    before=snapshots(root)
    draft=catchup(client,'csv')
    path='/api/corrections/'+draft['id']
    checked(client.post(path+'/preview',json=dict(revision=draft['revision'],idempotency_key='conflict')),202)
    failed=wait(client,root,path,'failed')
    assert failed['correction']['error']['code']=='candidate_validation_failed'
    assert failed['correction']['error']['month']==MARCH
    assert 'execute' not in failed['correction']['allowed_actions']
    assert snapshots(root)==before
    rejected=client.post(path+'/execute',json=dict(revision=draft['revision'],confirmed=True,
                                                   idempotency_key='unsafe',preview_id='unissued',preview_token='fake'))
    assert rejected.status_code in (400,409)
    assert checked(client.get(path))['execution'] is None
    assert snapshots(root)==before


def test_cancelled_standard_batch_can_be_started_again_without_replaying_old_confirm(issued):
    root,client=issued
    before=snapshots(root)
    target,=[row for row in checked(client.get(BATCH+'options?month='+MARCH))['accounts']
             if row['product']=='deposit']
    def submit(token=None):
        fields=dict(file=(BytesIO(b'Date,Description,Amount\n2026-03-15,Travel,-100\n'),'retry.csv'),
                    account_id=target['account_id'],month=MARCH,product='deposit',currency='CNY',
                    reason=REASON['text'],decisions=json.dumps([dict(row=2,kind='expense',category='Expenses:Food')]))
        if token:
            fields.update(confirmed='true',preview_token=token)
        return client.post(BATCH+('confirm' if token else 'preview'),data=fields)
    old=checked(submit())['preview_token']
    draft=catchup(client,'csv')
    path='/api/corrections/'+draft['id']
    assert checked(client.post(path+'/cancel',json=dict(revision=draft['revision'])))['correction']['state']=='cancelled'
    assert submit(old).status_code==409
    replacement=checked(submit())
    assert replacement['mode']=='correction' and replacement['preview_token']!=old
    new=checked(submit(replacement['preview_token']))
    assert new['correction_id']!=draft['id']
    assert checked(submit(replacement['preview_token']))['correction_id']==new['correction_id']
    assert submit(old).status_code==409
    assert snapshots(root)==before


def test_original_csv_replacement_invalidates_historical_preview(tmp_path, monkeypatch, synthetic_institutions):
    """An externally replaced original must not be adopted by the confirmation worker."""
    import test_community_pipeline as statements
    monkeypatch.setenv('LEDGER_CORRECTION_OFFLINE','1')
    monkeypatch.setattr(close_month,'ROOT',tmp_path)
    monkeypatch.setattr(statements,'MONTH',MARCH)
    client=statements.client_for(tmp_path)
    (tmp_path/'config/policy.yaml').write_text('currencies: [CNY]\nfunctional_currency: CNY\nfx:\n  base_month: 2026-02\n  first_month: 2026-03\n')
    (tmp_path/'opening.bean').write_text(f'2026-02-28 * "Initial"\n  {BANK} 1000 CNY\n  Equity:Opening -1000 CNY\n')
    owner=statements.bind(client,statements.NORTH)
    raw=statements.NORTH_CSV.replace(b'2026-08',b'2026-03')
    saved=statements.submit(client,owner,statements.NORTH,raw)
    close_month.stage_extract(MARCH)
    statements.review(client,'Expenses:Food')
    close_month.stage_apply(MARCH)
    close_month.stage_close(MARCH,offline=True)
    old=snapshots(tmp_path/'archives')
    suggested=checked(client.post('/api/entries',json=LATE),409)['suggested_operation']
    draft=checked(client.post('/api/corrections',json=dict(reason=REASON,operations=[suggested],
                                                          idempotency_key='original-check')),201)['correction']
    path,ready=preview(client,tmp_path,draft)
    assert ready['preview']['can_execute'], ready['preview']['blockers']
    original=tmp_path/'imports'/MARCH/saved['name']
    assert original.read_bytes()==raw
    original.write_bytes(raw.replace(b'Bistro',b'New-name'))
    modified=snapshots(tmp_path)
    assert checked(client.post(path+'/execute',json=confirmation(ready)),409)['code']=='preview_stale'
    assert snapshots(tmp_path)==modified
    assert snapshots(tmp_path/'archives')==old


@pytest.mark.parametrize('issued', ['usd'], indirect=True)
def test_closed_foreign_expense_reissues_in_book_currency(issued):
    root, client = issued
    path, ready = preview(client, root, catchup(client, 'single'))
    assert [Decimal(row['diff']['assets']) for row in ready['preview']['months']] == [-20, -20]
    checked(client.post(path+'/execute', json=confirmation(ready)), 202)
    wait(client, root, path, 'completed')
    for month, old, new in [(MARCH, 198, 178), (APRIL, 194, 174)]:
        for version, amount in [('v1', old), ('v2', new)]:
            report = close_archive.replay_statements(root / 'archives' / month / version)
            assert report['functional_currency'] == 'USD'
            assert report['bs']['a_cny'] == amount
            assert report['bs']['check'] == 0
