"""Only synthetic ledgers, statements and failure injection."""
from io import BytesIO
from pathlib import Path

import pytest

from core import community_statements as csv
from core.adapters import csv_trials, registration_store as store
from core.application import managed_accounts
from test_community_pipeline import client_for
from test_confirmed_csv import URL, SAMPLE, SAVINGS

pytestmark = pytest.mark.usefixtures('data_home')
MULTI = (b'Account;Date;Type;Reference;Description;Amount;Account Currency;Original Currency;I;J;K\n'
         b'A;17-08-2026;X;A1;Shop;-7.00;EUR;USD;;;\nA;18-08-2026;X;A2;Refund;3.25;USD;EUR;;;\n')
KEY = 'trial-firefly-aaff45b22910'


def book(root):
    client = client_for(root)
    path = root / 'config/policy.yaml'
    path.write_text(path.read_text().replace('[CNY]', '[CNY, HKD, USD, EUR, SGD]'))
    return client


def request(client, data=SAMPLE, token=None, *, key=SAVINGS, name='示例', **kw):
    if 'channel' in kw:
        fields = dict(file=(BytesIO(data), 'test.pdf'))
    else:
        fields = dict(format_id=key, digest=csv_trials.DIGEST, product='deposit', encoding='utf-8-sig',
                      decimal='.', file=(BytesIO(data), 'test.csv'))
        if key != KEY:
            fields['currency'] = 'SGD'
    if 'account_id' not in kw:
        fields['name'] = name
    if token:
        fields['preview_token'] = token
    return client.post(URL + ('/registration-confirm' if token else '/registration-preview'), data={**fields, **kw})


def snapshot(root):
    return {path.relative_to(root):path.read_bytes() for path in root.rglob('*')
            if path.is_file() and path.name != 'facts.seq'}


def test_register_and_following_month(tmp_path):
    client = book(tmp_path)
    before = snapshot(tmp_path)
    data = SAMPLE + b'01/07/2026,Earlier,-17.00,\n'
    preview = request(client, data)
    assert preview.status_code == 200, preview.json
    assert preview.json['months'] == ['2026-07', '2026-08']
    assert preview.json['statement_summary']['outside_month_count'] == 1
    token = preview.json['preview_token']
    for changed in (dict(name='修改'), dict(month='2026-07'), dict(currency='USD')):
        assert request(client, data, token, **changed).status_code >= 400
    assert request(client, data + SAMPLE, token).status_code == 409
    assert request(client, data, token, account_id='acct-0001').status_code >= 400
    assert request(client, b'wrong').status_code == 400
    assert snapshot(tmp_path) == before
    result = request(client, data, token, month='2026-08')
    assert result.status_code == 201, result.json
    owner = result.json['account_id']
    assert csv.stored(tmp_path)[owner]['currency'] == 'SGD'
    assert request(client, data, token).status_code == 409
    assert request(client, data, name='Another').status_code == 409
    assert len(managed_accounts.records(tmp_path)) == 1
    original = client.get('/api/uploads/2026-08').json['managed_sources'][0]
    assert original['original'] and not original['blocking']
    url = '/api/uploads/2026-09'
    def send(token=None):
        fields = dict(file=(BytesIO(SAMPLE.replace(b'/08/', b'/09/')), 'new.csv'), account_id=owner, channel='csv_local')
        if token:
            return client.post(url, data=dict(fields, preview_token=token))
        return client.post(url+'/statement-preview', data=dict(fields, preview_mode='review'))
    view = send().json
    assert view['entries'][0]['currency'] == 'SGD'
    assert send(view['preview_token']).status_code == 201


@pytest.mark.parametrize('product,root', [('deposit', 'Assets'), ('credit_card', 'Liabilities')])
def test_td_shared_layout_requires_the_chosen_product(tmp_path, product, root):
    client = book(tmp_path)
    data = b'08/17/2026,Lunch,15.00,,220.00\n08/18/2026,Refund,,3.25,223.25\n'
    key = 'trial-bank2ynab-38c259ab1fea'
    assert request(client, data, key=key, product='').status_code == 400
    preview = request(client, data, key=key, product=product)
    assert preview.status_code == 200, preview.json
    assert preview.json['product'] == product
    assert not preview.json.get('format_conflicts')
    token = preview.json['preview_token']
    other = 'credit_card' if product == 'deposit' else 'deposit'
    assert request(client, data, token, key=key, product=other).status_code == 409
    saved = request(client, data, token, key=key, product=product)
    assert saved.status_code == 201, saved.json
    row, = [r for r in client.get('/api/setup?view=accounts').json['accounts']
            if r['id'] == saved.json['account_id']]
    assert row['beancount_accounts'][0].startswith(root + ':Managed:')


def test_native(tmp_path):
    client = book(tmp_path)
    data = Path(__file__).with_name('fixtures').joinpath('hsbc_sample.pdf').read_bytes()
    args = dict(channel='hsbc', tail='1234')
    before = snapshot(tmp_path)
    assert request(client, data, channel='za', tail='1111').status_code >= 400
    preview = request(client, data, **args)
    assert preview.status_code == 200, preview.json
    assert set(preview.json['currencies']) == {'HKD', 'USD'}
    assert snapshot(tmp_path) == before
    saved = request(client, data, preview.json['preview_token'], **args)
    assert saved.status_code == 201, saved.json
    owner = saved.json['account_id']
    row, = [r for r in client.get('/api/setup?view=accounts').json['accounts'] if r['id']==owner]
    assert set(row['directory']['currencies']) == {'HKD', 'USD'} and row['registration_channel']=='hsbc'
    assert client.patch('/api/accounts/id/'+owner, json={'name': 'Salary'}).status_code == 200
    setup = client.get('/api/setup?view=accounts').json
    renamed = next(a for a in setup['accounts'] if a['id'] == owner)
    assert renamed['name'] == 'Salary' and renamed['beancount_accounts'] == row['beancount_accounts']
    assert renamed['bank'] == dict(name='汇丰香港', name_en='HSBC Hong Kong', tail='1234')
    monthly = client.get('/api/uploads/2026-09').json['channels']
    upload = next(r for r in monthly if r.get('registration_channel') == 'hsbc' and r['account_id'] == owner)
    assert upload['bank'] == renamed['bank'] and upload['name'] == 'Salary'
    fields = dict(channel='hsbc', account_id=owner)
    assert request(client, data, **fields, month='2026-08').status_code == 409
    assert request(client, data, **fields, month='2026-09').status_code >= 400
    assert client.post('/api/uploads/2026-09', data=dict(fields, file=(BytesIO(data),'wrong.pdf'))).status_code >= 400
    changed = data + b'\n'
    again = request(client, changed, **fields, month='2026-08')
    assert again.status_code == 200, again.json
    assert request(client, changed, again.json['preview_token'], **fields, month='2026-08').status_code == 409
    result = request(client, changed, again.json['preview_token'], **fields, month='2026-08',
                     replace_version=again.json['replace_version'])
    assert result.status_code == 201, result.json


def test_multi(tmp_path, monkeypatch):
    client = book(tmp_path)
    view = request(client, MULTI, key=KEY)
    assert view.status_code == 200, view.json
    assert view.json['currencies'] == ['EUR', 'USD']
    assert view.json['statement_summary']['currency'] is None and 'inflow' not in view.json['statement_summary']
    options = dict(confirm_format_id=KEY) if view.json.get('format_conflicts') else {}
    result = request(client, MULTI, view.json['preview_token'], key=KEY, **options)
    assert result.status_code == 201, result.json
    owner = result.json['account_id']
    source, = client.get('/api/uploads/2026-08').json['managed_sources']
    assert source['currencies'] == ['EUR','USD'] and source['original'] and not source['blocking'], source
    rows = client.get('/api/months/2026-08/reconciliation').json['accounts']
    assert {r['currency'] for r in rows} == {'EUR','USD'}
    for unit in ('USD', 'EUR'):
        settings = client.get('/api/setup?view=accounts').json['managed_accounts']
        payload = dict(account_id=owner, currency=unit, request_id=unit, rev=settings['rev'], opening_balance='0')
        result = client.put('/api/setup/managed-accounts/opening', json=payload)
        assert result.status_code == 200, result.json
        assert result.json['currency'] == unit and result.json['opening_balance'] == '0'
    from importers.community_csv import Importer
    path = tmp_path/'imports/2026-08'/source['original']['name']
    importer = Importer(tmp_path, '2026-08', dict(id='csv_local', name='Demo'), {})
    assert importer.identify(path)
    txns = importer.extract(path)
    assert [txn.postings[0].units.currency for txn in txns] == ['EUR','USD']
    from scripts import close_month
    monkeypatch.setattr(close_month, 'ROOT', tmp_path)
    close_month.stage_extract('2026-08')
    assert len(client.get('/api/queue/2026-08').json['groups']) == 2
    url = '/api/uploads/2026-09'
    def check(data):
        return client.post(url+'/statement-preview', data=dict(account_id=owner, channel='csv_local',
                           preview_mode='review', file=(BytesIO(data), 'next.csv')))
    after = MULTI.replace(b'-08-', b'-09-')
    assert check(after.replace(b'A;',b'B;')).status_code == 400
    assert check(after.replace(b'USD',b'GBP')).status_code == 400
    assert check(after.replace(b'Account Currency', b'Original Unit')).status_code == 400
    only = after.splitlines(keepends=True)
    result = check(only[0] + only[2])
    assert result.status_code == 200 and result.json['currencies'] == ['USD'], result.json
    assert result.json['currency_mode'] == 'single' and result.json['statement_summary']['currency'] == 'USD'
    result = check(after)
    assert result.status_code == 200 and result.json['currencies'] == ['EUR', 'USD']
    assert client.post(url, data=dict(account_id=owner, channel='csv_local', file=(BytesIO(after),'next.csv'),
                                      preview_token=result.json['preview_token'])).status_code == 201


def test_rollback(tmp_path, monkeypatch):
    client = book(tmp_path)
    before = snapshot(tmp_path)
    view = request(client).json
    write = store.json_files.atomic_bytes
    def fail_after(path, data):
        write(path, data)
        if path == tmp_path/store.RECEIPTS:
            raise OSError('interrupted')
    monkeypatch.setattr(store.json_files, 'atomic_bytes', fail_after)
    result = request(client, token=view['preview_token'])
    assert result.status_code == 409, result.json
    assert snapshot(tmp_path) == before


def test_conflict_and_foreign_ledger(tmp_path):
    first,second = book(tmp_path/'one'),book(tmp_path/'two')
    data = b'Date,Details,Debit,Credit,Reference\n17/08/2026,Shop,7.00,,A\n18/08/2026,Refund,,3.25,B\n'
    key = 'trial-bank2ynab-a27400f956f2'
    response = request(first, data, key=key)
    token = response.json['preview_token']
    assert response.json['format_conflicts']
    assert request(first, data, token, key=key).json['field'] == 'confirm_format_id'
    assert request(second, data, token, key=key, confirm_format_id=key).status_code == 409
    assert request(first, data, token, key=key, confirm_format_id='trial-firefly-6548d102b402').status_code == 409
    assert not managed_accounts.records(tmp_path/'one') and not managed_accounts.records(tmp_path/'two')
    assert request(first, data, token, key=key, confirm_format_id=key).status_code == 201


def test_concurrent_confirmation(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    first = book(tmp_path)
    token = request(first).json['preview_token']
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(lambda _: request(first.application.test_client(), token=token).status_code, range(2)))
    assert sorted(codes) == [201, 409]
    assert len(managed_accounts.records(tmp_path)) == len(csv.stored(tmp_path)) == 1
    assert len(list((tmp_path/'imports').rglob('*.csv'))) == 1


def test_abrupt_interruption_and_resume(tmp_path, monkeypatch):
    client = book(tmp_path)
    view = request(client).json
    before = snapshot(tmp_path)
    write = store.json_files.atomic_bytes
    def stop(path, data):
        write(path, data)
        if path == tmp_path/'config/accounts-registry.yaml':
            raise OSError('simulated interruption')
    with monkeypatch.context() as patch:
        patch.setattr(store.json_files, 'atomic_bytes', stop)
        patch.setattr(store, 'recover', lambda root: None)
        assert request(client, token=view['preview_token']).status_code == 409
    assert (tmp_path/store.JOURNAL).exists()
    assert client.get('/api/uploads/2026-08').status_code == 200
    assert snapshot(tmp_path) == before
    assert not (tmp_path/'imports/2026-08').exists()
    assert request(client, token=request(client).json['preview_token']).status_code == 201


@pytest.mark.parametrize('bad', [
    MULTI.replace(b'Account Currency', b'Currency'),
    MULTI.replace(b'Account Currency', b'Purchase Currency'),
    MULTI.replace(b'Account Currency', b'Balance Currency').replace(b'Original Currency', b'Account Currency'),
    MULTI.replace(b'A;18-', b'B;18-'),
    MULTI.replace(b'USD', b'XXX'),
    MULTI.replace(b'USD', b'GBP'),
    MULTI.replace(b'Account Currency', b'Transaction Currency').replace(b'USD', b'EUR'),
])
def test_unsupported_or_ambiguous_units_leave_nothing(tmp_path, bad):
    client = book(tmp_path)
    before = snapshot(tmp_path)
    assert request(client, bad, key=KEY).status_code == 400
    assert snapshot(tmp_path) == before


def test_single_settlement_column_and_original_currency(tmp_path):
    client = book(tmp_path)
    data = MULTI.replace(b'USD;EUR', b'EUR;JPY')
    view = request(client, data, key=KEY)
    assert view.status_code == 200, view.json
    assert view.json['currencies'] == ['EUR'] and view.json['currency_mode'] == 'single'
    assert view.json['statement_summary']['currency_source'] == 'file'
    assert {r['currency'] for r in view.json['entries']} == {'EUR'}
    assert request(client, data, key=KEY, currency='JPY').status_code == 400


def test_untrusted_second_projection_cannot_change_evidence(tmp_path, monkeypatch):
    from core.adapters import csv_service
    client = book(tmp_path)
    before = snapshot(tmp_path)
    inspect = csv_service.inspect_export
    def tamper(template, data, **kwargs):
        header, facts = inspect(template, data, **kwargs)
        if template['columns']['description'] == 6:
            facts['transactions'][0]['account_delta'] = '7.00'
        return header, facts
    monkeypatch.setattr(csv_service, 'inspect_export', tamper)
    assert request(client, MULTI, key=KEY).status_code == 400
    assert snapshot(tmp_path) == before


def test_monthly_native_and_converted_totals(tmp_path, monkeypatch):
    from decimal import Decimal
    from core import close_archive
    from scripts import close_month
    from test_community_pipeline import review
    from test_account_reconciliation import read, payload, write

    root = tmp_path/'synthetic'
    client = book(root)
    monkeypatch.setattr(close_month, 'ROOT', root)
    path = root/'accounts.bean'
    path.write_text(path.read_text().replace(' CNY\n', ' CNY,EUR,USD\n'))
    (root/'prices.bean').write_text('2026-07-31 price USD 7 CNY\n2026-07-31 price EUR 8 CNY\n'
                                   '2026-08-31 price USD 7 CNY\n2026-08-31 price EUR 8 CNY\n')
    raw = MULTI.replace(b'Refund;3.25', b'Train;-3.25')
    view = request(client, raw, key=KEY).json
    options = dict(confirm_format_id=KEY) if view.get('format_conflicts') else {}
    reply = request(client, raw, view['preview_token'], key=KEY, **options)
    assert reply.status_code == 201, reply.json
    owner = reply.json['account_id']
    for unit in ('EUR', 'USD'):
        managed = client.get('/api/setup?view=accounts').json['managed_accounts']
        result = client.put('/api/setup/managed-accounts/opening', json=dict(
            account_id=owner, currency=unit, request_id=unit, rev=managed['rev'], opening_balance='20'))
        assert result.status_code == 200, result.json
    close_month.stage_extract('2026-08')
    review(client, 'Expenses:Food')
    close_month.stage_apply('2026-08')
    state = read(client)
    assert not state['complete']
    balances = {row['currency']: Decimal(row['book_balance']) for row in state['accounts']}
    assert balances == {'EUR': Decimal('13'), 'USD': Decimal('16.75')}
    for unit in ('USD', 'EUR'):
        row, = [r for r in state['accounts'] if r['currency'] == unit]
        state = write(client, payload(row, str(balances[unit]), 'complete'))
        assert state['complete'] == (unit == 'EUR')
    report = client.get('/api/statements?month=2026-08')
    assert report.status_code == 200, report.json

    assert report.json['bs']['a_cny'] == 321.25 and report.json['bs']['check'] == 0
    assert report.json['is']['exp_total'] == 78.75
    close_month.stage_close('2026-08', offline=True)
    issued = root/'archives/2026-08/v1'
    assert close_archive.verify(issued) == []
    assert close_archive.replay_statements(issued)['bs']['a_cny'] == 321.25
