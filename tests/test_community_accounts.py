"""Eligibility of synthetic, locally declared deposit and card CSV accounts."""
from datetime import date

import pytest


from core import account_identity
from core.application import account_availability, account_booking, statement_sources
from core.domain import statement_accounts as statement
from test_community_pipeline import BANK, MONTH, client_for
from community_fixtures import synthetic_institutions

pytestmark = pytest.mark.usefixtures("synthetic_institutions")


CARD = 'Liabilities:Test:Card'
SAVINGS = 'Assets:Test:Bank'
CARD_SOURCE = 'csv_harbor_card'
DEPOSIT_SOURCE = 'csv_harbor_deposit'


def declaration(account=CARD, **changes):
    return dict(dict(account=account, root=account.split(':')[0], cn_l1='其他应付款', cn_l2='同名',
                     account_product='credit_card', currencies=['USD'], date='2026-01-01'), **changes)


def manual(*balances, **changes):
    return dict(dict(id='acct-0001', type='credit', status='active', currency='USD',
                     source={'kind': 'manual'}, beancount_accounts=list(balances or [CARD])), **changes)


@pytest.mark.parametrize('change', [
    {'account_product': None}, {'account_product': 'credit'}, {'account_product': 'loan'},
    {'cn_l1': '长期借款'}, {'cn_l1': '银行存款'}, {'counterparty_primary': BANK},
    {'closed': True}, {'technical': True}, {'measured_position': BANK},
    {'currencies': []}, {'currencies': ['BTC']}, {'currencies': ['USD', 'USD']},
])
def test_an_ordinary_or_nonsettling_liability_is_never_a_card(change):
    row = declaration(**change)
    assert statement.currency_options(manual(), {CARD: row}, 'credit_card') == {}
    assert statement.currency_options(manual(), {CARD: row}, 'deposit') == {}


@pytest.mark.parametrize('change', [
    {'status': 'closed'}, {'status': 'deleted'}, {'deleting': True},
    {'source': {'kind': 'channel', 'channel': 'synthetic'}}, {'type': 'cash'}, {'type': 'credit'},
])
def test_only_active_manual_bank_products_can_bind_deposit(change):
    bank = declaration(BANK, cn_l1='银行存款', account_product=None)
    row = {**manual(BANK, type='bank'), **change}
    assert statement.currencies(row, {BANK: bank}, 'deposit') == []


def test_ambiguous_or_missing_currency_never_uses_first_account_or_registry_hint():
    secondary = 'Liabilities:Test:Other'
    row = manual(CARD, secondary)
    declared = statement.declarations([declaration(currencies=['GBP', 'USD']),
                                       declaration(secondary, currencies=['USD', 'EUR'])])
    for balances in ([CARD, secondary], [secondary, CARD]):
        row['beancount_accounts'] = balances
        assert statement.currency_options(row, declared, 'credit_card') == {'GBP': CARD, 'EUR': secondary}
        assert statement.resolve(row, declared, 'credit_card') is None
        assert statement.resolve(row, declared, 'credit_card', 'USD') is None
        assert statement.resolve(row, declared, 'credit_card', 'EUR') == (secondary, 'EUR')
    assert not statement.declarations([declaration(), declaration()])
    assert statement.resolve(manual(), {CARD: declaration()}, 'credit_card') == (CARD, 'USD')
    bank = manual(BANK, type='bank')
    assert statement.currencies(bank, {BANK: declaration(BANK, cn_l1='其他货币资金', account_product=None)}) == []


def book(root, units='CNY, USD, GBP'):
    client = client_for(root)
    path = root / 'accounts.bean'
    path.write_text(f'{account_booking.MARK_ACCOUNTS_IN}\n{path.read_text()}{account_booking.MARK_ACCOUNTS_OUT}\n')
    policy = root / 'config/policy.yaml'
    policy.write_text(policy.read_text().replace('currencies: [CNY]', f'currencies: [{units}]'))
    return client


def request_card(**changes):
    payload = declaration(**changes)
    del payload['root']
    return payload


def save(client, *rows):
    return client.post('/api/booking/accounts', json={'accounts': list(rows)})


def by_account(client, account):
    rows = client.get('/api/booking').json['registry']
    return next(row for row in rows if row['beancount_accounts'] == [account])


def test_create_read_and_bind_declared_card_without_confusing_loan_payable_or_deposit(tmp_path):
    client = book(tmp_path)
    assert client.get('/api/booking').json['account_products'] == [
        dict(id='credit_card', root='Liabilities', cn_l1='其他应付款', currencies=['CNY', 'USD', 'GBP'])]
    card = request_card(currencies=['USD', 'GBP'])
    ordinary = {k:v for k,v in card.items() if k!='account_product'}
    payable = dict(ordinary, account='Liabilities:User:U0021')
    loan = dict(ordinary, account='Liabilities:Test:Loan', cn_l1='长期借款')
    deposit = dict(ordinary, account=SAVINGS, cn_l1='银行存款')
    saved = save(client, card, payable, loan, deposit)
    assert saved.status_code == 200 and saved.json['mode'] == 'written', saved.json
    account = by_account(client, CARD)
    assert account['type'] == account['directory']['group'] == 'credit'
    assert account['account_product'] == 'credit_card' and account['capabilities']['can_book']
    assert CARD in {a['account'] for a in account_availability.funding_accounts(tmp_path, as_of=date(2026, 8, 20))}
    providers = {p['id']:p for p in account['statement_sources']}
    assert list(providers) == [CARD_SOURCE]
    assert providers[CARD_SOURCE]['currencies'] == ['USD','GBP']
    assert providers[CARD_SOURCE]['product'] == 'credit_card'
    assert not providers[CARD_SOURCE]['identity_required'] and providers[CARD_SOURCE]['currency_required']
    for row in [payable, loan]:
        assert not by_account(client, row['account']).get('statement_sources')
    bank = by_account(client, SAVINGS)
    bank_sources = {p['id']: p for p in bank['statement_sources']}
    assert CARD_SOURCE not in bank_sources and bank_sources[DEPOSIT_SOURCE]['currencies'] == ['USD','GBP']
    url = '/api/accounts/id/' + account['id'] + '/statement-source'
    body = dict(provider=CARD_SOURCE, start_month=MONTH)
    for invalid in [body, dict(body, currency='CNY'), dict(body, currency=[]),
                    dict(body, currency='USD', identity='unknown')]:
        assert client.post(url, json=invalid).status_code == 400
    assert client.post(url, json=dict(body, provider=DEPOSIT_SOURCE, currency='USD')).status_code == 409
    response = client.post(url, json=dict(body, currency='GBP'))
    assert response.status_code == 200, response.json
    binding = response.json['provider']['binding']
    assert (binding['account_id'], binding['account'], binding['currency']) == (account['id'], CARD, 'GBP')
    assert client.get(url).json['providers'][0]['binding'] == binding
    assert by_account(client, CARD)['directory']['source_methods'][0]['channel'] == CARD_SOURCE
    assert save(client, dict(ordinary, account='Assets:Test:Cash', cn_l1='库存现金')).status_code == 200
    assert by_account(client, CARD)['account_product'] == 'credit_card'


def test_card_creation_rejects_mismatched_types_and_other_books_currencies(tmp_path):
    left, right = book(tmp_path/'a'), book(tmp_path/'b', 'CNY')
    assert save(left, request_card()).status_code == 200
    assert right.get('/api/booking').json['account_products'][0]['currencies'] == ['CNY']
    payable = request_card(currencies=['CNY'])
    del payable['account_product']
    assert save(right, payable).status_code == 200
    before = (tmp_path/'b/accounts.bean').read_bytes()
    for changes in ({'account': 'Assets:Test:Card'}, {'cn_l1':'长期借款'}, {'currencies':['USD']},
                    {'currencies':[]}, {'currencies':['CNY','CNY']}, {'account_product':'credit'},
                    {'counterparty_primary': BANK}, {'closed_date':'2026-07-31'}, {'account':CARD}):
        payload = {**request_card(account='Liabilities:Test:New', currencies=['CNY']), **changes}
        assert save(right, payload).status_code == 400, changes
    assert not by_account(right, CARD).get('statement_sources')
    assert (tmp_path/'b/accounts.bean').read_bytes() == before


def test_duplicate_ownership_is_excluded_from_offered_bindings(tmp_path):
    book(tmp_path)
    rows = account_identity.generate(tmp_path)
    bank = next(r for r in rows if BANK in r['beancount_accounts'])
    other = {**bank, 'id':'acct-9001'}
    assert not statement_sources.capabilities(tmp_path, [bank,other])


def test_local_mapping_is_only_visible_after_the_upload_flow_has_bound_it(tmp_path, monkeypatch):
    from core.contracts.errors import WalletError

    client = book(tmp_path)
    assert save(client, request_card()).status_code == 200
    row = by_account(client, CARD)
    local = dict(id='csv_local', name='合成格式', community_csv=True, local_mapping=True)
    monkeypatch.setattr(statement_sources, 'existing_account_channels', lambda: [local])
    assert statement_sources.capabilities(tmp_path, [row]) == {}
    with pytest.raises(WalletError):
        statement_sources.attach_locked(tmp_path, row['id'], {'provider': local['id']})
    bound = dict(provider=local['id'], account_id=row['id'], account=CARD, currency='USD',
                 start_month=MONTH, product='credit_card', format_id='local-card', mapping_revision=3,
                 identity_digest=None, currency_source='selected')
    monkeypatch.setattr(statement_sources.community, 'stored', lambda root: {row['id']: bound})
    item, = statement_sources.capabilities(tmp_path,[row])[row['id']]
    assert item['product'] == 'credit_card' and item['format_id'] == 'local-card'
    assert item['mapping_revision'] == 3 and not item['binding']['can_edit']
    assert item['upload_href'] and not item['identity_required']
