"""Real API on isolated books. Neither an empty month nor a balanced total proves completeness."""
from datetime import date

import pytest

from core import close_archive
from core.composition.ledger_queries import queries
from scripts import close_month
from test_community_pipeline import MONTH, client_for
from community_fixtures import synthetic_institutions

pytestmark = pytest.mark.usefixtures("synthetic_institutions")


PATH = f'/api/months/{MONTH}/reconciliation'
SETUP = '/api/setup/managed-accounts'


def add(client, key='test-bank', *, product='deposit', opening='0', start=MONTH+'-01'):
    settings = client.get('/api/setup?view=accounts').json['managed_accounts']
    assert product in settings['products'] and 'CNY' in settings['currencies']
    body = dict(rev=settings['rev'], request_id=key, name='同名银行', product=product,
                currency='CNY', start_date=start, opening_balance=opening)
    created = client.post(SETUP, json=body)
    assert created.status_code in (200, 201), created.json
    assert client.post(SETUP, json=body).json['account_id'] == created.json['account_id']
    return created.json


def read(client, path=PATH):
    result = client.get(path)
    assert result.status_code == 200, result.json
    return result.json


def payload(row, amount='0', activity='no_activity'):
    return dict(account_id=row['account_id'], currency=row['currency'], rev=row['rev'],
                actual_balance=amount, activity=activity)


def write(client, body, expected=200):
    result = client.put(PATH, json=body)
    assert result.status_code == expected, result.json
    return result.json


def test_managed_account_note_survives_retry_and_can_be_cleared(tmp_path, monkeypatch):
    from core import account_identity

    client = client_for(tmp_path)
    settings = client.get('/api/setup?view=accounts').json['managed_accounts']
    request = dict(rev=settings['rev'], request_id='salary-card', name='Same bank',
                   product='credit_card', currency='CNY', start_date=MONTH+'-01',
                   note='Monthly payroll')
    save = account_identity.save

    def interrupt_note_save(root, rows, next_id):
        if any(row.get('note') for row in rows):
            raise OSError('interrupted registry write')
        return save(root, rows, next_id)

    with monkeypatch.context() as scoped:
        scoped.setattr(account_identity, 'save', interrupt_note_save)
        with pytest.raises(OSError, match='interrupted registry write'):
            client.post(SETUP, json=request)

    recovered = client.post(SETUP, json=request)
    assert recovered.status_code == 201, recovered.json
    account_id = recovered.json['account_id']
    path = f'/api/accounts/id/{account_id}'

    def profile():
        accounts = client.get('/api/setup?view=accounts').json['accounts']
        return next(row for row in accounts if row['id'] == account_id)

    initial = profile()
    assert initial['note'] == 'Monthly payroll'
    assert initial['beancount_accounts'][0].startswith('Liabilities:Managed:')
    for invalid in (None, 123, 'first\nsecond', 'a' * 201):
        invalid_response = client.patch(path, json={'note': invalid})
        assert invalid_response.status_code == 400 and invalid_response.json['field'] == 'note'
    assert client.patch(path, json={'note': 'Family spending'}).status_code == 200
    assert profile()['note'] == 'Family spending'
    assert client.patch(path, json={'name': 'Family credit card', 'note': ''}).status_code == 200
    assert client.post(SETUP, json=request).json['account_id'] == account_id
    updated = profile()
    assert updated['name'] == 'Family credit card' and updated['note'] == ''
    assert updated['beancount_accounts'] == initial['beancount_accounts']
    assert 'Monthly payroll' not in (tmp_path/'accounts.bean').read_text()


def post(root, method, day, amount, other='Expenses:Food'):
    with (root/'main.bean').open('a') as out:
        out.write(f'\n{MONTH}-{day} * "Synthetic"\n  {method} {amount} CNY\n  {other} {-amount} CNY\n')


def test_same_name_and_identifier_do_not_carry_between_books(tmp_path):
    a, b = client_for(tmp_path / 'a'), client_for(tmp_path / 'b')
    x = add(a, start=MONTH+'-15')
    assert add(b, start=MONTH+'-15')['account_id'] == x['account_id']
    y = add(a, key='other-bank')
    assert y['account_id'] != x['account_id']
    assert not read(a, PATH.replace(MONTH,'2026-07'))['accounts']
    rows = {r['account_id']:r for r in read(a)['accounts']}
    first, second = rows[x['account_id']], rows[y['account_id']]
    assert first['start'] == '2026-08-15' and first['end'] == '2026-08-31'
    assert first['status'] == 'missing' and first['actual_balance'] is None
    write(b, payload(first), 409)
    write(a, {**payload(first), 'account_id': second['account_id']}, 409)
    write(a, {**payload(first), 'currency': 'USD'}, 409)
    assert not write(a, payload(first))['complete']
    assert write(a, payload(second))['complete']
    assert not read(b)['complete']
    proof = 'config/account-reconciliation/' + MONTH + '.json'
    wrong = tmp_path / 'b' / proof
    wrong.parent.mkdir(exist_ok=True)
    wrong.write_bytes((tmp_path / 'a' / proof).read_bytes())
    rejected = b.get(PATH)
    assert rejected.status_code == 409 and 'actual_balance' not in rejected.json
    following = read(a, PATH.replace(MONTH, '2026-09'))
    assert len(following['accounts']) == 2 and not following['complete']


def test_declared_zero_replay_and_close(tmp_path, monkeypatch):
    client = client_for(tmp_path)
    add(client)
    monkeypatch.setattr(close_month, 'ROOT', tmp_path)
    view = read(client)
    assert view['manual_only'] and not view['complete']
    row, = view['accounts']
    assert row['allowed_activities'] == ['no_activity', 'incomplete']
    detail = client.get(f'/api/months/{MONTH}').json
    workflow = detail['workflow']
    assert workflow['recommended_step'] == 2
    assert workflow['steps'][1]['primary_action'] == 'balances'
    assert detail['next_action']['href'].endswith('?step=2#rv-balances')
    assert detail['next_action']['enabled']
    assert not any(b['id'] in ('source_selection_required', 'extraction_required') for b in workflow['blockers'])
    availability = client.get(f'/api/sources/{MONTH}').json['completeness']
    assert availability['can_review'] and not availability['can_apply']
    assert client.get(f'/api/queue/{MONTH}').status_code == 200
    write(client, payload(row, activity='complete'), 400)
    write(client, payload(row, amount=0), 400)
    body = payload(row)
    saved = write(client, body)
    assert saved['complete'] and saved['accounts'][0]['actual_balance'] == '0'
    evidence = tmp_path / 'config/account-reconciliation' / f'{MONTH}.json'
    original = evidence.read_bytes()
    assert write(client, body) == saved and evidence.read_bytes() == original
    write(client, payload(row, '2'), 409)
    close_month.stage_close(MONTH, offline=True)
    issued = tmp_path / 'archives' / MONTH / 'v1'
    assert not close_archive.verify(issued)
    assert (issued / 'inputs' / evidence.relative_to(tmp_path)).read_bytes() == original
    assert not read(client)['accounts'][0]['can_confirm']
    assert write(client, payload(saved['accounts'][0], '1'), 409)['code'] == 'correction_required'


def test_balance_alone_does_not_certify_transactions(tmp_path):
    c = client_for(tmp_path)
    account = add(c, opening='100')['account']
    post(tmp_path, account, '03', -20)
    from core.domain.cashflow import compute_cashflow
    flows, opening, closing = compute_cashflow(queries.load(tmp_path).entries, date(2026, 8, 1), date(2026, 9, 1))
    assert opening['CNY'] == 200 and closing['CNY'] == 180
    assert sum(flows['CNY'].values()) == -20
    row, = read(c)['accounts']
    assert row['book_balance'] == '80' and row['transaction_count'] == 1
    assert row['allowed_activities'] == ['complete', 'incomplete']
    write(c,payload(row, '80'),400)
    incomplete, = write(c,payload(row,'80','incomplete'))['accounts']
    assert incomplete['status']=='incomplete' and incomplete['difference']=='0'
    unequal, = write(c,payload(incomplete,'78','complete'))['accounts']
    assert unequal['status']=='difference' and unequal['difference']=='-2'
    confirmed = write(c,payload(unequal,'80','complete'))
    assert confirmed['complete']
    post(tmp_path, account,'10',-5)
    post(tmp_path, account,'12',5)
    stale, = read(c)['accounts']
    assert stale['status']=='stale' and stale['difference']=='0' and stale['transaction_count']==3
    write(c,payload(confirmed['accounts'][0],'80','complete'),409)


def test_card_debt_and_unknown_opening(tmp_path):
    c = client_for(tmp_path)
    card = add(c,product='credit_card',opening=None)
    row, = read(c)['accounts']
    assert row['status']=='opening_missing' and row['opening_balance'] is None
    assert row['book_balance'] is None and not row['can_confirm'] and row['allowed_activities'] == []
    write(c,payload(row),409)
    settings = c.get('/api/setup').json['managed_accounts']
    result = c.put(SETUP+'/opening',json=dict(account_id=card['account_id'], currency='CNY',
                   opening_balance='30',request_id='opening-card',rev=settings['rev']))
    assert result.status_code == 200, result.json
    post(tmp_path,card['account'],'05',-9)
    row, = read(c)['accounts']
    assert row['opening_balance']=='30' and row['book_balance']=='39' and row['transaction_count']==1
    assert write(c,payload(row,'39','complete'))['complete']


@pytest.mark.parametrize('scoped', [True, False])
def test_statement_verification_requires_adoption_and_matching_movements(tmp_path, monkeypatch, scoped):
    from test_community_pipeline import SOUTH, SOUTH_CSV, submit, review
    client = client_for(tmp_path)
    monkeypatch.setattr(close_month, 'ROOT', tmp_path)
    item = add(client, opening='100')
    account = item['account_id']
    response = client.post(f'/api/accounts/id/{account}/statement-source',
                           json=dict(provider=SOUTH, start_month=MONTH, identity='BOOK-A', currency='CNY'))
    assert response.status_code == 200, response.json
    submit(client, account, SOUTH, SOUTH_CSV)
    row, = read(client)['accounts']
    assert row['status'] != 'verified' and not row['can_confirm']
    scope = None
    if scoped:
        directory = client.get(f'/api/sources/{MONTH}').json
        source, = [s for s in directory['sources'] if s['account_id'] == account]
        scope = dict(revision=directory['revision'], source_ids=[source['id']])
    close_month.stage_extract(MONTH, scope)
    assert not read(client)['complete']
    review(client,'Expenses:Food')
    close_month.stage_apply(MONTH)
    view = read(client)
    row, = view['accounts']
    assert view['complete'] and row['status'] == 'verified', row
    assert row['book_balance'] == row['actual_balance'] == '75'
    assert not row['allowed_activities']
    # Equal, opposite, unverified entries must not preserve independent verification.
    post(tmp_path,item['account'],'09',-1)
    post(tmp_path,item['account'],'10',1)
    row, = read(client)['accounts']
    assert row['status'] != 'verified' and row['book_balance'] == '75'


def test_manual_method_is_local_to_one_month(tmp_path):
    from test_community_pipeline import NORTH
    client = client_for(tmp_path)
    account = add(client)['account_id']
    response = client.post(f'/api/accounts/id/{account}/statement-source',
                           json=dict(provider=NORTH, start_month=MONTH, identity='BOOK-A',currency='CNY'))
    assert response.status_code == 200, response.json
    path = '/api/uploads/' + MONTH
    row, = client.get(path).json['managed_sources']
    assert row['mode']=='automatic' and not read(client)['manual_only']
    method = {k:row[k] for k in ('account_id','currency','revision')}
    response = client.put(path+'/account-method', json=dict(method, mode='manual'))
    assert response.status_code == 200 and response.json['mode']=='manual'
    state = read(client)
    assert state['manual_only'] and not state['complete']
    assert write(client,payload(state['accounts'][0]))['complete']
    next_month = read(client, PATH.replace(MONTH, '2026-09'))
    assert not next_month['manual_only'] and next_month['accounts'][0]['mode']=='automatic'


def test_automatic_then_manual_then_automatic_carries_actual_balance(tmp_path, monkeypatch):
    from core import entries
    from test_community_pipeline import NORTH, NORTH_CSV, submit, review
    from test_community_manual import post as preview

    client = client_for(tmp_path)
    monkeypatch.setattr(close_month, 'ROOT', tmp_path)
    owner = add(client, opening='100')['account_id']
    response = client.post(f'/api/accounts/id/{owner}/statement-source',
                           json=dict(provider=NORTH, start_month=MONTH, identity='BOOK-A', currency='CNY'))
    assert response.status_code == 200, response.json
    submit(client, owner, NORTH, NORTH_CSV)
    close_month.stage_extract(MONTH)
    review(client, 'Expenses:Food')
    close_month.stage_apply(MONTH)
    first, = read(client)['accounts']
    assert first['book_balance'] == '75' and first['status'] == 'missing'
    assert write(client, payload(first, '75', 'complete'))['complete']
    close_month.stage_close(MONTH, offline=True)
    original = tmp_path / 'archives' / MONTH / 'v1'
    assert not close_archive.verify(original)

    second = '2026-09'
    data = NORTH_CSV.replace(b'2026-08', b'2026-09')
    bad = preview(client, 'north-demo', owner=owner, month=second,
                  data=data.replace(b'Amount', b'Unknown'), currency='CNY')
    assert bad.status_code == 400
    upload = '/api/uploads/' + second
    source, = client.get(upload).json['managed_sources']
    assert source['can_switch_mode'] and not source['original']
    change = {k:source[k] for k in ('account_id', 'currency', 'revision')}
    assert client.put(upload + '/account-method', json=dict(change, mode='manual')).status_code == 200
    entries.create(tmp_path, dict(kind='expense', date=second+'-10', account_id=owner,
                   currency='CNY', amount='5', category='Expenses:Food'), queries=queries)
    path = PATH.replace(MONTH, second)
    row, = read(client, path)['accounts']
    assert row['mode'] == 'manual' and row['opening_balance'] == '75' and row['book_balance'] == '70'
    saved = client.put(path, json=payload(row, '70', 'complete'))
    assert saved.status_code == 200 and saved.json['complete']
    close_month.stage_close(second, offline=True)
    assert not (tmp_path / 'ledger' / f'extracted-{second}.bean').exists()
    assert not close_archive.verify(original)

    third = '2026-10'
    following, = read(client, PATH.replace(MONTH, third))['accounts']
    assert following['mode'] == 'automatic' and following['opening_balance'] == '70'
    assert following['actual_balance'] is None and following['transaction_count'] == 0
    restored = preview(client, 'north-demo', owner=owner, month=third,
                       data=data.replace(b'2026-09', b'2026-10'), currency='CNY')
    assert restored.status_code == 200 and restored.json['can_save'], restored.json
    historical = preview(client, 'north-demo', owner=owner, month=second, data=data, currency='CNY')
    assert not historical.json['can_save'] and historical.json['closed_months'] == [second]
