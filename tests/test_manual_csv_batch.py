"""Only invented statements and isolated Flask books."""
from io import BytesIO
import json
import pytest

from core.composition.ledger_queries import queries
from community_fixtures import synthetic_institutions
from test_community_pipeline import client_for, MONTH, BANK

PATH = '/api/entries/manual-csv'
FILE = b'Date,Description,Amount\n2026-08-01,Bistro,-10\n2026-08-01,Bistro,-10\n'
EXPENSE = [dict(row=i,kind='expense',category='Expenses:Food') for i in (2,3)]


def fixture(root):
    client=client_for(root)
    with (root/'accounts.bean').open('a') as stream:
        stream.write('''2026-01-01 open Liabilities:My:Card CNY
  cn_l1: "其他应付款"
  cn_l2: "Synthetic card"
  account_product: "credit_card"
2026-01-01 open Income:Service CNY
  cn_l1: "其他收入"
  cn_l2: "Service"
''')
    res=client.get(PATH+'/options?month='+MONTH)
    assert res.status_code==200,res.json
    found={r['product']:r['account_id'] for r in res.json['accounts']}
    assert set(found)=={'deposit','credit_card'},res.json
    return client,found


def send(book,decisions=None,*,data=FILE,token=None,product='deposit',name='manual.csv',**changes):
    client,ids=book
    form=dict(account_id=ids[product],currency='CNY',month=MONTH,product=product,
              file=(BytesIO(data),name),decisions=json.dumps(decisions or []))
    if token is not None:
        form.update(preview_token=token,confirmed='true')
    form.update(changes)
    return client.post(PATH+('/preview' if token is None else '/confirm'),data=form)


def test_manual_csv_preview_commit_and_retry(tmp_path):
    book=fixture(tmp_path)
    assert book[0].get(PATH+'/template?lang=en').data.decode('utf-8-sig')=='Date,Description,Amount\n'
    fresh=send(book)
    assert fresh.status_code==200,fresh.json
    assert fresh.json['mode']=='review' and all(r['duplicate'] for r in fresh.json['rows'])
    trial=send(book,EXPENSE)
    assert trial.status_code==200,trial.json
    token=trial.json['preview_token']
    assert token and not queries.entry_files.manual_index(tmp_path)
    assert send(book,EXPENSE,token=token,receipt_only='true').status_code==409
    result=send(book,EXPENSE,token=token)
    assert result.status_code==200,result.json
    assert result.json['mode']=='posted' and len(set(result.json['entry_ids']))==2
    for args in [dict(name='other.csv'),dict(receipt_only='true')]:
        retry=send(book,EXPENSE,token=token,**args)
        assert retry.status_code==200,retry.json
        assert retry.json['entry_ids']==result.json['entry_ids']
    assert len(queries.entry_files.manual_index(tmp_path))==2
    assert not (tmp_path/'config/community-statements.json').exists()


@pytest.mark.parametrize('closed',['2026-08','2026-09'])
def test_correction_only(tmp_path,monkeypatch,closed):
    book=fixture(tmp_path)
    monkeypatch.setattr(type(queries.month_reads),'has_issued',lambda self,root,m:m==closed)
    monkeypatch.setattr(type(queries.month_reads),'known_months',lambda self,root:[MONTH,'2026-09'])
    trial=send(book,EXPENSE)
    assert trial.status_code==200,trial.json
    assert trial.json['mode']=='correction' and trial.json['affected_months']==[closed]
    token=trial.json['preview_token']
    result=send(book,EXPENSE,token=token)
    assert result.status_code==200,result.json
    assert result.json['mode']=='draft' and result.json['correction_id']
    assert not queries.entry_files.manual_index(tmp_path)
    assert send(book,EXPENSE,token=token).json['correction_id']==result.json['correction_id']


def test_card_and_bank_semantics_no_bindings(tmp_path):
    book=fixture(tmp_path)
    data=b'Date,Description,Amount\n2026-08-01,Purchase,-100\n2026-08-03,Return,20\n2026-08-05,Paid,80\n'
    rows=[EXPENSE[0],dict(row=3,kind='refund',category='Expenses:Food'),dict(row=4,kind='transfer',to_account=BANK)]
    res=send(book,rows,data=data,product='credit_card')
    assert res.status_code==200,res.json
    assert 'income' not in [ch['kind'] for ch in res.json['rows'][1]['choices']]
    result=send(book,rows,data=data,product='credit_card',token=res.json['preview_token'])
    assert result.status_code==200,result.json
    refs=list(queries.entry_files.manual_index(tmp_path).values())
    balances={}
    for ref in refs:
        for leg in ref['txn'].postings:
            balances[leg.account]=balances.get(leg.account,0)+leg.units.number
    assert balances=={'Liabilities:My:Card':0,'Expenses:Food':80,BANK:-80}
    other=b'Date,Description,Amount\n2026-08-05,Paid,-80\n'
    retry=send(book,[dict(row=2,kind='transfer',to_account='Liabilities:My:Card')],data=other)
    assert retry.status_code==400 and retry.json['code']=='transfer_duplicate'
    assert len(queries.entry_files.manual_index(tmp_path))==3


def test_partial_failure_reuses_original_entry_receipts(tmp_path,monkeypatch):
    book=fixture(tmp_path)
    trial=send(book,EXPENSE).json['preview_token']
    commands=book[0].application.extensions["ledger.workspace_commands"]
    write=commands.create_entry
    calls=[]
    def fail(root,body):
        if not body.get('receipt_only'):
            calls.append(body['idempotency_key'])
            if len(calls)==2:
                raise OSError('interrupted')
        return write(root,body)
    from dataclasses import replace
    monkeypatch.setitem(book[0].application.extensions, "ledger.workspace_commands", replace(commands,create_entry=fail))
    first=send(book,EXPENSE,token=trial)
    assert first.status_code==409,first.json
    assert len(queries.entry_files.manual_index(tmp_path))==1
    lookup=send(book,EXPENSE,token=trial,receipt_only='true')
    assert lookup.status_code==409 and len(lookup.json['entry_ids'])==1
    assert len(queries.entry_files.manual_index(tmp_path))==1
    reopened=send(book,name='again.csv')
    assert reopened.status_code==200,reopened.json
    restored=reopened.json['recovery']
    assert restored==dict(completed_rows=[2],remaining_rows=[3],decisions=EXPENSE,reason='')
    assert reopened.json['preview_token']==trial
    assert len(queries.entry_files.manual_index(tmp_path))==1
    retry=send(book,restored['decisions'],token=reopened.json['preview_token'])
    assert retry.status_code==200,retry.json
    assert len(queries.entry_files.manual_index(tmp_path))==2


def test_other_book_changed_file_or_decisions_cannot_use_preview(tmp_path):
    first=fixture(tmp_path/'bookA')
    second=fixture(tmp_path/'bookB')
    token=send(first,EXPENSE).json['preview_token']
    for target,body,data in [(second,EXPENSE,FILE),(first,EXPENSE,FILE.replace(b'Bistro',b'Shop')),
                             (first,[EXPENSE[0],dict(row=3,kind='skip')],FILE)]:
        assert send(target,body,data=data,token=token).status_code==409
    assert not queries.entry_files.manual_index(tmp_path/'bookB')
    assert not queries.entry_files.manual_index(tmp_path/'bookA')


def test_changed_file_does_not_overwrite_history(tmp_path):
    book=fixture(tmp_path)
    trial=send(book,EXPENSE).json['preview_token']
    assert send(book,EXPENSE,token=trial).status_code==200
    modified=b'Date,Description,Amount\n2026-08-01,Bistro,-10\n2026-08-03,Meal,-3\n'
    queue=send(book,data=modified)
    assert [row['duplicate'] for row in queue.json['rows']]==[True,False]
    select=[dict(row=2,kind='skip'),EXPENSE[1]]
    token=send(book,select,data=modified).json['preview_token']
    assert send(book,select,token=token,data=modified).status_code==200
    assert len(queries.entry_files.manual_index(tmp_path))==3


def test_invalid_file_and_mixed_period_have_no_effect(tmp_path):
    book=fixture(tmp_path)
    for raw,code in [(FILE.splitlines()[0]+b'\n','empty'),(FILE+b'2026-09-03,Cafe,-10\n','mixed_month'),
                     (FILE.replace(b'-10',b'0'),'amount')]:
        result=send(book,data=raw)
        assert result.status_code==400 and result.json['code']==code,result.json
    assert not queries.entry_files.manual_index(tmp_path)


def test_issued_archive_and_original_binding_unchanged(tmp_path, synthetic_institutions):
    from test_community_pipeline import flow, SOUTH, SOUTH_CSV, sealed
    client,evidence=flow(tmp_path,SOUTH,SOUTH_CSV,'Expenses:Food')
    book=client,{'deposit':evidence['account_id']}
    before=sealed(tmp_path)
    binding=(tmp_path/'config/community-statements.json').read_bytes()
    prior={p:p.read_bytes() for p in (tmp_path/'ledger').rglob('*') if p.is_file()}
    preview=send(book,EXPENSE)
    assert preview.status_code==200 and preview.json['affected_months']==[MONTH],preview.json
    confirmation=send(book,EXPENSE,token=preview.json['preview_token'],reason='补记餐费')
    assert confirmation.status_code==200,confirmation.json
    assert confirmation.json['mode']=='draft'
    assert (tmp_path/'config/community-statements.json').read_bytes()==binding
    assert sealed(tmp_path)==before
    assert prior=={p:p.read_bytes() for p in (tmp_path/'ledger').rglob('*') if p.is_file()}


def test_draft_receipt_recovery_after_lost_response(tmp_path,monkeypatch):
    from scripts.manual_csv_routes import _Receipts
    book=fixture(tmp_path)
    monkeypatch.setattr(type(queries.month_reads),'has_issued',lambda self,root,m:m==MONTH)
    monkeypatch.setattr(type(queries.month_reads),'known_months',lambda self,root:[MONTH])
    token=send(book,EXPENSE).json['preview_token']
    original=_Receipts.save
    def fail(self,value):
        if value['complete']:
            raise OSError('lost response')
        return original(self,value)
    monkeypatch.setattr(_Receipts,'save',fail)
    assert send(book,EXPENSE,token=token).json['code']=='batch_uncertain'
    recovered=send(book,EXPENSE,token=token,receipt_only='true')
    assert recovered.status_code==200 and recovered.json['mode']=='draft',recovered.json
    assert len(list((tmp_path/'corrections/drafts').glob('cor-*.json')))==1
    assert not queries.entry_files.manual_index(tmp_path)


def test_period_change_invalidates_daily_preview(tmp_path,monkeypatch):
    book=fixture(tmp_path)
    trial=send(book,EXPENSE).json['preview_token']
    monkeypatch.setattr(type(queries.month_reads),'has_issued',lambda self,root,m:m=='2026-09')
    monkeypatch.setattr(type(queries.month_reads),'known_months',lambda self,root:[MONTH,'2026-09'])
    assert send(book,EXPENSE,token=trial).json['code']=='batch_stale'
    assert not queries.entry_files.manual_index(tmp_path)
    assert not (tmp_path/'corrections').exists()


def test_compare_reordered_changed_and_missing_never_removes(tmp_path):
    book=fixture(tmp_path)
    old=b'Date,Description,Amount\n2026-08-01,Lunch,-10\n2026-08-03,Book,-30\n2026-08-04,Fruit,-4\n'
    new=b'Date,Description,Amount\n2026-08-05,Taxi,-25\n2026-08-03,Book,-32\n2026-08-01,Lunch,-10.00\n'
    values=EXPENSE+[dict(row=4,kind='expense',category='Expenses:Food')]
    token=send(book,values,data=old).json['preview_token']
    first=send(book,values,token=token,data=old).json
    index=queries.entry_files.manual_index(tmp_path)
    preview=send(book,data=new).json
    assert preview['compare_batch_id']==first['batch_id']
    assert [row['comparison'] for row in preview['rows']]==['new','changed','same']
    assert preview['rows'][2]['candidates'][0]['row']==2
    assert preview['rows'][1]['candidates'][0]['amount']=='-30'
    assert [r['description'] for r in preview['missing']]==['Fruit']
    assert send(book,data=new,compare_batch_id='').json['missing']==[]
    selection=[EXPENSE[0],dict(row=3,kind='skip'),dict(row=4,kind='skip')]
    trial=send(book,selection,data=new,compare_batch_id=first['batch_id']).json
    added=send(book,selection,data=new,token=trial['preview_token'],compare_batch_id=first['batch_id'])
    assert added.status_code==200 and len(added.json['entry_ids'])==1
    now=queries.entry_files.manual_index(tmp_path)
    assert len(now)==4 and all(now[k]['chunk']==index[k]['chunk'] for k in index)
    more=send(book,data=FILE).json
    assert len(more['previous_batches'])==2 and more['compare_batch_id'] is None


def test_duplicate_candidates_never_guess_and_history_does_not_cross_books(tmp_path):
    original=fixture(tmp_path/'one')
    other=fixture(tmp_path/'two')
    token=send(original,EXPENSE).json['preview_token']
    receipt=send(original,EXPENSE,token=token).json
    changed=b'Date,Description,Amount\n2026-08-01,Bistro,-10\n'
    result=send(original,data=changed).json
    assert result['rows'][0]['comparison']=='ambiguous'
    assert [line['row'] for line in result['rows'][0]['candidates']]==[2,3]
    assert result['missing']==[]
    assert send(other,data=changed).json['previous_batches']==[]
    assert send(other,data=changed,compare_batch_id=receipt['batch_id']).status_code==409
    assert send(original,data=changed,product='credit_card',compare_batch_id=receipt['batch_id']).status_code==409


@pytest.mark.parametrize('changed',['period','journal'])
def test_partial_cannot_resume_after_changed_ledger(tmp_path,monkeypatch,changed):
    from dataclasses import replace
    book=fixture(tmp_path)
    token=send(book,EXPENSE).json['preview_token']
    commands=book[0].application.extensions['ledger.workspace_commands']
    def fail(root,body):
        if not body.get('receipt_only') and queries.entry_files.manual_index(root):
            raise OSError('interrupted')
        return commands.create_entry(root,body)
    with monkeypatch.context() as m:
        m.setitem(book[0].application.extensions,'ledger.workspace_commands',replace(commands,create_entry=fail))
        assert send(book,EXPENSE,token=token).json['code']=='batch_uncertain'
    assert len(queries.entry_files.manual_index(tmp_path))==1
    if changed=='period':
        monkeypatch.setattr(type(queries.month_reads),'has_issued',lambda self,root,m:m==MONTH)
        monkeypatch.setattr(type(queries.month_reads),'known_months',lambda self,root:[MONTH])
    else:
        commands.create_entry(tmp_path,dict(kind='expense',account_id=BANK,amount='30',currency='CNY',
                                             date='2026-08-05',category='Expenses:Food',note='Additional'))
    before=queries.entry_files.manual_index(tmp_path)
    for response in [send(book),send(book,EXPENSE,token=token)]:
        assert response.status_code==409 and response.json['code']=='batch_stale',response.json
    assert len(queries.entry_files.manual_index(tmp_path))==len(before)


@pytest.mark.parametrize('stop_after', [0, 1])
def test_interrupted_batch_blocks_account_and_issue_until_resumed(tmp_path, monkeypatch, stop_after):
    from dataclasses import replace
    from core import source_status
    from core.application import month_qualification
    from core.contracts.errors import CloseError
    from scripts import close_month
    from test_account_reconciliation import add, read, write, payload
    client=client_for(tmp_path)
    account=add(client, opening='100')
    other=add(client,key='other-bank')
    book=(client,{'deposit':account['account_id']})
    original=send(book,EXPENSE).json
    key='ledger.workspace_commands'
    commands=client.application.extensions[key]
    n=0
    def interrupt(root,body):
        nonlocal n
        if not body.get('receipt_only'):
            if n==stop_after:
                raise OSError('interrupted')
            n+=1
        return commands.create_entry(root,body)
    with monkeypatch.context() as m:
        m.setitem(client.application.extensions,key,replace(commands,create_entry=interrupt))
        assert send(book,EXPENSE,token=original['preview_token']).json['code']=='batch_uncertain'
    pending=read(client)
    assert not pending['complete'] and pending['manual_csv_pending']['code']=='manual_csv_pending'
    rows={r['account_id']:r for r in pending['accounts']}
    row=rows[account['account_id']]
    assert row['status']=='incomplete' and not row['can_confirm'] and not row['allowed_activities']
    assert rows[other['account_id']]['can_confirm']
    write(client,payload(row,str(100-stop_after*10),'complete' if stop_after else 'no_activity'),409)
    assert not write(client,payload(rows[other['account_id']]))['complete']
    assert not source_status.completeness(tmp_path,MONTH,queries=queries,for_admission=True)['can_close']
    assert 'manual_csv_pending' not in read(client,'/api/months/2026-07/reconciliation')
    september=read(client,'/api/months/2026-09/reconciliation')
    assert not september['complete'] and september['manual_csv_pending']['month']==MONTH
    with pytest.raises(CloseError):
        month_qualification.require_account_review(tmp_path,MONTH,queries=queries,publication=True)
    monkeypatch.setattr(close_month,'ROOT',tmp_path)
    with pytest.raises(CloseError):
        close_month.stage_close(MONTH,offline=True)
    with pytest.raises(CloseError):
        close_month.stage_close('2026-09',offline=True)
    assert not (tmp_path/'archives'/'2026-09'/'v1').exists()
    assert not (tmp_path/'archives'/MONTH/'v1').exists()
    restored=send(book).json
    assert restored['recovery']['remaining_rows']==[2,3][stop_after:]
    assert send(book,restored['recovery']['decisions'],token=restored['preview_token']).json['mode']=='posted'
    after=read(client)
    assert not after.get('manual_csv_pending')
    assert 'manual_csv_pending' not in read(client,'/api/months/2026-09/reconciliation')
    row=next(r for r in after['accounts'] if r['account_id']==account['account_id'])
    assert write(client,payload(row,'80','complete'))['complete']
    close_month.stage_close(MONTH,offline=True)
    assert (tmp_path/'archives'/MONTH/'v1').is_dir()


@pytest.mark.parametrize('lost', ['summary','last_ack'])
def test_final_missing_ack_is_recovered_by_exact_voucher_proofs(tmp_path,monkeypatch,lost):
    from core.adapters import manual_voucher_publication as manual
    from core.adapters.manual_csv_receipts import Receipts
    from scripts import close_month
    from test_account_reconciliation import add, read, write, payload
    client=client_for(tmp_path)
    account=add(client,opening='100')
    book=(client,{'deposit':account['account_id']})
    token=send(book,EXPENSE).json['preview_token']
    cls,method=(Receipts,'save') if lost=='summary' else (manual,'save_create')
    save=getattr(cls,method)
    n=0
    def interrupt(target,record):
        nonlocal n
        if record['complete']:
            n+=1
            if lost=='summary' or n==2:
                raise OSError('lost last acknowledgement')
        return save(target,record)
    with monkeypatch.context() as m:
        m.setattr(cls,method,interrupt)
        assert send(book,EXPENSE,token=token).json['code']=='batch_uncertain'
    view=read(client)
    assert 'manual_csv_pending' not in view
    retry=send(book,EXPENSE,token=token,receipt_only='true')
    assert retry.status_code==200 and len(retry.json['entry_ids'])==2,retry.json
    assert write(client,payload(view['accounts'][0],'80','complete'))['complete']
    monkeypatch.setattr(close_month,'ROOT',tmp_path)
    close_month.stage_close(MONTH,offline=True)
    assert send(book,EXPENSE,token=token,receipt_only='true').json['entry_ids']==retry.json['entry_ids']
    assert len(queries.entry_files.manual_index(tmp_path))==2
