""
from core.composition.ledger_queries import queries
from pathlib import Path
from datetime import date
import csv
import io
import os
import shutil
import subprocess
import sys
import json
import pytest

from core.journal.core.data import Transaction
from tests.fixtures import pdf_writer

from test_wallet_accounts import root,body
from test_wallet_instance_importers import bank,cfg,event,create
from core import booking,ledger_cache,setup,uploads,wallet_accounts as wa,queue
from core.engines import report_common
from importers import wallet_instances as wi
import close_month

REPO=Path(__file__).resolve().parents[1]


def csv_bytes(rows,nonce=''):
    stream=io.StringIO();stream.write('# ledger-demo v1\n')
    writer=csv.writer(stream)
    writer.writerow(['type','date','payee','narration','account','counter','amount','currency','ignored'])
    for row in rows:writer.writerow([*row,nonce])
    return stream.getvalue().encode('utf-8')


def hk_pdf(path,merchant,amount,month='2026-08',day='05',order='SYNTHETIC-ORDER'):
    from datetime import datetime
    written=datetime.strptime(month+'-'+day,'%Y-%m-%d').strftime('%d %b %Y')
    text=f'AlipayHK\nTransaction Statement\n{written}\n12:00:00\n{order}\nPayment\n{merchant}\n- HKD {amount}\n'
    with pdf_writer.write_pdf(path) as doc:
        page = doc.new_page()
        line_height = 15.114  # Original 11 pt Helvetica baseline spacing.
        for i, line in enumerate(text.splitlines()):
            page.text(40, 40 + i * line_height, line, fontsize=11)
    return path.read_bytes()


def test_several_wallets_use_the_real_identify_extract_and_book_chain(root,monkeypatch):
    month='2026-08'
    monkeypatch.setenv('LEDGER_ROOT',str(root));monkeypatch.setenv('LEDGER_MONTH',month)
    monkeypatch.setattr(close_month,'ROOT',root);monkeypatch.setattr(report_common,'ROOT',root)
    (root/'ledger').mkdir()
    (root/'main.bean').write_text('include "accounts.bean"\n',encoding='utf-8')
    shutil.copyfile(REPO/'config/policy-template.yaml',root/'config/policy.yaml')
    (root/'config/rules.yaml').write_text('rules: []\n',encoding='utf-8')
    (root/'config/durables.yaml').write_text('[]\n',encoding='utf-8')
    booking.save_accounts(root,[dict(account=a,date='2020-01-01',currencies=['CNY','HKD'],
        cn_l1=l1,cn_l2=name,note='') for a,l1,name in [
            ('Expenses:Food','生活费用','合成消费'),('Income:Other','其他收入','合成收入')]], queries=queries)
    wallets=[]
    for cid,alias in [('alipay_cn','Assets:CN:Alipay'),('wechat','Assets:CN:WeChat:Main')]:
        for n in range(2):
            result,_=wa.create(root,body(root,cid,key=cid+str(n),opened_on='2020-01-01'), queries=queries)
            aid=result['asset']['account_id'];wallets.append(result['asset'])
            content=csv_bytes([
                ['txn',month+'-02','Deposit','Observed income',alias,'Income:Other','10','CNY'],
                ['txn',month+'-05','Synthetic shop','Purchase',alias,'Expenses:Food','3','CNY'],
                ['bal','2026-09-01','','',alias,'','7','CNY']],nonce=aid)
            uploads.save(root,month,cid,'source.csv',content,account_id=aid)
    bid=bank(root)
    bank_rows=[['txn',month+'-02','','Deposit','Assets:HK:ZA:1234','Income:Other','10','HKD'],
               ['txn',month+'-05','','AlipayHK*Synthetic Shop A','Assets:HK:ZA:1234','Expenses:Food','3','HKD'],
               ['txn',month+'-05','','AlipayHK*Synthetic Shop B','Assets:HK:ZA:1234','Expenses:Food','4','HKD'],
               ['bal','2026-09-01','','','Assets:HK:ZA:1234','','3','HKD']]
    uploads.save(root,month,'za','statement.csv',csv_bytes(bank_rows),account_id=bid)
    hk_ids=[]
    for n,amount in [('A','3'),('B','4')]:
        result,_=wa.create(root,body(root,'alipayhk',key='hk'+n,opened_on='2020-01-01',funding_account_id=bid), queries=queries)
        aid=result['asset']['account_id'];hk_ids.append(aid)
        data=hk_pdf(root/('test-'+n+'.pdf'),'Synthetic Shop '+n,amount)
        uploads.save(root,month,'alipayhk','statement.pdf',data,account_id=aid)
    state=uploads.state(root,month)
    assert state['complete'] and len(state['channels'])==7
    identified=uploads.identify(root,month,scripts_root=REPO)
    (root/'identify-diagnostic.json').write_text(json.dumps(identified,ensure_ascii=False,indent=2),encoding='utf-8')
    assert not identified['blocking'],identified
    assert identified['alipayhk_reconcile']['counts']['matched']==2
    assert {i['account_id'] for i in identified['alipayhk_reconcile']['items']}==set(hk_ids)
    # The coordinator runs the real CLI and records its capability manifest;
    # direct beangulp output alone must not bypass the later version write gate.
    assert close_month.stage_extract(month)==0
    close_month.stage_apply(month)
    loaded=ledger_cache.load(root)
    txns=[e for e in loaded.entries if isinstance(e,Transaction)]
    assert len(txns)==11
    assert len({queue.txn_id(t) for t in txns})==len(txns)
    balances={}
    for txn in txns:
        for posting in txn.postings:
            balances[(posting.account,posting.units.currency)]=balances.get((posting.account,posting.units.currency),0)+posting.units.number
    for wallet in wallets:
        assert balances[(wallet['accounts'][0],'CNY')]==7
    assert balances[('Assets:HK:ZA:1234','HKD')]==3
    for aid in hk_ids:
        asset=next(a for a in setup.valid_assets(root) if a.get('account_id')==aid)
        assert all(not any(p.account in setup.asset_accounts(asset) for p in t.postings) for t in txns)
    # A zero-balance payment source already used by bank records has history.
    # Forward deletion must leave its old source readable during re-identify.
    from core import account_delete,accounts_registry
    old=next(a for a in setup.valid_assets(root) if a.get('account_id')==hk_ids[0])
    primary=setup.asset_accounts(old)[0]
    plan=account_delete.plan(root,primary, queries=queries)
    assert plan['can_delete'] and plan['mode']=='forward'
    account_delete.execute(root,primary,plan['token'], queries=queries)
    again=uploads.identify(root,month,scripts_root=REPO)
    assert not again['blocking'],again
    assert next(r for r in accounts_registry.generate(root) if r['id']==hk_ids[0])['status']=='deleted'


def test_next_month_refund_uses_prior_wallet_event_only_as_evidence(root,monkeypatch):
    monkeypatch.setenv('LEDGER_ROOT',str(root));monkeypatch.setenv('LEDGER_MONTH','2026-09')
    a=create(root,'alipayhk',funding_account_id=bank(root))
    rows=[['txn','2026-08-31','Synthetic Shop','Refund','Assets:HK:AlipayHK','Expenses:Food','-3','HKD']]
    uploads.save(root,'2026-08','alipayhk','statement.csv',csv_bytes(rows),account_id=a['account_id'])
    receipt=event(False,'3',day='2026-09-01',refund=True)
    groups,report=wi.reconcile_new_funding([('za',[receipt])],cfg(root),'2026-09',root)
    assert len(groups[0][1])==1 and groups[0][1][0].postings==receipt.postings
    assert groups[0][1][0].date==date(2026,9,1)
    assert report['items'][0]['wallet']['date']=='2026-08-31'
    assert report['items'][0]['account_id']==a['account_id']
    from functools import partial
    from core.application.source_history import alipayhk_dependencies as _alipayhk_dependencies
    from core.composition.source_reads import files as source_reads
    alipayhk_dependencies = partial(_alipayhk_dependencies, source_reads=source_reads)
    deps=alipayhk_dependencies(root,'2026-09')
    assert any('alipayhk-wallet-'+a['account_id'] in k for k in deps)


def test_unknown_funding_is_a_locatable_issue_and_cannot_produce_extraction(root,monkeypatch):
    month='2026-08'
    monkeypatch.setenv('LEDGER_ROOT',str(root));monkeypatch.setenv('LEDGER_MONTH',month)
    monkeypatch.setattr(close_month,'ROOT',root)
    (root/'ledger').mkdir()
    (root/'main.bean').write_text('include "accounts.bean"\n',encoding='utf-8')
    shutil.copyfile(REPO/'config/policy-template.yaml',root/'config/policy.yaml')
    (root/'config/rules.yaml').write_text('rules: []\n',encoding='utf-8')
    (root/'config/durables.yaml').write_text('[]\n',encoding='utf-8')
    a=create(root,'alipayhk')
    content=hk_pdf(root/'input.pdf','Synthetic Shop','3')
    uploads.save(root,month,'alipayhk','statement.pdf',content,account_id=a['account_id'])
    identified=uploads.identify(root,month,scripts_root=REPO)
    assert identified['blocking']
    issue=identified['payment_reconciliation']['issues'][0]
    assert issue['account_id']==a['account_id'] and issue['account_name']==a['label']
    assert 'bank' not in issue.get('evidence',{})
    with pytest.raises(close_month.CloseError):close_month.stage_extract(month)
    assert not (root/'ledger/extracted-2026-08.bean').exists()
