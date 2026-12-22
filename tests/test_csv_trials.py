"""Synthetic formats only. Exercise the IPC contract independently of OS confinement."""
import csv
from decimal import Decimal
from hashlib import sha256
from io import BytesIO, StringIO
import json
import os
from pathlib import Path

import pytest

from core import community_statements
from core.adapters import csv_service, csv_trials, csv_worker
from core.application import statement_formats
from incake_connectors import check
from scripts import close_month
from test_community_credit import REFUND
from test_community_pipeline import BANK, MONTH, client_for
from test_csv_closing import FOOD, verify

PATH = '/api/statement-formats'
FORMATS = csv_trials.directory()['formats']
BATCH = os.environ.get('INCAKE_BATCH')


@pytest.fixture
def reader(monkeypatch):
    def exchange(payload):
        response = {'request': sha256(payload).hexdigest()}
        try:
            response['result'] = csv_worker.dispatch(json.loads(payload))
        except check.Invalid as exc:
            response['error'] = str(exc)
        return json.dumps(response).encode()
    monkeypatch.setattr(csv_service, '_exchange', exchange)


def form(f):
    out = dict(format_id=f['format_id'], digest=csv_trials.DIGEST,
               product='deposit', encoding='utf-8-sig', decimal='.')
    if f['needs_currency']:
        out['currency'] = 'EUR'
    if f['assumptions']:
        out['confirmed'] = 'yes'
    return out


def test_inventory_and_integrity(tmp_path, monkeypatch):
    assert len(FORMATS) == len({f['format_id'] for f in FORMATS}) == 180
    assert sum(f['has_header'] for f in FORMATS) == 143
    assert sum(bool(f['assumptions']) for f in FORMATS) == 4
    assert sum(f['protocol'] == 2 for f in FORMATS) == 35
    for f in FORMATS:
        assert 'product' not in f['template'] and 'header' not in f['template']['layout']
        assert check.date_protocol(f['template']['date']) == f['protocol']
    bad = tmp_path/'bad.json'
    bad.write_bytes(csv_trials.CATALOG.read_bytes() + b' ')
    monkeypatch.setattr(csv_trials, 'CATALOG', bad)
    with pytest.raises(ValueError, match='catalog'):
        csv_trials.directory()


def test_directory_keeps_td_links_and_routes_new_wise_accounts_to_native(tmp_path, reader, data_home):
    client = client_for(tmp_path)
    rows = client.get(PATH+'/trials').json['formats']
    by_id = {f['format_id']: f for f in rows}
    assert sum(f['can_import'] for f in rows) == 177
    alias, = [f for f in rows if f.get('alias_of')]
    shared = by_id[alias['alias_of']]
    assert alias['can_import'] and shared['can_import']
    def rules(item):
        return (item['has_header'], item['assumptions'], item['needs_currency'], item['protocol'],
                {k:v for k,v in item['template'].items() if k != 'id'})
    assert rules(alias) == rules(shared)
    wise = by_id['wise-timestamp']
    assert not wise['can_import'] and csv_trials.importable(wise)
    assert any(c['id'] == 'wise' for c in client.get('/api/catalog').json['channels'])
    fields = dict(form(wise), name='Wise', file=(BytesIO(b'test'), 'statement.csv'))
    preview = client.post(PATH+'/registration-preview', data=fields)
    assert preview.status_code == 400 and 'Wise' in preview.json['detail']
    assert not community_statements.stored(tmp_path)


def test_read_only_http(tmp_path, reader, data_home):
    client = client_for(tmp_path)
    listing = client.get(PATH+'/trials').json
    assert listing['ready'] is True
    item = next(f for f in listing['formats'] if f['format_id'] == 'sg-hsbc-savings')
    def preview(**extra):
        fields = dict(form(item), **extra)
        fields['file'] = (BytesIO(b'17/02/2026,Private,-7.00,\n18/02/2026,Refund,3.25,\n'), 'example.csv')
        return client.post(PATH+'/trial-preview', data=fields)
    reply = preview()
    assert reply.status_code == 200, reply.json
    assert reply.cache_control.no_store
    assert reply.json == dict(currency='EUR', count=2, inflow='3.25', outflow='7.00',
                              observed=dict(start='2026-02-17',end='2026-02-18'),
                              sample=[dict(row=1,booking_date='2026-02-17',account_delta='-7.00'),
                                      dict(row=2,booking_date='2026-02-18',account_delta='3.25')])
    for extra in [dict(account_id='x'),dict(digest='x'),dict(format_id='../x'),dict(currency=''),
                  dict(mapping='{}'),dict(product='unknown'),dict(preview_token='x')]:
        assert preview(**extra).status_code == 400
    assert not community_statements.stored(tmp_path)


def test_unavailable_worker_only_allows_browsing(monkeypatch):
    def unavailable(payload):
        raise OSError()
    monkeypatch.setattr(csv_service, '_exchange', unavailable)
    listing = statement_formats.trial_directory()
    assert not listing['ready'] and len(listing['formats']) == 180
    with pytest.raises(ValueError, match='service_unavailable'):
        csv_trials.read(form(FORMATS[0]), b'private')


def test_header_and_scope_guards(reader):
    conditional = next(f for f in FORMATS if f['assumptions'])
    fields = form(conditional)
    del fields['confirmed']
    with pytest.raises(ValueError, match='evidence'):
        csv_trials.read(fields, b'')
    row = next(f for f in FORMATS if f['locator']=='ar/BancoNacionArgentina/default.json')
    for head in [b'17/02/2026;A;3.25;B;C', b'D;D;Amount;B;C', b'X;Y;Z']:
        with pytest.raises(ValueError):
            csv_trials.read(form(row), head+b'\n18/02/2026;x;1.00;;\n')
    sample = b'Fecha;Detalle;Importe;Otra;Extra\n18/02/2026;Caf\xe9;1,25;;\n'
    result = statement_formats.trial_preview(dict(form(row),decimal=',',encoding='cp1252'),sample)
    assert result['inflow'] == '1.25'


def test_entire_catalog_reads_without_local_upstreams(reader):
    for item in FORMATS:
        m = item['template']
        layout = m['layout']
        text = StringIO()
        stream = csv.writer(text, delimiter=m['delimiter'])
        stream.writerows([['Intro']] * layout['skip'])
        if item['has_header']:
            stream.writerow([f'Export {i}' for i in range(layout['width'])])
        for n, debit in enumerate([True, True, False]):
            values = dict(booking_date=item['date_example'], currency='EUR',
                          description='Stationery' if debit else 'Reimbursement',
                          native_id=str(n), identity='TEST', identity_check='SECOND',
                          debit='7.00' if debit else '', credit='' if debit else '3.25')
            sign = '-' if debit != layout['reverse'] else ''
            values['delta'] = sign + ('7.00' if debit else '3.25')
            row = [''] * layout['width']
            for key, index in m['columns'].items():
                row[index] = values[key]
            stream.writerow(row)
        stream.writerows([['End']] * layout['footer'])
        summary = statement_formats.trial_preview(form(item), text.getvalue().encode())
        assert [row['booking_date'] for row in summary['sample']] == ['2026-02-17'] * 3
        assert [row['account_delta'] for row in summary['sample']] == ['-7.00', '-7.00', '3.25']
        assert (summary['inflow'], summary['outflow']) == ('3.25','14.00')


@pytest.mark.parametrize('item', FORMATS if BATCH else [], ids=lambda f:f['format_id'] if f else None)
def test_trial_and_closing(item, tmp_path, monkeypatch):
    folder = Path(BATCH)/item['format_id']
    data = (folder/'fixtures/sample.csv').read_bytes()
    expected = json.loads((folder/'fixtures/expected.json').read_bytes())
    assert csv_trials.read(form(item), data) == expected
    summary = statement_formats.trial_preview(form(item), data)
    assert (summary['count'], summary['inflow'], summary['outflow']) == (3, '3.25', '14.00')
    mapping = json.loads((folder/'mapping.json').read_bytes())
    columns = mapping['columns']
    # August is the open month in the synthetic CNY book. Keep the source layout intact.
    rows = list(csv.reader(StringIO(data.decode('utf-8-sig')), delimiter=mapping['delimiter']))
    for t in expected['transactions']:
        row = rows[t['row']-1]
        stamp = row[columns['booking_date']]
        row[columns['booking_date']] = (stamp.replace('2026','YYYY').replace('02','08')
                                       .replace('/2/','/8/').replace('Feb','Aug').replace('YYYY','2026'))
        if 'currency' in columns:
            row[columns['currency']] = 'CNY'
    out = StringIO()
    csv.writer(out,delimiter=mapping['delimiter']).writerows(rows)
    client = client_for(tmp_path)
    monkeypatch.setattr(close_month, 'ROOT', tmp_path)
    (tmp_path / 'imports' / MONTH).mkdir(parents=True)
    accounts = client.get('/api/setup?view=accounts').json['accounts']
    owner, = [a['id'] for a in accounts if a['beancount_accounts'] == [BANK]]
    listing = client.get(PATH + '/trials').json
    chosen, = [r for r in listing['formats'] if r['format_id'] == item['format_id']]
    fields = dict(form(chosen), currency='CNY', account_id=owner, month=MONTH)
    raw = out.getvalue().encode()

    def send(op, filename='statement.csv', **extra):
        return client.post(PATH + '/import-' + op,
            data=dict(fields, file=(BytesIO(raw), filename), **extra))

    preview = send('preview')
    assert not community_statements.stored(tmp_path)
    if 'identity_check' in columns or item['format_id'] == 'wise-timestamp':
        assert not chosen['can_import']
        assert preview.status_code == 400 and 'preview_token' not in preview.json
        assert send('confirm', preview_token='0' * 64).status_code == 400
        assert not community_statements.stored(tmp_path)
        return
    assert chosen['can_import'] and preview.status_code == 200, preview.json
    assert len(preview.json['entries']) == 3
    assert preview.json['header'] == mapping['layout']['header']
    confirmation = dict(confirm_format_id=item['format_id']) if preview.json.get('format_conflicts') else {}
    saved = send('confirm', preview_token=preview.json['preview_token'], **confirmation)
    assert saved.status_code == 201, saved.json
    assert saved.json['statement_summary'] == preview.json['statement_summary']
    retry = send('preview')
    assert retry.status_code == 200, retry.json
    again = send('confirm', 'renamed.csv', preview_token=retry.json['preview_token'], **confirmation)
    assert again.status_code == 201 and again.json['unchanged'], again.json
    assert again.json['version'] == saved.json['version']
    close_month.stage_extract(MONTH)
    queue = client.get(f'/api/queue/{MONTH}').json
    decisions = {g['id']:REFUND if g['rows'][0]['narration']=='Refund' else {'account':FOOD}
                 for g in queue['groups']}
    assert len(decisions) == 3
    saved = client.patch(f'/api/queue/{MONTH}',json={'rev':queue['rev'],'decisions':decisions})
    assert all(g['resolved'] for g in saved.json['queue']['groups'])
    verify(tmp_path,client,[
        ('2026-08-17',[(BANK,-7),(FOOD,7)]),
        ('2026-08-17',[(BANK,-7),(FOOD,7)]),
        ('2026-08-18',[(BANK,'3.25'),(FOOD,'-3.25')]),
    ], Decimal('89.25'),0,Decimal('10.75'))
