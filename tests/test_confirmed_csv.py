from io import BytesIO
from pathlib import Path

import pytest

from core import community_statements as csv
from core.adapters import csv_trials
from core.application import upload_commands
from test_account_reconciliation import add
from test_community_pipeline import client_for, MONTH

pytestmark = pytest.mark.usefixtures('data_home')
URL = '/api/statement-formats'
SAMPLE = b'17/08/2026,Example,-7.00,\n18/08/2026,Return,3.25,\n'
SAVINGS = 'sg-hsbc-savings'


def request_csv(client, owner, data=SAMPLE, token=None, *, key=SAVINGS, month=MONTH,
                product='deposit', currency='CNY', **options):
    fields = dict(account_id=owner, month=month, format_id=key, digest=csv_trials.DIGEST,
                  product=product, currency=currency, encoding='utf-8-sig', decimal='.',
                  file=(BytesIO(data), 'statement.csv'), **options)
    if token:
        fields['preview_token'] = token
    return client.post(URL + ('/import-confirm' if token else '/import-preview'), data=fields)


def admit(client, owner, data=SAMPLE, **options):
    preview = request_csv(client, owner, data, **options)
    assert preview.status_code == 200, preview.json
    if preview.json.get('format_conflicts'):
        options['confirm_format_id'] = options.get('key', SAVINGS)
    result = request_csv(client, owner, data, preview.json['preview_token'], **options)
    assert result.status_code == 201, result.json
    assert result.json['statement_summary'] == preview.json['statement_summary']
    return result.json


def test_managed_accounts_and_month_scope(tmp_path):
    client = client_for(tmp_path)
    first, second = (add(client, name)['account_id'] for name in ('first', 'second'))
    receipt = admit(client, first, SAMPLE + b'01/09/2026,Later,-12.00,\n')
    summary = receipt['statement_summary']
    assert summary['transaction_count'] == 2 and summary['outside_month_count'] == 1
    assert summary['currency_source'] == summary['identity_source'] == 'selected'
    assert not summary['complete']
    state = client.get('/api/uploads/' + MONTH).json
    row, = [r for r in state['managed_sources'] if r['account_id'] == first]
    assert row['available'] and row['mode'] == 'automatic' and row['original']
    assert request_csv(client, second, SAMPLE + b'01/09/2026,Later,-12.00,\n').status_code >= 400
    assert request_csv(client, first, currency='USD').status_code == 409
    assert request_csv(client, second, product='credit_card').status_code == 409
    assert request_csv(client, first, month='2026-09').status_code >= 400
    admit(client, second, SAMPLE.replace(b'7.00', b'8.50'))
    assert set(csv.stored(tmp_path)) == {first, second}
    prior = csv.public_binding(csv.stored(tmp_path)[first], root=tmp_path)
    assert prior['confirmed_format'] == 'SG HSBC Savings Account'
    assert client.post(URL+'/stop', json=dict(account_id=first, start_month=MONTH,
                       expected_binding=prior['revision'])).status_code == 409
    result = client.post(URL+'/stop', json=dict(account_id=first, start_month='2026-09',
                         expected_binding=prior['revision']))
    assert result.status_code == 200, result.json
    assert first not in csv.stored(tmp_path, '2026-09')
    assert first in csv.stored(tmp_path, MONTH)
    admit(client, first, SAMPLE.replace(b'/08/', b'/09/'), month='2026-09')
    assert csv.stored(tmp_path, MONTH)[first]['start_month'] == MONTH


def test_confirm_bound_to_original_account_and_ledger(tmp_path):
    c = client_for(tmp_path/'one')
    other = client_for(tmp_path/'two')
    a, b = (add(c, key)['account_id'] for key in ('a', 'b'))
    assert add(other, 'a')['account_id'] == a
    token = request_csv(c, a).json['preview_token']
    for client, owner, data in [(c, b, SAMPLE), (other, a, SAMPLE), (c, a, SAMPLE.replace(b'7.00',b'8.00'))]:
        assert request_csv(client, owner, data, token).status_code == 409
    assert not csv.stored(tmp_path/'one') and not csv.stored(tmp_path/'two')
    assert request_csv(c, a, token=token).status_code == 201
    assert request_csv(c, a, token=token).status_code == 409
    assert admit(c, a)['unchanged']


def test_import_card_and_template_guard(tmp_path):
    c = client_for(tmp_path)
    owner = add(c, product='credit_card')['account_id']
    data = b'04/08/2026,Shop,-100.00\n09/08/2026,Refund,20.00\n24/08/2026,Payment,60.00\n'
    receipt = admit(c, owner, data, key='sg-hsbc-card', product='credit_card')
    assert receipt['statement_summary']['product'] == 'credit_card'
    assert request_csv(c, owner, data, key='sg-hsbc-card', product='credit_card', mapping='{}').status_code == 400


def test_header_change_and_failed_first_write(tmp_path, monkeypatch):
    c = client_for(tmp_path)
    owner = add(c)['account_id']
    key = 'trial-firefly-21d525cd26f5'
    data = b'Date;Detail;Amount;D;E\n17/08/2026;Paper;-7.00;;\n'
    view = request_csv(c, owner, data, key=key).json
    assert view['header'] == ['Date','Detail','Amount','D','E']
    def fail(*args):
        raise OSError('synthetic failure')
    with monkeypatch.context() as patch:
        patch.setattr(upload_commands, '_publish_statement', fail)
        with pytest.raises(OSError):
            request_csv(c, owner, data, view['preview_token'], key=key)
    assert not csv.stored(tmp_path)
    assert not list((tmp_path/'imports').rglob('*.csv'))
    admit(c, owner, data, key=key)
    swapped = data.replace(b'Detail;Amount', b'Amount;Detail')
    assert request_csv(c, owner, swapped, key=key).status_code == 409
    assert request_csv(c, owner, data.replace(b'-7.00', b'-9.00'), key=key).status_code >= 400


def test_opposite_directions_require_current_layout_confirmation(tmp_path, monkeypatch):
    from core.adapters import csv_service
    client = client_for(tmp_path)
    owner = add(client)['account_id']
    data = b'Date,Details,Debit,Credit,Reference\n17/08/2026,Shop,7.00,,A\n18/08/2026,Refund,,3.25,B\n'
    key = 'trial-bank2ynab-a27400f956f2'
    opposite = 'trial-firefly-6548d102b402'
    view = request_csv(client, owner, data, key=key).json
    trial = client.post(URL + '/trial-preview', data=dict(format_id=key, digest=csv_trials.DIGEST,
        currency='CNY', encoding='utf-8-sig', decimal='.', product='deposit',
        file=(BytesIO(data), 'statement.csv'))).json
    assert trial['format_conflicts'] == view['format_conflicts']
    assert trial['sample'][0]['account_delta'] == '-7.00'
    assert {r['format_id']:r['fields'] for r in view['format_conflicts']} == {
        opposite: ['direction'], 'trial-firefly-9ddb94b134db': []}
    token = view['preview_token']
    for options in ({}, dict(confirm_format_id=opposite)):
        reply = request_csv(client, owner, data, token, key=key, **options)
        assert reply.status_code == 409 and reply.json['field'] == 'confirm_format_id'
    # A re-selection must use its own preview even if the user has checked it.
    assert request_csv(client, owner, data, token, key=opposite, confirm_format_id=opposite).status_code == 409
    with monkeypatch.context() as patch:
        def offline(*args, **kwargs):
            raise ValueError('service_unavailable')
        patch.setattr(csv_service, 'trial', offline)
        assert request_csv(client, owner, data, token, key=key, confirm_format_id=key).status_code >= 400
    assert not csv.stored(tmp_path) and not list((tmp_path/'imports').rglob('*.csv'))
    reply = request_csv(client, owner, data, token, key=key, confirm_format_id=key)
    assert reply.status_code == 201 and reply.json['statement_summary']['outflow'] == '7.00'


def test_preview_only_cannot_be_confirmed_even_with_explicit_id(tmp_path):
    client = client_for(tmp_path)
    owner = add(client)['account_id']
    assert len(csv_trials.PREVIEW_ONLY) == 2
    for key in csv_trials.PREVIEW_ONLY:
        reply = request_csv(client, owner, token='0'*64, key=key, confirm_format_id=key)
        assert reply.status_code == 400 and '仅供预览' in reply.json['detail']
    view = request_csv(client, owner).json
    assert not view.get('format_conflicts')
    assert request_csv(client, owner, token=view['preview_token'], confirm_format_id=SAVINGS).status_code == 409
    assert not csv.stored(tmp_path)
