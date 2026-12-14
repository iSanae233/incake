""
from core.composition.ledger_queries import queries
from datetime import date
from decimal import Decimal
import hashlib

import pytest
from core.journal.core import amount, data

from test_wallet_accounts import root, body
from test_alipay_closed_orders import CONFIG, source, order
from core import accounts_registry, booking, queue, setup, wallet_accounts as wa
from config import channels
from importers import wallet_instances as wi, alipayhk_reconcile as rec


@pytest.fixture(autouse=True)
def selected_root(root,monkeypatch):
    monkeypatch.setenv('LEDGER_ROOT',str(root))


def cfg(root):
    from core.composition.wallet_imports import wallet_reads

    return {**CONFIG,'_wallet_reads':wallet_reads,'_ledger_root':root,'importers':{**CONFIG['importers'],
            'wechat':dict(account='Assets:CN:WeChat:Main',lingqiantong_account='Assets:CN:WeChat:LingQianTong'),
            'alipayhk':dict(funding_account=None)}}


def create(root,cid,key='one',**kwargs):
    response,_=wa.create(root,body(root,cid,key=key,opened_on=kwargs.pop('opened_on','2020-01-01'),**kwargs), queries=queries)
    return next(a for a in setup.valid_assets(root) if a.get('account_id')==response['asset']['account_id'])


def generic(path,account,comment='unique'):
    path.write_text('# ledger-demo v1\ntype,date,payee,narration,account,counter,amount,currency,ignored\n'
                    f'txn,2026-10-05,Synthetic shop,Purchase,{account},Expenses:Food,3,CNY,{comment}\n',encoding='utf-8')
    return path


@pytest.mark.parametrize('cid,alias', [('alipay_cn','Assets:CN:Alipay'),('wechat','Assets:CN:WeChat:Main')])
def test_substitute_csv_is_owned_only_by_its_selected_wallet(root,cid,alias):
    a=create(root,cid,'a');b=create(root,cid,'b')
    path=generic(root/channels.wallet_target(channels.by_id(cid),'2026-10',a['account_id'],'.csv'),alias)
    first,second=wi.Importer(cfg(root),root,a),wi.Importer(cfg(root),root,b)
    assert isinstance(first.name,str) and first.name!=second.name
    assert first.identify(str(path)) and not second.identify(str(path))
    rows=first.extract(str(path))
    assert rows[0].postings[0].account==setup.asset_accounts(a)[0]
    assert rows[0].meta['source_account_id']==a['account_id']
    with pytest.raises(ValueError):second.extract(str(path))


def test_primary_alipay_gbk_uses_its_own_balance(root):
    a=create(root,'alipay_cn')
    name=channels.wallet_target(channels.by_id('alipay_cn'),'2026-10',a['account_id'])
    path=source(root,[order(**{'交易时间':'2026-10-05 12:00:00','交易分类':'餐饮美食',
                              '收/支':'支出','收/付款方式':'余额','交易状态':'交易成功'})],name=name)
    imp=wi.Importer(cfg(root),root,a)
    assert imp.identify(str(path))
    rows=imp.extract(str(path))
    assert rows and rows[0].postings[0].account==setup.asset_accounts(a)[0]
    assert rows[0].meta['source_account_id']==a['account_id']


def test_primary_wechat_xlsx_uses_its_own_balance(root):
    from test_xlsx_fallback import build_wechat_xlsx
    import datetime
    a=create(root,'wechat')
    path=root/channels.wallet_target(channels.by_id('wechat'),'2026-10',a['account_id'])
    build_wechat_xlsx(path,[(datetime.datetime(2026,10,5,12,0),'商户消费','合成店','合成商品',
                            '支出',3,'零钱','支付成功','SYNTHETIC-SERIAL','SYNTHETIC-ORDER','/')])
    imp=wi.Importer(cfg(root),root,a)
    assert imp.identify(str(path))
    rows=imp.extract(str(path))
    assert rows and rows[0].postings[0].account==setup.asset_accounts(a)[0]


@pytest.mark.parametrize('cid',['alipay_cn','wechat'])
def test_two_same_card_wallets_keep_distinct_evidence_without_duplicate_hk_cash(root,cid):
    bid=bank(root)
    a=create(root,cid,'a');b=create(root,cid,'b')
    config=cfg(root);config['card_accounts']={'Assets:HK':{'ZA':['1234']}}
    evidence=[]
    for asset in (a,b):
        path=root/channels.wallet_target(channels.by_id(cid),'2026-10',asset['account_id'])
        if cid=='alipay_cn':
            source(root,[order(**{'交易时间':'2026-10-05 12:00:00','交易分类':'餐饮美食',
                '收/支':'支出','收/付款方式':'众安银行(1234)','交易状态':'交易成功'})],name=path.name)
        else:
            from test_xlsx_fallback import build_wechat_xlsx
            import datetime
            build_wechat_xlsx(path,[(datetime.datetime(2026,10,5,12,0),'商户消费','合成店','合成商品',
                '支出',3,'众安银行(1234)','支付成功','SYNTHETIC-SERIAL','SYNTHETIC-ORDER','/')])
        imp=wi.Importer(config,root,asset)
        assert imp.identify(str(path))
        assert imp.extract(str(path))==[]
        items=imp.wallet_evidence_for(str(path))
        assert len(items)==1 and items[0].account=='Assets:HK:ZA:1234'
        assert items[0].wallet_account==setup.asset_accounts(asset)[0]
        evidence.extend(items)
    assert evidence[0].wallet_account!=evidence[1].wallet_account


def test_new_source_ids_are_distinct_and_old_id_bytes_are_unchanged(root):
    a=create(root,'wechat','a');b=create(root,'wechat','b')
    first=generic(root/channels.wallet_target(channels.by_id('wechat'),'2026-10',a['account_id'],'.csv'),
                  'Assets:CN:WeChat:Main','one')
    second=generic(root/channels.wallet_target(channels.by_id('wechat'),'2026-10',b['account_id'],'.csv'),
                   'Assets:CN:WeChat:Main','two')
    entries=[]
    for asset,path in [(a,first),(b,second)]:
        imp=wi.Importer(cfg(root),root,asset);assert imp.identify(str(path));entries.extend(imp.extract(str(path)))
    assert queue.txn_id(entries[0])!=queue.txn_id(entries[1])
    old=entries[0]._replace(meta={k:v for k,v in entries[0].meta.items()
                               if k not in ('source_account_id','source_instance_version')})
    text=f'{old.date}|{old.postings[0].units}|{old.payee}|{old.narration}'
    expected=f"{old.date:%m%d}-"+hashlib.sha1(text.encode()).hexdigest()[:6]
    assert queue.txn_id(old)==expected


def test_new_instance_does_not_silently_move_its_open_date_to_fit_older_bills(root):
    a=create(root,'wechat',opened_on='2026-10-20')
    path=generic(root/channels.wallet_target(channels.by_id('wechat'),'2026-10',a['account_id'],'.csv'),
                 'Assets:CN:WeChat:Main')
    imp=wi.Importer(cfg(root),root,a)
    assert imp.identify(str(path))
    with pytest.raises(ValueError,match='开始记账日期'):imp.extract(str(path))


def test_legacy_importers_cannot_claim_a_new_namespaced_file(root):
    from importers import alipay_cn,demo_csv
    a=create(root,'alipay_cn')
    path=generic(root/channels.wallet_target(channels.by_id('alipay_cn'),'2026-10',a['account_id']),
                 'Assets:CN:Alipay')
    original=alipay_cn.Importer(cfg(root));demo=demo_csv.Importer()
    bound=wi.bind([('alipay_cn',original,5),('demo_csv',demo,1)],cfg(root),root)
    assert not original.identify(str(path)) and not demo.identify(str(path))
    assert [(cid,version) for cid,_imp,version in bound]==[('alipay_cn',5),('demo_csv',1),('alipay_cn',5)]


def bank(root):
    setup._write(root,dict(version=1,assets=[*setup.valid_assets(root),dict(channel='za',tail='1234',label='合成银行')]))
    booking.save_accounts(root,[dict(account='Assets:HK:ZA:1234',date='2020-01-01',
        currencies=['HKD','CNY'],cn_l1='银行存款',cn_l2='合成银行',note='')], queries=queries)
    return next(r['id'] for r in accounts_registry.generate(root) if r['beancount_accounts']==['Assets:HK:ZA:1234'])


def event(wallet,number,*,source_id=None,day='2026-10-05',currency='HKD',name='Synthetic Shop',refund=False):
    meta=data.new_metadata('synthetic.pdf',1)
    if source_id:meta.update(source_account_id=source_id,source_instance_version=2,wallet_funding_candidate=True)
    return data.Transaction(meta,date.fromisoformat(day),'*',name if wallet else '',
        'Refund' if wallet and refund else 'Payment' if wallet else 'AlipayHK*'+name,
        frozenset({'refund'}) if refund else frozenset(),frozenset(),[
            data.Posting('Assets:HK:ZA:1234',amount.Amount(Decimal(number),currency),None,None,None,None),
            data.Posting('Expenses:Uncategorized',None,None,None,None,None)])


def test_alipayhk_missing_funding_accepts_upload_but_cannot_extract_cash(root):
    a=create(root,'alipayhk')
    path=generic(root/channels.wallet_target(channels.by_id('alipayhk'),'2026-10',a['account_id'],'.csv'),
                 'Assets:HK:AlipayHK')
    imp=wi.Importer(cfg(root),root,a)
    assert imp.identify(str(path))
    with pytest.raises(ValueError,match='出资账户'):imp.extract(str(path))


def test_no_activity_hk_document_does_not_invent_or_require_any_funding(root):
    a=create(root,'alipayhk')
    path=root/channels.wallet_target(channels.by_id('alipayhk'),'2026-10',a['account_id'],'.csv')
    path.write_text('# ledger-demo v1\ntype,date,payee,narration,account,counter,amount,currency\n',encoding='utf-8')
    imp=wi.Importer(cfg(root),root,a)
    assert imp.identify(str(path)) and imp.extract(str(path))==[]


@pytest.mark.parametrize('bank_amount,bank_currency,status',[('-3','HKD','matched'),('-2','HKD','amount_conflict'),('-2','CNY','amount_conflict')])
def test_hk_configured_account_never_proves_cash_without_bank_fact(root,bank_amount,bank_currency,status):
    a=create(root,'alipayhk',funding_account_id=bank(root))
    w=event(True,'-3',source_id=a['account_id']);b=event(False,bank_amount,currency=bank_currency)
    with pytest.raises(ValueError,match='资金凭据'):
        wi.reconcile_new_funding([('alipayhk',[w])],cfg(root),'2026-10',root)
    groups,report=wi.reconcile_new_funding([('alipayhk',[w]),('za',[b])],cfg(root),'2026-10',root)
    assert groups[0][1]==[] and groups[1][1][0].postings==b.postings
    assert groups[1][1][0].date==b.date
    assert groups[1][1][0].meta['wallet_source_account_id']==a['account_id']
    assert report['counts']=={status:1}
    assert queue.txn_id(groups[1][1][0])==queue.txn_id(b)


def test_same_bank_and_amount_for_two_wallets_is_not_guessed(root):
    bid=bank(root)
    a=create(root,'alipayhk','a',funding_account_id=bid);b=create(root,'alipayhk','b',funding_account_id=bid)
    wallets=[event(True,'-3',source_id=x['account_id']) for x in (a,b)]
    with pytest.raises(ValueError):
        wi.reconcile_new_funding([('alipayhk',wallets),('za',[event(False,'-3')])],cfg(root),'2026-10',root)


def test_month_end_refund_waits_for_bank_without_a_cash_entry(root):
    a=create(root,'alipayhk',funding_account_id=bank(root))
    refund=event(True,'3',source_id=a['account_id'],day='2026-10-31',refund=True)
    groups,report=wi.reconcile_new_funding([('alipayhk',[refund])],cfg(root),'2026-10',root)
    assert groups[0][1]==[] and report['counts']=={'refund_pending':1}


def test_funding_candidates_and_write_guard_have_the_same_cash_scope(root):
    a=create(root,'alipay_cn','a');create(root,'wechat','w');bid=bank(root)
    create(root,'alipayhk','hk')
    choices=wa.funding_choices(root)
    assert len(choices)==3
    for row in choices:
        assert row['sub_accounts']
        for sub in row['sub_accounts']:
            assert wa.funding_account(root,row['account_id'],sub=sub['account'])==sub['account']
            assert sub['currencies']
            assert sub['name']
    ali=next(x for x in choices if x['account_id']==a['account_id'])
    assert len(ali['sub_accounts'])==2  # Credit payment is not cash funding.
    with pytest.raises(wa.WalletError) as error:
        wa.funding_account(root,a['account_id'])
    assert error.value.field=='funding_sub_account' and len(error.value.options)==2
    with pytest.raises(wa.WalletError):
        wa.funding_account(root,a['account_id'],sub=setup.asset_accounts(a)[2])
    assert wa.funding_account(root,bid)=='Assets:HK:ZA:1234'
    booking.save_accounts(root,[dict(account='Assets:HK:Manual',date='2020-01-01',currencies=['HKD'],
        cn_l1='银行存款',cn_l2='没有导入通路的手工银行',note='')], queries=queries)
    manual=next(r['id'] for r in accounts_registry.generate(root) if r['beancount_accounts']==['Assets:HK:Manual'])
    assert manual not in {x['account_id'] for x in wa.funding_choices(root)}
    with pytest.raises(wa.WalletError):wa.funding_account(root,manual)


def test_true_funding_wallet_balance_can_supply_its_own_observed_cash(root):
    a=create(root,'alipay_cn','funding')
    leaf=setup.asset_accounts(a)[0]
    hk=create(root,'alipayhk','hk',funding_account_id=a['account_id'],funding_sub_account=leaf)
    w=event(True,'-3',source_id=hk['account_id'])
    w=w._replace(postings=[w.postings[0]._replace(account=leaf),w.postings[1]])
    observed=data.Transaction(data.new_metadata('observed.csv',1),w.date,'*',
        'AlipayHK*Synthetic Shop','Observed balance debit',frozenset(),frozenset(),[
            data.Posting(leaf,amount.Amount(Decimal('-2'),'CNY'),None,None,None,None),
            data.Posting('Expenses:Food',amount.Amount(Decimal('2'),'CNY'),None,None,None,None)])
    observed=observed._replace(meta={**observed.meta,'source_account_id':a['account_id'],'source_instance_version':2})
    groups,report=wi.reconcile_new_funding([('alipayhk',[w]),('alipay_cn',[observed])],cfg(root),'2026-10',root)
    result=groups[1][1][0]
    assert groups[0][1]==[] and result.postings==observed.postings
    assert queue.txn_id(result)==queue.txn_id(observed)
    fact=report['items'][0]
    assert fact['account_id']==hk['account_id'] and fact['account_name']
    assert fact['bank']['account']==leaf and fact['bank']['account_cn']==a['label']
    assert fact['bank']['amount']=='-2' and fact['bank']['currency']=='CNY'
    assert fact['wallet']['account']==setup.asset_accounts(hk)[0]
    from core.payment_reconciliation import build
    issue=build(None,report)['issues'][0]
    assert issue['account_id']==hk['account_id'] and issue['evidence']['bank']['account_cn']==a['label']
    missing=observed._replace(payee='Alipay*Synthetic Shop')
    with pytest.raises(ValueError):
        wi.reconcile_new_funding([('alipayhk',[w]),('alipay_cn',[missing])],cfg(root),'2026-10',root)


@pytest.mark.parametrize('provider,filename',[('wechat','observed.xlsx'),('demo_csv','wechat-main-2026-10.csv')])
def test_another_wallets_same_card_row_is_not_an_independent_bank_original(root,provider,filename):
    hk=create(root,'alipayhk',funding_account_id=bank(root))
    w=event(True,'-3',source_id=hk['account_id'])
    mirror=event(False,'-3')._replace(meta=data.new_metadata(filename,1))
    with pytest.raises(ValueError) as error:
        wi.reconcile_new_funding([('alipayhk',[w]),(provider,[mirror])],cfg(root),'2026-10',root)
    assert error.value.items[0]['account_id']==hk['account_id']
    assert 'bank' not in error.value.items[0]
