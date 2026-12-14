"""Selected facts never become documentary identity. Only synthetic books and statements."""
from io import BytesIO
from pathlib import Path
from hashlib import sha256
import json
import pytest

import yaml

from core import community_statements as csv, uploads
from core.application import upload_commands
from core.contracts.statement_csv import StatementError
from importers.assembly import make_import_run
from importers.scoped import parse_part
from test_community_pipeline import BANK, client_for
from community_fixtures import synthetic_institutions

pytestmark = pytest.mark.usefixtures("synthetic_institutions")


MONTH = '2026-01'
URL = '/api/uploads/' + MONTH
BASE = Path(__file__).resolve().parents[1] / 'incake_connectors/connectors'
CARD = 'Liabilities:User:Card'
SECOND = 'Assets:Manual:Second'


def make(root):
    c = client_for(root)
    p = root / 'accounts.bean'
    p.write_text(p.read_text().replace(f'{BANK} CNY', f'{BANK} CNY, USD') + f'''
2026-01-01 open {SECOND} USD
  cn_l1: "银行存款"
  cn_l2: "合成结算户"
2026-01-01 open {CARD} USD
  cn_l1: "其他应付款"
  cn_l2: "合成信用卡"
  account_product: "credit_card"
''')
    p = root / 'config/policy.yaml'
    p.write_text(p.read_text().replace('currencies: [CNY]', 'currencies: [CNY, USD]'))
    accounts = c.get('/api/setup?view=accounts').json['accounts']
    ids = {a: r['id'] for r in accounts for a in r['beancount_accounts']}
    return c, ids


def sample(key):
    return (BASE/key/'fixtures/sample.csv').read_bytes()


def post(client, key, *, owner=None, data=None, currency=None, identity=None, mapping=None, token=None,
         month=MONTH, name='statement.csv', **extra):
    fields = dict(file=(BytesIO(data if data is not None else sample(key)), name),
                  channel='csv_'+key.replace('-', '_'), **extra)
    if owner is not None:
        fields['account_id'] = owner
    if identity is not None:
        fields['identity'] = identity
    if currency is not None:
        fields['currency'] = currency
    if mapping is not None:
        fields['mapping'] = (BytesIO(mapping),'mapping.json')
    if token is None:
        fields['preview_mode'] = 'review'
    else:
        fields['preview_token'] = token
    return client.post('/api/uploads/' + month + ('/statement-preview' if token is None else ''), data=fields)


@pytest.mark.parametrize('key,target,identity,currency,positive,negative',[
    ('harbor-deposit',BANK,None,'USD','120.00','8.50'),
    ('harbor-card',CARD,None,'USD','100.00','100.00'),
    ('harbor-identified',BANK,'DEMO-H','USD','45.00','3.75'),
    ('harbor-currency',BANK,None,'USD','85.00','19.50'),
])
def test_new_formats_from_preview_to_worker(tmp_path,key,target,identity,currency,positive,negative):
    c, ids = make(tmp_path)
    options = c.get(URL).json['community_csv']['formats']
    fmt, = [d for d in options if d['format_id']==key]
    assert fmt['identity_required'] == bool(identity)
    assert fmt['currency_required'] == (key != 'harbor-currency')
    assert fmt['product'] == ('credit_card' if target==CARD else 'deposit')
    assert {r['account_id'] for r in fmt['accounts']}==({ids[CARD]} if target == CARD else {ids[BANK],ids[SECOND]})
    view = post(c,key,currency=currency)
    assert view.status_code == 200 and not view.json['can_save'] and 'preview_token' not in view.json
    assert not (tmp_path/csv.BINDING_FILE).exists()
    inputs = dict(owner=ids[target],currency=currency,identity=identity)
    result = post(c,key,**inputs)
    assert result.status_code==200, result.json
    assert result.json['can_save'] and result.json['account_id']==ids[target]
    assert result.json['statement_summary']['inflow']==positive
    assert result.json['statement_summary']['outflow']==negative
    assert not result.json['statement_summary']['complete']
    assert not (tmp_path/csv.BINDING_FILE).exists()
    assert 'description' not in result.json['preview_rows'][0]
    assert post(c,key,token='',**inputs).status_code==409
    saved=post(c,key,token=result.json['preview_token'],**inputs)
    assert saved.status_code==201, saved.json
    assert saved.json['statement_summary']==result.json['statement_summary']
    b=csv.stored(tmp_path)[ids[target]]
    assert (b['identity_digest'] is not None)==bool(identity)
    assert (tmp_path/csv.BINDING_FILE).read_text().find('DEMO-H')<0
    path=tmp_path/'imports'/MONTH/saved.json['name']
    assert path.read_bytes()==sample(key)
    assert csv.read_statement(tmp_path,MONTH,fmt['id'],ids[target],path)[1]['identity_evidence']==identity
    group,=parse_part(dict(month=MONTH,channel_id=fmt['id'],account_id=ids[target],kind='file',paths=[str(path)]),
                      make_import_run(tmp_path,MONTH,selected_channel=fmt['id']))['groups']
    assert group['account']==target and len(group['entries'])==len(result.json['preview_rows'])
    row,=[row for row in c.get(URL).json['channels'] if row['id']==fmt['id']]
    assert row['account_id']==ids[target] and row['statement_summary']==saved.json['statement_summary']


def test_first_confirm_is_locked_to_account_book_and_content(tmp_path):
    a, ids=make(tmp_path/'a')
    b, other=make(tmp_path/'b')
    assert ids[BANK]==other[BANK]
    key='harbor-deposit'
    selected=dict(owner=ids[BANK],currency='USD')
    token=post(a,key,**selected).json['preview_token']
    for client,change in [(a,dict(owner=ids[SECOND])),(a,dict(currency='CNY')),
                          (a,dict(data=sample(key).replace(b'Paper',b'Books'))),(b,{})]:
        assert post(client,key,token=token,**{**selected,**change}).status_code==409
    assert not any(tmp_path.glob('*/config/community-statements.json'))
    saved=post(a,key,token=token,**selected)
    assert saved.status_code==201
    preview=post(a,key,owner=ids[SECOND],currency='USD')
    assert post(a,key,owner=ids[SECOND],currency='USD',name='other.csv',
                token=preview.json['preview_token']).status_code==409
    assert set(csv.stored(tmp_path/'a'))=={ids[BANK]}
    assert not csv.stored(tmp_path/'b')


def test_unbound_inputs_and_empty_selected_month_are_read_only(tmp_path):
    c, ids=make(tmp_path)
    owner=ids[BANK]
    assert post(c,'harbor-deposit',owner=owner).status_code==400
    assert post(c,'harbor-currency',owner=owner,currency='CNY').status_code==400
    assert post(c,'harbor-card',owner=owner,currency='USD').status_code==400
    assert post(c,'harbor-identified',owner=owner,identity='other',currency='USD').status_code==400
    assert post(c,'harbor-deposit',owner=owner,identity='fake',currency='USD').status_code==400
    raw=sample('harbor-identified').replace(b'DEMO-H',b'')
    assert post(c,'harbor-identified',data=raw,owner=owner,identity='DEMO-H',currency='USD').status_code==400
    raw=sample('harbor-deposit').replace(b'2026-01-',b'2026-02-')
    result=post(c,'harbor-deposit',owner=owner,currency='USD',data=raw)
    assert result.status_code==200 and not result.json['can_save'] and 'preview_token' not in result.json
    assert result.json['statement_summary']['transaction_count']==0
    assert result.json['statement_summary']['outside_month_count']==2
    assert not result.json['preview_rows']
    assert post(c,'harbor-deposit',owner=owner,currency='USD',data=raw,token='0'*64).status_code==400
    assert not (tmp_path/csv.BINDING_FILE).exists()


def test_local_mapping_survives_deletion_of_draft(tmp_path):
    c,ids=make(tmp_path)
    raw=(BASE/'harbor-deposit/mapping.json').read_bytes().replace(b'harbor-deposit',b'synthetic-only')
    payload=dict(owner=ids[BANK],data=sample('harbor-deposit'),currency='USD',mapping=raw)
    preview=post(c,'local',**payload)
    assert preview.status_code==200,preview.json
    token=preview.json['preview_token']
    assert post(c,'local',token=token,**{**payload,'mapping':raw+b' '}).status_code==409
    assert post(c,'local',token=token,**{**payload,'mapping':b'{"script":"never"}'}).status_code==400
    saved=post(c,'local',token=token,**payload)
    assert saved.status_code==201,saved.json
    assert saved.json['statement_summary']['mapping_sha256']==sha256(raw).hexdigest()
    path=tmp_path/'imports'/MONTH/saved.json['name']
    payload.pop('mapping')
    assert post(c,'local',**payload).json['can_save']
    assert csv.read_statement(tmp_path,MONTH,'csv_local',ids[BANK],path)[1]['identity_evidence'] is None
    assert c.get(URL).json['channels'][0]['uploaded']
    group,=parse_part(dict(month=MONTH,channel_id='csv_local',account_id=ids[BANK],kind='file',paths=[str(path)]),
                      make_import_run(tmp_path,MONTH,selected_channel='csv_local'))['groups']
    assert group['account']==BANK and len(group['entries'])==2
    manifest=path.parent/uploads.MANIFEST_NAME
    doc=yaml.safe_load(manifest.read_bytes())
    del doc['files'][path.name]['statement_summary']['binding_digest']
    manifest.write_text(yaml.safe_dump(doc))
    with pytest.raises(StatementError):
        csv.read_statement(tmp_path,MONTH,'csv_local',ids[BANK],path)


def test_first_binding_rollback_preserves_neighbors(tmp_path,monkeypatch):
    c,ids=make(tmp_path)
    key='harbor-deposit'
    first=dict(owner=ids[SECOND],currency='USD')
    assert post(c,key,token=post(c,key,**first).json['preview_token'],**first).status_code==201
    previous=(tmp_path/csv.BINDING_FILE).read_bytes()
    next_upload=dict(owner=ids[BANK],currency='USD',data=sample(key).replace(b'Paper',b'Books'))
    token=post(c,key,**next_upload).json['preview_token']
    def fail(*a,**kw):
        raise OSError('synthetic receipt write failure')
    monkeypatch.setattr(upload_commands,'_publish_statement',fail)
    with pytest.raises(OSError,match='synthetic receipt'):
        post(c,key,token=token,**next_upload)
    assert (tmp_path/csv.BINDING_FILE).read_bytes()==previous
    assert len(list((tmp_path/'imports'/MONTH).glob('*.csv')))==1


def positional(**changes):
    mapping = dict(id='local-ledger', revision=1, product='deposit', encoding='utf-8',
                   delimiter=',', date='YMD', decimal='.',
                   layout=dict(header=['Account','IBAN','Date','Amount','Memo'], width=5,
                               skip=0,footer=0,reverse=False),
                   columns=dict(identity=0,identity_check=1,booking_date=2,delta=3,description=4))
    return json.dumps({**mapping,**changes}).encode()


def test_two_identity_columns_are_preview_only(tmp_path):
    c, ids=make(tmp_path)
    data=b'Account,IBAN,Date,Amount,Memo\nA,CODE,2026-01-25,-2,Shop\nA,CODE,2026-01-25,-2,Shop\n'
    fields=dict(currency='USD',mapping=positional(),data=data)
    result=post(c,'local',**fields)
    assert result.status_code==200, result.json
    assert result.json['statement_summary']['outflow']=='4'
    assert not result.json['can_save'] and 'preview_token' not in result.json
    assert post(c,'local',**{**fields, 'data':data.replace(b',CODE,', b',OTHER,', 1)}).status_code==400
    bound=dict(**fields,owner=ids[BANK],identity='A')
    assert not post(c,'local',**bound).json['can_save']
    assert post(c,'local',**bound,token='0'*64).status_code==400
    assert not csv.stored(tmp_path)


def test_local_booking_date_reverse_no_header_old_versions_and_same_amount(tmp_path):
    c, ids=make(tmp_path)
    # Purchase date and posting date differ. Preserve both equal movements.
    raw=b'preamble\n31/12/2025,01/01/2026,Shop,4.40\n31/12/2025,01/01/2026,Shop,4.40\nfooter\n'
    mapping=positional(date='DMY', layout=dict(header=None,width=4,skip=1,footer=1,reverse=True),
                       columns=dict(booking_date=1,description=2,delta=3))
    fields=dict(owner=ids[BANK],currency='USD',mapping=mapping,data=raw)
    result=post(c,'local',**fields)
    assert result.status_code==200, result.json
    assert result.json['preview_rows']==[
        dict(row=n,booking_date='2026-01-01',account_delta='-4.40') for n in (2,3)]
    assert 'preview_token' not in post(c,'local',**fields,month='2026-02').json
    saved=post(c,'local',**fields,token=result.json['preview_token'])
    assert saved.status_code==201, saved.json
    current=post(c,'local',**fields).json
    retry=post(c,'local',**fields,token=current['preview_token'],name='renamed.csv')
    assert retry.json['unchanged'] and retry.json['version']==saved.json['version']
    assert post(c,'local',**{**fields,'mapping':mapping+b' '}).status_code==400
    path=tmp_path/csv.BINDING_FILE
    doc=json.loads(path.read_bytes())
    assert doc['version']==2
    doc['accounts'][ids[BANK]]['currency']='CNY'
    path.write_text(json.dumps(doc))
    assert not c.get(URL).json['complete']
    with pytest.raises(StatementError):
        csv.read_statement(tmp_path,MONTH,'csv_local',ids[BANK],tmp_path/'imports'/MONTH/saved.json['name'])


@pytest.mark.parametrize('column,value', [('Currency','EUR'), ('IBAN','OTHER'), ('本方账号','OTHER')])
def test_explicit_scope_column_cannot_be_skipped_by_a_draft(tmp_path, column, value):
    client, ids = make(tmp_path)
    header = ['Date', 'Amount', 'Memo', column]
    mapping = positional(layout=dict(header=header, width=4, skip=0, footer=0, reverse=False),
                         columns=dict(booking_date=0, delta=1, description=2))
    data = (','.join(header) + f'\n2026-01-04,-2,Shop,{value}\n').encode()
    selection = dict(owner=ids[BANK], currency='USD', data=data, mapping=mapping)
    view = post(client, 'local', **selection)
    assert view.status_code == 200 and not view.json['can_save']
    assert 'preview_token' not in view.json
    assert post(client, 'local', **selection, token='0'*64).status_code == 400
    assert not csv.stored(tmp_path)
