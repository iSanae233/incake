""
import csv
import pytest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from dataclasses import replace
from copy import deepcopy
from core.journal.parser import parser
from core import queue
from core.payment_reconciliation import build
from importers import enrich
from importers.alipay_order_evidence import read
from importers.wallet_evidence import WalletEvidence, from_transaction
from importers.wallet_evidence_history import deduplicate


def entry(day,account,amount,currency,narration,serial=None):
    parsed,errors,_=parser.parse_string(f'2026-08-{day:02d} * "" "{narration}"\n  {account} {amount} {currency}\n  Expenses:Uncategorized\n')
    assert not errors
    e=parsed[0]
    # Importers expose an unfilled counter-posting as None. The parser uses
    # MISSING here until interpolation; normalize this synthetic fixture so
    # shared funding-leg helpers see the same shape as pre-write extraction.
    return e._replace(meta={**e.meta,**({'serial':serial} if serial else {})},
                      postings=[e.postings[0],e.postings[1]._replace(units=None)])


def test_closed_alipay_order_can_explain_bank_debit_and_refund_without_making_cash(tmp_path):
    p=tmp_path/'alipay-2026-08.csv'
    with p.open('w',encoding='gb18030',newline='') as stream:
        w=csv.writer(stream);w.writerow(['交易时间','交易分类','交易对方','对方账号','商品说明','收/支','金额','收付款方式','交易状态','交易订单号','商家订单号','备注'])
        w.writerow(['2026-08-20 10:00:00','服饰','淘宝平台商户','','Synthetic clothing details','不计收支','88.10','Mastercard(9901)','交易关闭','ORDER-A','',''])
        w.writerow(['2026-08-22 10:00:00','退款','淘宝平台商户','','Synthetic clothing return','不计收支','88.10','Mastercard(9901)','退款成功','ORDER-A','',''])
    cfg={'card_accounts':{'Assets:HK':{'Test':['9901']}},'importers':{'alipay':{'account':'Assets:CN:Alipay'}}}
    evidence=read(p,cfg)
    assert len(evidence)==2 and {e.amount for e in evidence}=={Decimal('-88.10'),Decimal('88.10')}
    assert deduplicate(evidence)['conflicts']==0 and len(deduplicate(evidence)['evidence'])==2
    banks=[entry(23,'Assets:HK:Test:9901','-100.25','HKD','ALIPAY*TAOBAO'),entry(25,'Assets:HK:Test:9901','100.25','HKD','ALIPAY*TAOBAO REFUND')]
    banks=[e._replace(meta={**e.meta,'fx_amount':'88.10','fx_ccy':'CNY'}) for e in banks]
    banks[1]=banks[1]._replace(postings=[banks[1].postings[0],
                                       banks[1].postings[1]._replace(account='Income:Uncategorized')])
    before=[(queue.txn_id(e),e.postings,e.narration) for e in banks]
    groups=[('hsbc',banks),('alipay_cn',[])]
    report=enrich.run_all([],groups,evidence,'2026-08',config=cfg)
    assert report['sources']['alipay_bill']['matched']==2
    assert [(queue.txn_id(e),e.postings,e.narration) for e in banks]==before
    assert len(banks)==2 and not groups[1][1]
    assert banks[0].meta['wallet_order_state']=='closed_order' and 'refund' in banks[1].tags
    assert banks[0].meta['display_narration']=='Synthetic clothing details'


def test_wechat_same_currency_primary_is_preserved_on_another_supported_bank():
    wallet=entry(1,'Assets:CN:Test:9902','-25','CNY','Full wallet goods','W-1')
    bank=entry(2,'Assets:CN:Test:9902','-25','CNY','财付通快捷支付')
    ev=WalletEvidence('wechat-main-2026-08.xlsx','Assets:CN:Test:9902','Assets:CN:WeChat:Main',date(2026,8,1),Decimal('-25'),'CNY','Shop','Full wallet goods',serial='W-1')
    groups=[('boc',[bank]),('wechat',[wallet])]
    report=enrich.run_all([],groups,[ev],'2026-08')
    assert report['sources']['wechat_bill']['matched']==1
    assert not groups[0][1] and len(groups[1][1])==1
    assert queue.txn_id(groups[1][1][0])==queue.txn_id(wallet)
    assert groups[1][1][0].postings==wallet.postings


def test_missing_wallet_never_discards_a_bank_payment():
    bank=entry(2,'Assets:CN:Test:9902','-25','CNY','支付宝快捷支付')
    groups=[('boc',[bank])]
    report=enrich.run_all([],groups,[],'2026-08')
    assert len(groups[0][1])==1 and groups[0][1][0].postings==bank.postings
    assert report['sources']['alipay_bill']['unmatched']==1
    result=build(report,None)
    assert result['status']=='attention' and not result['blocking'] and result['issues']


def test_hk_source_is_reserved_even_when_generic_wechat_has_same_date_amount_and_account():
    bank=entry(6,'Assets:HK:Test:9901','-15.32','HKD','WeChat Pay Hong Kong')
    ev=WalletEvidence('wechat-synthetic.xlsx','Assets:HK:Test:9901','Assets:CN:WeChat:Main',
                      bank.date,Decimal('-15.32'),'HKD','Unrelated generic merchant','Goods')
    groups=[('za',[bank])]
    report=enrich.run_all([],groups,[ev],'2026-08')
    assert groups[0][1][0] == bank
    assert report['sources']['wechathk_shots']['rows_unmatched'] == 1
    assert report['sources']['wechat_bill']['matched'] == 0
    assert report['sources']['wechat_bill']['bank_rows'] == 0
    assert any(i['source']=='wechat_bill' and i['status']=='missing_evidence' for i in report['issues'])
    assert any(i['source']=='wechathk_shots' and 'bank' in i['evidence'] for i in report['issues'])


def test_actual_cny_wallet_without_bank_evidence_still_has_missing_evidence():
    ev=WalletEvidence('wechat-synthetic.xlsx','Assets:CN:Test:0871','Assets:CN:WeChat:Main',
                      date(2026,8,26),Decimal('-300'),'CNY','Synthetic wallet merchant','Goods',serial='REAL-WALLET')
    report=enrich.run_all([], [('wechat',[])], [ev], '2026-08')
    assert report['sources']['wechat_bill']['unmatched_wallet']==1
    assert build(report)['issues'][0]['evidence']['wallet']['amount']=='-300'


def test_retained_domestic_wallet_purchase_and_refund_need_no_bank_mirror():
    name = 'wechat-main-2026-08.xlsx'
    account = 'Assets:CN:Test:9902'
    purchase = entry(1, account, '-25', 'CNY', 'Synthetic purchase', 'W-1')
    refund = entry(3, account, '25', 'CNY', 'Synthetic refund', 'W-1')._replace(tags={'refund'})
    wallets = [e._replace(meta={**e.meta, 'filename': name}) for e in (purchase, refund)]
    evidence = [from_transaction(e, name, 'Assets:CN:WeChat:Main', source_line=line)
                for e, line in zip(wallets, (20, 19))]
    groups = [('wechat', wallets[:])]
    report = enrich.run_all([], groups, evidence, '2026-08')
    assert report['sources']['wechat_bill']['independent_wallet'] == 2
    assert report['sources']['wechat_bill']['unmatched_wallet'] == 0
    assert report['issues'] == []
    assert groups[0][1] == wallets


def test_missing_hk_wallet_funding_preserves_the_physical_source_line():
    account = 'Assets:HK:Test:9902'
    transfer = entry(1, account, '-25', 'CNY', 'Synthetic card payment', 'W-2')
    evidence = from_transaction(transfer, 'wechat-main-2026-08.xlsx',
                                'Assets:CN:WeChat:Main', source_line=20)
    groups = [('wechat', [])]
    report = enrich.run_all([], groups, [evidence], '2026-08')
    issue, = report['issues']
    assert issue['code'] == 'funding_evidence_missing'
    assert issue['evidence']['wallet']['source']['line'] == 20
    assert report['sources']['wechat_bill']['unmatched_wallet'] == 1
    assert groups == [('wechat', [])]


def test_unknown_fx_does_not_guess_from_hkd_and_wallet_cny():
    bank=entry(2,'Assets:HK:Test:9901','-100.25','HKD','ALIPAY*TAOBAO')
    ev=WalletEvidence('alipay-2026-08.csv','Assets:HK:Test:9901','Assets:CN:Alipay',date(2026,8,1),Decimal('-88.10'),'CNY','Shop','Goods',kind='alipay_bill')
    groups=[('za',[bank])]
    report=enrich.run_all([],groups,[ev],'2026-08')
    assert report['sources']['alipay_bill']['matched']==0
    assert groups[0][1][0].postings==bank.postings
    assert build(report,None)['issues']


def test_same_amount_cross_wallet_does_not_steal_platform_evidence():
    bank=entry(2,'Assets:HK:Test:9901','-25','HKD','ALIPAY*SHOP')
    ev=WalletEvidence('wechat.xlsx','Assets:HK:Test:9901','Assets:CN:WeChat:Main',date(2026,8,1),Decimal('-25'),'HKD','Wrong wallet','Goods')
    groups=[('hsbc',[bank])]
    report=enrich.run_all([],groups,[ev],'2026-08')
    assert sum(s['matched'] for s in report['sources'].values())==0


def test_generic_exception_view_keeps_internal_hk_amount_conflict_and_blocking():
    result=build(None,{'blocking':False,'items':[{'status':'amount_conflict','needs_confirmation':True,'wallet':{'date':'2026-08-01','amount':'20','currency':'HKD'}}]})
    assert result['issues'][0]['status']=='amount_conflict' and result['status']=='attention'
    blocked=build({'blocking':True,'issues':[{'source':'payment','status':'parse_failed','detail':'Cannot read'}]},None)
    assert blocked['blocking'] and blocked['status']=='blocked'
    assert not any(i['source']=='alipayhk' for i in blocked['issues'])


@pytest.mark.parametrize('apply',[False,True])
def test_one_bank_two_equal_wallet_facts_stops_without_deleting_any(apply):
    bank=entry(2,'Assets:CN:Test:9902','-25','CNY','财付通快捷支付')
    first=entry(1,'Assets:CN:Test:9902','-25','CNY','First real purchase','W-1')
    second=entry(1,'Assets:CN:Test:9902','-25','CNY','Second real purchase','W-2')
    ev=WalletEvidence('wechat.xlsx','Assets:CN:Test:9902','Assets:CN:WeChat:Main',date(2026,8,1),Decimal('-25'),'CNY','Shop','First real purchase',serial='W-1')
    groups=[('boc',[bank]),('wechat',[first,second])]
    before=[(queue.txn_id(e),e.postings) for _,items in groups for e in items]
    with pytest.raises(ValueError,match='多个同额候选'):
        enrich.run_all([],groups,[ev,replace(ev,serial='W-2',narration='Second real purchase')],'2026-08',apply=apply)
    assert [(queue.txn_id(e),e.postings) for _,items in groups for e in items]==before


def test_shared_serial_across_platforms_never_changes_the_other_wallet():
    bank=entry(2,'Assets:CN:Test:9902','-25','CNY','财付通快捷支付')
    wechat=entry(1,'Assets:CN:Test:9902','-25','CNY','Wechat details','SAME')
    alipay=entry(1,'Assets:CN:Test:9902','-25','CNY','Independent Alipay details','SAME')
    first=WalletEvidence('wechat.xlsx','Assets:CN:Test:9902','Assets:CN:WeChat:Main',date(2026,8,1),Decimal('-25'),'CNY','Shop','Wechat details',serial='SAME')
    second=replace(first,source='alipay.csv',kind='alipay_bill',wallet_account='Assets:CN:Alipay',narration='Independent Alipay details')
    groups=[('boc',[bank]),('wechat',[wechat]),('alipay_cn',[alipay])]
    enrich.run_all([],groups,[first,second],'2026-08')
    assert not groups[0][1] and len(groups[1][1])==len(groups[2][1])==1
    assert groups[2][1][0]==alipay
    assert groups[1][1][0].meta['enriched_from']=='wechat_bill'
    assert sum(e.postings[0].units.number for _,items in groups for e in items)==Decimal('-50')


@pytest.mark.parametrize('apply', [False, True])
def test_explicit_auth_and_reversal_keep_cash_ids_and_person_decisions(apply):
    auth = [entry(6, 'Assets:HK:Test:9901', '-0.10', 'HKD', 'ADD CARD - WECHAT PAY'),
            entry(10, 'Assets:HK:Test:9901', '0.10', 'HKD',
                  'ADD CARD - WECHAT PAY ZA Card refund ZA Card')]
    auth = [e._replace(meta={**e.meta, 'person_decision': {'category': 'keep'}})
            for e in auth]
    ordinary = entry(6, 'Assets:HK:Test:9901', '-0.10', 'HKD', 'WECHAT PAY')
    misleading_payee = entry(6, 'Assets:HK:Test:9901', '-7', 'HKD', 'WECHAT PAYMENT')
    misleading_payee = misleading_payee._replace(payee='ADD CARD - WECHAT PAY')
    groups = [('za', [*auth, ordinary, misleading_payee])]
    before = deepcopy(groups)
    ids = queue.txn_ids(groups[0][1])
    report = enrich.run_all([], groups, [], '2026-08', apply=apply)
    assert groups[0][1][:2] == before[0][1][:2]
    assert queue.txn_ids(groups[0][1]) == ids
    assert report['sources']['wechat_bill']['bank_rows'] == 2
    assert report['sources']['wechat_bill']['unmatched'] == 2
    assert [i['evidence']['bank']['narration'] for i in report['issues']] == [
        ordinary.narration, misleading_payee.narration]
    if not apply:
        assert groups == before


@pytest.mark.parametrize('apply', [False, True])
def test_explicit_auth_is_excluded_without_amount_or_date_heuristics(apply):
    bank = entry(23, 'Assets:HK:Test:9901', '-12.34', 'HKD', 'ADD CARD - WECHAT PAY')
    groups = [('za', [bank])]
    assert enrich.run_all([], groups, [], '2026-08', apply=apply) is None
    assert groups == [('za', [bank])]


@pytest.mark.parametrize('lag', [4, 7])
@pytest.mark.parametrize('apply', [False, True])
@pytest.mark.parametrize('runner', ['all', 'wallet'])
def test_prior_ordinary_payment_does_not_create_current_month_missing_issue(
        tmp_path, monkeypatch, lag, apply, runner):
    from importers import wallet_evidence_history as history

    bank = entry(1, 'Assets:HK:Test:9901', '-25', 'HKD', 'WECHAT PAY')
    bank = bank._replace(date=date(2026, 9, 1))
    current = WalletEvidence('wechat-2026-09.xlsx', bank.postings[0].account,
                             'Assets:CN:WeChat:Main', bank.date, Decimal('-25'),
                             'HKD', 'Current shop', 'Current goods', serial='CURRENT')
    prior = replace(current, source='imports/2026-08/wechat-main.xlsx',
                    date=bank.date - timedelta(days=lag), serial='OLD')
    monkeypatch.setattr(history, 'load', lambda *args: {
        'evidence': (prior,), 'files': [prior.source], 'errors': [], 'dependencies': {}})
    groups = [('hsbc', [bank])]
    before = deepcopy(groups)
    if runner == 'all':
        report = enrich.run_all([], groups, [current], '2026-09', apply=apply, root=tmp_path)
    else:
        report = enrich.run_wallet(groups, [current, prior], '2026-09', apply=apply)
    source = report['sources']['wechat_bill']
    assert source['wallet_rows_received'] == 2
    assert source['other_month_wallet'] == 1 and source['prior_month_wallet'] == 0
    assert source['wallet_rows'] == source['matched'] == 1
    assert source['unmatched_wallet'] == source['unmatched'] == source['ambiguous'] == 0
    assert report['issues'] == [] and build(report)['status'] == 'ok'
    assert queue.txn_id(groups[0][1][0]) == queue.txn_id(bank)
    assert groups[0][1][0].postings == bank.postings
    assert not any(tmp_path.iterdir())
    if not apply:
        assert groups == before


@pytest.mark.parametrize('lag', [4, 7])
@pytest.mark.parametrize('apply', [False, True])
def test_raw_seven_day_state_conflict_is_detected_before_eligibility_filter(
        tmp_path, monkeypatch, lag, apply):
    from importers import wallet_evidence_history as history

    bank = entry(1, 'Assets:HK:Test:9901', '3.33', 'HKD', 'WECHAT PAY REFUND')
    bank = bank._replace(date=date(2026, 9, 1), tags=frozenset({'refund'}))
    refund = WalletEvidence('wechat-2026-09.xlsx', bank.postings[0].account,
                            'Assets:CN:WeChat:Main', bank.date - timedelta(days=lag),
                            Decimal('3.33'), 'HKD', 'Fixture shop', 'Fixture return',
                            serial='SAME', settlement_state='refund')
    funded = replace(refund, source='imports/2026-08/wechat-main.xlsx', settlement_state='funded')
    monkeypatch.setattr(history, 'load', lambda *args: {
        'evidence': (funded,), 'files': [funded.source], 'errors': [], 'dependencies': {}})
    groups = [('hsbc', [bank])]
    before = deepcopy(groups)
    report = enrich.run_all([], groups, [refund], '2026-09', apply=apply, root=tmp_path)
    source = report['sources']['wechat_bill']
    assert source['evidence_conflicts'] == 1
    assert source['matched'] == 0 and source['ambiguous'] == 1
    assert source['wallet_rows'] == 0 and source['wallet_rows_received'] == 2
    assert source['other_month_wallet'] == 1
    assert [i['status'] for i in report['issues']] == ['ambiguous']
    assert queue.txn_id(groups[0][1][0]) == queue.txn_id(bank)
    assert groups[0][1][0].postings == bank.postings
    assert not any(tmp_path.iterdir())
    if not apply:
        assert groups == before


@pytest.mark.parametrize('lag', [4, 7, 8])
@pytest.mark.parametrize('apply', [False, True])
def test_prior_explicit_refund_uses_shared_window_without_changing_bank_cash(
        tmp_path, monkeypatch, lag, apply):
    from importers import wallet_evidence_history as history

    bank = entry(1, 'Assets:HK:Test:9901', '3.33', 'HKD', 'WECHAT PAY REFUND')
    bank = bank._replace(date=date(2026, 9, 1), tags=frozenset({'refund'}))
    bank = bank._replace(postings=[bank.postings[0],bank.postings[1]._replace(account='Income:Uncategorized')])
    refund = WalletEvidence('imports/2026-08/wechat-main.xlsx', bank.postings[0].account,
                            'Assets:CN:WeChat:Main', bank.date - timedelta(days=lag),
                            Decimal('3.33'), 'HKD', 'Fixture shop', 'Fixture return',
                            serial='REFUND', settlement_state='refund')
    monkeypatch.setattr(history, 'load', lambda *args: {
        'evidence': (refund,), 'files': [refund.source], 'errors': [], 'dependencies': {}})
    groups = [('hsbc', [bank])]
    before = deepcopy(groups)
    report = enrich.run_all([], groups, [], '2026-09', apply=apply, root=tmp_path)
    source = report['sources']['wechat_bill']
    assert source['wallet_rows_received'] == 1
    assert source['matched'] == source['prior_month_wallet'] == int(lag <= 7)
    assert source['other_month_wallet'] == source['unmatched'] == int(lag > 7)
    assert source['ambiguous'] == source['unmatched_wallet'] == 0
    assert queue.txn_id(groups[0][1][0]) == queue.txn_id(bank)
    assert groups[0][1][0].postings == bank.postings
    assert groups[0][1][0].narration == bank.narration
    assert not any(tmp_path.iterdir())
    if not apply:
        assert groups == before


@pytest.mark.parametrize('kind', ['wechat_bill', 'alipay_bill'])
@pytest.mark.parametrize('runner', ['all', 'wallet'])
@pytest.mark.parametrize('apply', [False, True])
@pytest.mark.parametrize('unmatched_bank', [False, True])
def test_unused_prior_refund_is_only_auxiliary_not_current_missing_evidence(
        tmp_path, monkeypatch, kind, runner, apply, unmatched_bank):
    from importers import wallet_evidence_history as history

    bank = entry(1, 'Assets:HK:Test:9901', '-25', 'HKD',
                 'WECHAT PAY' if kind == 'wechat_bill' else 'ALIPAY*SHOP')
    bank = bank._replace(date=date(2026, 9, 1),
                         meta={**bank.meta, 'person_decision': {'category': ['keep']}})
    prior = WalletEvidence('imports/2026-08/fixture-wallet.xlsx', bank.postings[0].account,
                            'Assets:CN:FixtureWallet', date(2026, 8, 28), Decimal('3.33'),
                            'HKD', 'Prior fixture shop', 'Prior fixture return',
                            serial='PRIOR-REFUND', kind=kind, settlement_state='refund')
    monkeypatch.setattr(history, 'load', lambda *args: {
        'evidence': (prior,), 'files': [prior.source], 'errors': [], 'dependencies': {}})
    groups = [('hsbc', [bank] if unmatched_bank else [])]
    before = deepcopy(groups)
    if runner == 'all':
        report = enrich.run_all([], groups, [], '2026-09', apply=apply, root=tmp_path)
    else:
        report = enrich.run_wallet(groups, [prior], '2026-09', apply=apply)
    source = report['sources'][kind]
    assert source['wallet_rows'] == source['wallet_rows_received'] == source['prior_month_wallet'] == 1
    assert source['other_month_wallet'] == 0
    assert source['unmatched_wallet'] == source['ambiguous_wallet'] == source['matched'] == 0
    assert source['unmatched'] == source['bank_rows'] == int(unmatched_bank)
    assert [i['status'] for i in report['issues']] == (['unmatched'] if unmatched_bank else [])
    assert build(report)['status'] == ('attention' if unmatched_bank else 'ok')
    assert len(build(report)['issues']) == int(unmatched_bank)
    if unmatched_bank:
        final = groups[0][1][0]
        assert queue.txn_id(final) == queue.txn_id(bank)
        assert final.postings == bank.postings and final.narration == bank.narration
        assert final.meta['person_decision'] == bank.meta['person_decision']
    if not apply:
        assert groups == before
    assert not any(tmp_path.iterdir())


@pytest.mark.parametrize('kind', ['wechat_bill', 'alipay_bill'])
@pytest.mark.parametrize('state', ['funded', 'refund'])
@pytest.mark.parametrize('apply', [False, True])
def test_current_wallet_without_bank_still_reports_missing_evidence(tmp_path, kind, state, apply):
    current = WalletEvidence('fixture-current.xlsx', 'Assets:HK:Test:9901',
                              'Assets:CN:FixtureWallet', date(2026, 9, 2),
                              Decimal('3.33' if state == 'refund' else '-3.33'), 'HKD',
                              'Current fixture shop', 'Current fixture goods',
                              serial='CURRENT', kind=kind, settlement_state=state)
    prior = replace(current, source='fixture-prior.xlsx', date=date(2026, 8, 28),
                    amount=Decimal('4.44'), serial='PRIOR', settlement_state='refund')
    report = enrich.run_all([], [], [prior, current], '2026-09', apply=apply)
    source = report['sources'][kind]
    assert source['bank_rows'] == source['ambiguous_wallet'] == 0
    assert source['wallet_rows'] == 2 and source['prior_month_wallet'] == 1
    assert source['unmatched_wallet'] == 1
    assert [i['status'] for i in report['issues']] == ['missing_evidence']
    assert report['issues'][0]['evidence']['wallet']['date'] == current.date.isoformat()
    assert build(report)['issues'] == report['issues']
    assert not any(tmp_path.iterdir())


@pytest.mark.parametrize('kind', ['wechat_bill', 'alipay_bill'])
@pytest.mark.parametrize('runner', ['all', 'wallet'])
@pytest.mark.parametrize('apply', [False, True])
def test_prior_refund_with_current_bank_ambiguity_is_still_reported(
        tmp_path, monkeypatch, kind, runner, apply):
    from importers import wallet_evidence_history as history

    banks = [entry(day, 'Assets:HK:Test:9901', '3.33', 'HKD',
                   'WECHAT PAY REFUND' if kind == 'wechat_bill' else 'ALIPAY REFUND')
             ._replace(date=date(2026, 9, day)) for day in (1, 2)]
    prior = WalletEvidence('fixture-prior.xlsx', banks[0].postings[0].account,
                            'Assets:CN:FixtureWallet', date(2026, 8, 31), Decimal('3.33'),
                            'HKD', 'Prior fixture shop', 'Prior fixture return',
                            serial='AMBIGUOUS', kind=kind, settlement_state='refund')
    unused = replace(prior, date=date(2026, 8, 28), amount=Decimal('4.44'), serial='UNUSED')
    monkeypatch.setattr(history, 'load', lambda *args: {
        'evidence': (prior, unused), 'files': [prior.source], 'errors': [], 'dependencies': {}})
    groups = [('hsbc', banks)]
    before = deepcopy(groups)
    if runner == 'all':
        report = enrich.run_all([], groups, [], '2026-09', apply=apply, root=tmp_path)
    else:
        report = enrich.run_wallet(groups, [prior, unused], '2026-09', apply=apply)
    source = report['sources'][kind]
    assert source['ambiguous'] == source['bank_rows'] == 2
    assert source['ambiguous_wallet'] == 1 and source['unmatched_wallet'] == 0
    assert source['matched'] == source['unmatched'] == 0
    assert [i['status'] for i in report['issues']] == ['ambiguous', 'ambiguous']
    assert build(report)['issues'][-1]['counts'] == {'unmatched_wallet': 0, 'ambiguous_wallet': 1}
    for final, original in zip(groups[0][1], before[0][1]):
        assert queue.txn_id(final) == queue.txn_id(original)
        assert final.postings == original.postings and final.narration == original.narration
    if not apply:
        assert groups == before
    assert not any(tmp_path.iterdir())


def _cny_refund_cash(lag, count=2, platform='wechat'):
    account = 'Assets:CN:Test:9902'
    bank = entry(1, account, '3.33', 'CNY',
                 'WECHAT PAY REFUND' if platform == 'wechat' else 'ALIPAY REFUND')
    bank = bank._replace(date=date(2026, 9, 1), tags=frozenset({'refund'}),
                         meta={**bank.meta, 'person_decision': {'category': ['keep']}})
    wallets = [entry(1, account, '3.33', 'CNY', 'Original return', f'R-{i}')
               for i in range(count)]
    wallets = [e._replace(date=bank.date - timedelta(days=lag),
                           tags=frozenset({'refund'}),
                           meta={**e.meta, 'person_decision': {'category': ['keep']}})
               for e in wallets]
    kind = 'wechat_bill' if platform == 'wechat' else 'alipay_bill'
    evidence = [replace(from_transaction(e, '<fixture>', platform), kind=kind) for e in wallets]
    return [('boc', [bank]), (platform, wallets)], evidence


def _disk_facts(root):
    return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in root.rglob('*') if p.is_file()}


@pytest.mark.parametrize('lag', [4, 7])
@pytest.mark.parametrize('apply', [False, True])
@pytest.mark.parametrize('platform', ['wechat', 'alipay_cn'])
@pytest.mark.parametrize('state_conflict', [False, True])
def test_long_refund_cny_mirror_rejects_ambiguity_or_empty_kept_conflict_atomically(
        tmp_path, monkeypatch, lag, apply, platform, state_conflict):
    groups, evidence = _cny_refund_cash(lag, 1 if state_conflict else 2, platform)
    if state_conflict:
        evidence.append(replace(evidence[0], source='overlap.xlsx', settlement_state='funded'))
        assert deduplicate(evidence)['evidence'] == ()
    before = deepcopy((groups, evidence))
    refs = [(items, list(items)) for _, items in groups]
    report_path = tmp_path / 'enrich.json'
    report_path.write_text('existing report', encoding='utf-8')
    (tmp_path / 'extracted.bean').write_text('existing product', encoding='utf-8')
    monkeypatch.setenv(enrich.REPORT_ENV, str(report_path))
    disk_before = _disk_facts(tmp_path)
    if apply:
        monkeypatch.delenv('LEDGER_ROOT', raising=False)
        monkeypatch.setenv('LEDGER_MONTH', '2026-09')
        bank_imp = object()

        class WalletImporter:
            def wallet_evidence_for(self, filename):
                return evidence

        wallet_imp = WalletImporter()
        extracted = [(str(tmp_path / 'bank.pdf'), groups[0][1], '', bank_imp),
                     (str(tmp_path / 'wallet.xlsx'), groups[1][1], '', wallet_imp)]
        hook = enrich.make_hook({}, [('boc', bank_imp, 1), (platform, wallet_imp, 1)])
    with pytest.raises(ValueError, match='多个同额候选'):
        if apply:
            hook(extracted, [])
        else:
            enrich.run_all([], groups, evidence, '2026-09', apply=False)
    assert (groups, evidence) == before
    for (_, items), (original, entries) in zip(groups, refs):
        assert items is original and all(e is old for e, old in zip(items, entries))
    assert _disk_facts(tmp_path) == disk_before


@pytest.mark.parametrize('lag', [4, 7])
@pytest.mark.parametrize('apply', [False, True])
def test_old_ordinary_cny_cash_is_not_a_long_refund_mirror(tmp_path, lag, apply):
    bank = entry(1, 'Assets:CN:Test:9902', '-25', 'CNY', 'WECHAT PAY')
    bank = bank._replace(date=date(2026, 9, 1))
    old = entry(1, bank.postings[0].account, '-25', 'CNY', 'Old goods', 'OLD')
    old = old._replace(date=bank.date - timedelta(days=lag))
    current = WalletEvidence('wechat-2026-09.xlsx', bank.postings[0].account,
                             'Assets:CN:WeChat:Main', bank.date, Decimal('-25'),
                             'CNY', 'Current shop', 'Current goods', serial='CURRENT-1')
    current_evidence = [current, replace(current, serial='CURRENT-2')]
    baseline = enrich.run_all([], [('boc', [bank])], current_evidence, '2026-09', apply=False)
    groups = [('boc', [bank]), ('wechat', [old])]
    before = deepcopy(groups)
    report = enrich.run_all([], groups, [*current_evidence, from_transaction(old, '<fixture>', 'wechat')],
                             '2026-09', apply=apply)
    source = report['sources']['wechat_bill']
    assert source['ambiguous'] == 1 and source['unmatched_wallet'] == 0
    assert source['other_month_wallet'] == 1 and source['wallet_rows_received'] == 3
    assert build(report) == build(baseline)
    assert groups[1][1] == [old]
    assert queue.txn_ids(e for _, items in groups for e in items) == queue.txn_ids([bank, old])
    assert not any(tmp_path.iterdir())
    if not apply:
        assert groups == before


@pytest.mark.parametrize('lag', [4, 7])
@pytest.mark.parametrize('platform', ['wechat', 'alipay_cn'])
def test_unique_long_cny_refund_preserves_wallet_primary(lag, platform):
    groups, evidence = _cny_refund_cash(lag, 1, platform)
    wallet = groups[1][1][0]
    report = enrich.run_all([], groups, evidence, '2026-09')
    assert report['sources'][evidence[0].kind]['matched'] == 1
    assert groups[0][1] == [] and len(groups[1][1]) == 1
    assert queue.txn_id(groups[1][1][0]) == queue.txn_id(wallet)
    assert groups[1][1][0].postings == wallet.postings


@pytest.mark.parametrize('day', [4, 7])
@pytest.mark.parametrize('apply', [False, True])
@pytest.mark.parametrize('refund', [False, True])
def test_history_failure_blocks_long_refund_but_keeps_ordinary_three_day_gate(
        tmp_path, monkeypatch, day, apply, refund):
    from importers import wallet_evidence_history as history

    bank = entry(day, 'Assets:HK:Test:9901', '3.33' if refund else '-3.33', 'HKD',
                 'WECHAT PAY REFUND' if refund else 'WECHAT PAY')
    bank = bank._replace(date=date(2026, 9, day))
    current = WalletEvidence('wechat-2026-09.xlsx', bank.postings[0].account,
                             'Assets:CN:WeChat:Main', bank.date, bank.postings[0].units.number,
                             'HKD', 'Current shop', 'Current goods',
                             settlement_state='refund' if refund else 'funded')
    errors = [{'source': 'imports/2026-08/wechat-main.xlsx', 'detail': 'Unreadable prior file'}]
    monkeypatch.setattr(history, 'load', lambda *args: {
        'evidence': (), 'files': [errors[0]['source']], 'errors': errors, 'dependencies': {}})
    groups = [('hsbc', [bank])]
    before = deepcopy(groups)
    report = enrich.run_all([], groups, [current], '2026-09', apply=apply, root=tmp_path)
    source = report['sources']['wechat_bill']
    assert source['matched'] == int(not refund)
    assert source['unmatched'] == source['history_blocked_banks'] == int(refund)
    assert source['history_errors'] == errors
    assert groups[0][1][0].postings == bank.postings
    assert queue.txn_id(groups[0][1][0]) == queue.txn_id(bank)
    assert not any(tmp_path.iterdir())
    if not apply:
        assert groups == before


@pytest.mark.parametrize('day', [4, 7])
@pytest.mark.parametrize('apply', [False, True])
@pytest.mark.parametrize('platform', ['wechat', 'alipay_cn'])
def test_history_blocked_refund_with_raw_cny_cash_still_rejects_output(
        tmp_path, monkeypatch, day, apply, platform):
    from importers import wallet_evidence_history as history

    groups, evidence = _cny_refund_cash(0, 1, platform)
    groups[0][1][0] = groups[0][1][0]._replace(date=date(2026, 9, day))
    monkeypatch.setattr(history, 'load', lambda *args: {
        'evidence': (), 'files': ['prior.xlsx'], 'errors': ['Unreadable prior file'], 'dependencies': {}})
    before = deepcopy((groups, evidence))
    report_path = tmp_path / 'enrich.json'
    report_path.write_text('existing report', encoding='utf-8')
    (tmp_path / 'extracted.bean').write_text('existing product', encoding='utf-8')
    monkeypatch.setenv(enrich.REPORT_ENV, str(report_path))
    disk_before = _disk_facts(tmp_path)
    with pytest.raises(ValueError, match='多个同额候选'):
        enrich.run_all([], groups, evidence, '2026-09', apply=apply, root=tmp_path)
    assert (groups, evidence) == before
    assert _disk_facts(tmp_path) == disk_before
