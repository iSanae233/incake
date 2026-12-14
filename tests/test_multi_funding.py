""
from pathlib import Path

from flask import Flask
import pytest

from core import accounts_registry, booking, instance_config, setup, uploads, wallet_accounts as wa, wallet_funding as funding
from core.composition.ledger_queries import queries
from core.domain.payment_reconciliation import build
from importers import enrich, wallet_instances as wi
from scripts import api_ops
from test_wallet_accounts import root
from test_wallet_instance_importers import bank, cfg, create, event
from test_enrich import _shot_item, _card_row, _pm18_shots

MONTH = '2026-10'
FIRST = 'Assets:HK:ZA:1234'
SECOND = 'Assets:HK:HSBC:5678'


def banks(root, other='hsbc'):
    bank(root)
    setup._write(root, dict(version=1, assets=[*setup.valid_assets(root), dict(channel=other, tail='5678', label='第二张卡')]))
    booking.save_accounts(root, [dict(account=f'Assets:HK:{other.upper()}:5678',date='2020-01-01',
        currencies=['HKD'],cn_l1='银行存款',cn_l2='第二张卡',note='')], queries=queries)
    return wa.funding_choices(root)


def configure(root, key, accounts):
    view = funding.directory(root, accounts_registry.generate(root), wa.funding_choices(root))
    wallet = next(w for w in view if w['id'] == key)
    targets = [dict(account_id=o['account_id'], account=o['account']) for o in wallet['options'] if o['account'] in accounts]
    assert len(targets) == len(accounts)
    revision = wa.revision(root)
    funding.update(root, dict(wallet_id=key, targets=targets, revision=revision), view, revision)


def change_card(entry, account):
    return entry._replace(postings=[entry.postings[0]._replace(account=account), *entry.postings[1:]])


def test_same_provider_statements_have_independent_owners(root):
    choices = banks(root, 'za')
    ids = [c['account_id'] for c in choices]
    assert len(set(ids)) == 2
    for i, owner in enumerate(ids):
        uploads.save(root, MONTH, 'za', 'bank.pdf', f'%PDF-{i}'.encode(), account_id=owner)
    rows = uploads.state(root, MONTH)['channels']
    config = instance_config.derive(root)
    assert len({row['file']['name'] for row in rows}) == 2
    for row in rows:
        assert funding.statement_account(config,'za',row['target'],None) == config['statement_owners']['za',row['account_id']]
    with pytest.raises(uploads.UploadError):
        uploads.save(root, MONTH, 'za', 'bank.pdf', b'%PDF-0', account_id=ids[1], overwrite=True)
    with pytest.raises(uploads.UploadError):
        uploads.save(root, MONTH, 'za', 'bank.pdf', b'%PDF-other')


def test_hk_screenshot_ambiguous_then_confirm_and_recheck(root,monkeypatch):
    banks(root)
    configure(root,funding.SHOT,[FIRST,SECOND])
    shot = _shot_item(5, '-50')
    paths = _pm18_shots(root,monkeypatch,{'2026-08':[shot]})
    def run(amount='-50'):
        first = [change_card(_card_row(5,amount), FIRST)]
        second = [change_card(_card_row(5,'-50','WeChat Pay HK'), SECOND)]
        report = enrich.run([paths['2026-08']], [('za',first),('hsbc',second)],'2026-08',root=root)
        return build(report), first[0], second[0]
    only_one = [change_card(_card_row(5,'-50'), FIRST)]
    partial = enrich.run([paths['2026-08']], [('za',only_one)], '2026-08', root=root)
    assert not only_one[0].payee and partial['issues'][0]['code']=='incomplete_funding'
    report, a, b = run()
    assert not a.payee and not b.payee
    options = report['issues'][0]['evidence']['candidates']
    assert {c['fact']['account'] for c in options} == {FIRST,SECOND}
    token = next(c['choice'] for c in options if c['fact']['account']==SECOND)
    funding.save_choice(root,'2026-08',{'choice':token},report)
    after,a,b = run()
    assert not a.payee and b.payee == shot.merchant
    assert b.postings[0].account==SECOND and str(b.postings[0].units.number)=='-50'
    with pytest.raises(funding.WalletError):
        funding.save_choice(root,'2026-08',{'choice':token},after)
    configure(root,funding.SHOT,[FIRST])
    _,a,b = run()
    assert a.payee == shot.merchant and not b.payee


def test_alipayhk_confirmation_preserves_bank_identity(root):
    banks(root)
    wallet = create(root,'alipayhk')
    configure(root,wallet['account_id'],[FIRST,SECOND])
    w = event(True,'-3',source_id=wallet['account_id'])
    a = event(False,'-3')
    b = change_card(a,SECOND)
    groups = [('alipayhk',[w]),('za',[a]),('hsbc',[b])]
    with pytest.raises(wi.WalletSourceError) as exc:
        wi.reconcile_new_funding(groups,cfg(root),MONTH,root)
    report = build(None,{'items':exc.value.items,'blocking':True})
    options = report['issues'][0]['evidence']['candidates']
    token = next(c['choice'] for c in options if c['fact']['account']==SECOND)
    funding.save_choice(root,MONTH,dict(choice=token),report)
    result, doc = wi.reconcile_new_funding(groups,cfg(root),MONTH,root)
    assert not result[0][1] and result[1][1][0]==a
    assert result[2][1][0].postings == b.postings
    assert doc['items'][0]['bank']['account']==SECOND
    assert doc['counts']=={'matched':1}
    with pytest.raises(wi.WalletSourceError):
        wi.reconcile_new_funding(groups,cfg(root),'2026-11',root)


def test_api_stale_and_invalid_targets(root):
    banks(root)
    app = Flask(__name__)
    api_ops.register(app,root,scripts_root=Path(__file__).resolve().parents[1])
    client = app.test_client()
    response = client.get('/api/setup')
    assert response.status_code==200
    view = response.json
    row = next(w for w in view['wallet_funding'] if w['id']==funding.SHOT)
    targets = [{k:v for k,v in o.items() if k!='name'} for o in row['options']]
    body = dict(revision=view['revision'],wallet_id=row['id'],targets=targets)
    assert client.put('/api/setup/wallet-funding',json={**body,'targets':targets*2}).status_code==400
    assert client.put('/api/setup/wallet-funding',json=body).status_code==200
    assert client.put('/api/setup/wallet-funding',json=body).status_code==409
    assert {r['account'] for r in funding.links(root)[funding.SHOT]}=={FIRST,SECOND}
    fresh = client.get('/api/setup').json
    assert client.put('/api/setup/wallet-funding',json={**body,'revision':fresh['revision'],'targets':None}).status_code==200
    assert funding.SHOT not in funding.links(root)


def test_confirm_real_preview_and_replay_without_posting(root, monkeypatch):
    from test_pm61_wallet_pipeline import csv_bytes, hk_pdf, REPO
    monkeypatch.setenv('LEDGER_ROOT',str(root))
    choices = banks(root)
    w = create(root,'alipayhk')
    configure(root,w['account_id'],[FIRST,SECOND])
    for c in choices:
        target = c['sub_accounts'][0]['account']
        data = csv_bytes([['txn',MONTH+'-05','','AlipayHK*Synthetic Shop',target,'Expenses:Food','3','HKD']])
        uploads.save(root, MONTH, c['channel'],'bank.csv',data,account_id=c['account_id'])
    data = hk_pdf(root/'hk.pdf','Synthetic Shop','3',month=MONTH)
    uploads.save(root,MONTH,'alipayhk','wallet.pdf',data,account_id=w['account_id'])
    app = Flask(__name__)
    api_ops.register(app,root,scripts_root=REPO)
    client = app.test_client()
    url = f'/api/uploads/{MONTH}'
    before = client.post(url+'/identify').json
    assert before['blocking'], before
    issues = before['payment_reconciliation']['issues']
    assert not any(issue['source']=='alipay_bill' for issue in issues)
    issue = next(issue for issue in issues if issue['source']=='alipayhk')
    assert issue['status']=='ambiguous', before
    candidates = issue['evidence']['candidates']
    chosen = next(c for c in candidates if c['fact']['account']==SECOND)
    assert client.post(url+'/funding-choice', json={'choice':'f'*64}).status_code==409
    response = client.post(url+'/funding-choice',json={'choice':chosen['choice']})
    assert response.status_code==200, response.json
    after = client.post(url+'/identify').json
    assert not after['blocking'], after
    assert after['alipayhk_reconcile']['items'][0]['bank']['account']==SECOND
    assert client.post(url+'/funding-choice',json={'choice':chosen['choice']}).status_code==409
    assert not (root/'ledger'/'2026'/'10.bean').exists()


def test_domestic_candidates_can_be_confirmed(root):
    from importers.wallet_evidence import WalletEvidence
    from datetime import date
    from decimal import Decimal
    from dataclasses import replace
    from test_wallet_pipeline import entry
    account='Assets:CN:Test:9902'
    bank_row=entry(2,account,'-25','CNY','财付通快捷支付')
    w=WalletEvidence('wechat.xlsx',account,'Assets:CN:WeChat:Main',date(2026,8,1),
                     Decimal('-25'),'CNY','Shop','Lunch',serial='W-1')
    candidates=[w,replace(w,serial='W-2',narration='Dinner')]
    groups=[('boc',[bank_row])]
    preview=enrich.run_wallet(groups,candidates,'2026-08',apply=False,root=root)
    option=preview['issues'][0]['evidence']['candidates'][1]
    funding.save_choice(root,'2026-08',{'choice':option['choice']},preview)
    observed=enrich.run_wallet(groups,candidates,'2026-08',apply=False,root=root)
    assert observed['sources']['wechat_bill']['matched']==1
    assert observed['sources']['wechat_bill']['ambiguous']==0


def test_generic_topups_and_personal_transfers():
    from core.journal.parser import parser
    from core.wise_topup_transfers import pairs_with_receipts
    from importers.bank_transfers import own_target, wise_transfer
    from test_za_wise_topups import statements
    bank_row,receipt = (parser.parse_string(t)[0][0] for t in statements())
    bank_row=bank_row._replace(meta={'payment_method':'Another bank','transfer_recipient':'wise'})
    pairs=[('bank.pdf',bank_row),('wise.csv',receipt)]
    assert len(pairs_with_receipts(pairs,['a','b'],{},set(),allowed={bank_row.postings[0].account}))==2
    assert not pairs_with_receipts(pairs,['a','b'],{},set(),allowed=set())
    assert wise_transfer('TRANSFER TO Wise Payments Limited 123****456')
    assert not wise_transfer('CARD PURCHASE Wise Payments Limited 123****456')
    refs={'1234':FIRST,'5678':SECOND}
    assert own_target('TRANSFER TO ****5678', FIRST, refs)==SECOND
    assert not own_target('SHOP 5678', FIRST, refs)
    assert not own_target('TRANSFER TO 1234 5678', 'other', refs)


def test_other_ledger_with_same_accounts_cannot_reuse_choices(tmp_path):
    first, second = tmp_path/'one', tmp_path/'two'
    first.mkdir()
    second.mkdir()
    wallets = [{'merchant':'相同交易'}]
    receipts = [{'account': FIRST}, {'account': SECOND}]
    def options(path, month):
        return funding.resolve_edges(path, month, 'synthetic', wallets, receipts, [(0,0),(0,1)])
    _, tokens = options(first, MONTH)
    chosen = tokens[0,1]
    report = dict(issues=[dict(evidence=dict(candidates=[dict(choice=chosen)]))])
    funding.save_choice(first, MONTH, dict(choice=chosen), report)
    assert options(first, MONTH)[0] == {0:1}
    for path, m in [(second, MONTH),(first,'2026-11')]:
        selected, remaining = options(path, m)
        assert not selected and chosen not in remaining.values()
    receipts[1]['serial'] = 'different'
    assert not options(first, MONTH)[0]
