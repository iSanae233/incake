"""Hand-calculated August journals for three pilot formats. Synthetic books only."""
from datetime import date
from decimal import Decimal
import json

from core import close_archive, statement_models
from core.domain import cashflow
from core.domain.account_vocabulary import cn_map
from core.journal import loader
from core.journal.core.data import Transaction
from scripts import close_month
from test_community_credit import CARD, PAYMENT, REFUND, REPAY
from test_community_pipeline import BANK, MONTH
from test_pm111_reciprocal_transfers import confirm

FOOD = 'Expenses:Food'


def mapping(slug, columns, style, header=None, product='deposit'):
    from incake_connectors import convert
    config = (f'[Example]\nInput Columns = {columns}\nDate Format = {style}\n'
              f'Header Rows = {int(bool(header))}\n').encode()
    obj = convert.convert(config, source='bank2ynab', format_id=slug, product=product,
                          section='Example', header=header)
    return (json.dumps(obj, sort_keys=True, indent=2)+'\n').encode()


def verify(root, client, expected, assets, liabilities, expense):
    def check(report):
        bs = report['bs']
        assert [Decimal(str(bs[key])) for key in ('a_cny','l_cny','eq_total','check')] == [
            assets, liabilities, assets-liabilities, 0]
        assert Decimal(str(report['is']['net'])) == -expense
        assert Decimal(str(report['is']['exp_total'])) == expense
        assert report['is']['inc_total'] == 0

    for _ in range(2):
        close_month.stage_apply(MONTH)
        entries, errors, _ = loader.load_file(root/'main.bean')
        assert not errors
        txns = [t for t in entries if isinstance(t, Transaction) and t.date >= date(2026,8,1)]
        actual = sorted((t.date.isoformat(), sorted((p.account,p.units.number,p.units.currency)
                         for p in t.postings)) for t in txns)
        assert actual == sorted((day, sorted((account,Decimal(value),'CNY') for account,value in legs))
                                for day,legs in expected)
        begin, end = date(2026,8,1), date(2026,9,1)
        income = statement_models.is_model(entries,cn_map(entries),begin,end,ccys=['CNY'])
        assert (income.income_cny, income.expense_cny) == (0, expense)
        flows, _, _ = cashflow.compute_cashflow(entries,begin,end)
        assert sum(flows['CNY'].values()) == assets - 100
        check(client.get(f'/api/statements?month={MONTH}').json)
    if liabilities:
        # This synthetic card bill is due in September. Confirm before issuance.
        url = f'/api/months/{MONTH}'
        assert not client.get(url).json['period']['can_close']
        issue, = [row['input'] for row in client.get(url+'/review-issues').json['items'] if row.get('input')]
        assert issue['kind'] == 'liquidity' and issue['account'] == CARD, issue
        response = client.post(url+'/review-facts', json={
            **issue, 'classification':'current', 'source':'Synthetic card statement due 2026-09-15'})
        assert response.status_code == 200, response.json
        assert client.get(url).json['period']['can_close']
    close_month.stage_close(MONTH, offline=True)
    assert client.get(f'/api/months/{MONTH}').json['state'] == 'closed'
    issued = root/'archives'/MONTH/'v1'
    assert close_archive.verify(issued) == []
    check(close_archive.replay_statements(issued))
    saved = client.get(f'/api/statements?month={MONTH}&asof=v1').json
    assert saved['as_issued']
    check(saved)


def test_repayment_is_not_an_expense_and_remaining_debt_is_preserved(tmp_path, monkeypatch):
    from test_community_local_pipeline import admit, setup_book
    c, ids = setup_book(tmp_path,monkeypatch)
    savings = mapping('sg-hsbc-savings','Date,Payee,Inflow,skip','%d/%m/%Y')
    card = mapping('sg-hsbc-card','Date,Payee,Inflow','%d/%m/%Y',product='credit_card')
    admit(c,ids[BANK],savings,b'24/08/2026,Debit,-60.00,\n')
    admit(c,ids[CARD],card,b'04/08/2026,Shop,-100.00\n09/08/2026,Refund,20.00\n24/08/2026,Payment,60.00\n')
    close_month.stage_extract(MONTH)
    view = confirm(c,{'Shop':{'account':FOOD}, 'Refund':REFUND, 'Debit':REPAY, 'Payment':PAYMENT})
    assert all(g['resolved'] for g in view.values())
    assert view['Payment']['transfer_evidence']['state'] == 'paired'
    verify(tmp_path,c,[
        ('2026-08-04',[(CARD,-100),(FOOD,100)]),
        ('2026-08-09',[(CARD,20),(FOOD,-20)]),
        ('2026-08-24',[(BANK,-60),(CARD,60)]),
    ],40,20,80)


def test_timestamp_cutoff_two_identical_purchases_and_refund(tmp_path, monkeypatch):
    from test_community_local_pipeline import admit, setup_book
    c, ids = setup_book(tmp_path,monkeypatch)
    header = [f'Field{i}' for i in range(18)]
    columns = ','.join({3:'Date',12:'Payee',13:'Outflow'}.get(i,'skip') for i in range(18))
    rule = mapping('wise-timestamp',columns,'%Y-%m-%d %H:%M:%S',header)
    rows = [','.join(header)]
    for stamp, text, value in [('2026-08-17 10:00:00','Paper','7.00')]*2 + [
            ('2026-08-31 23:59:59','Refund','-3.25'),('2026-09-01 00:00:00','Later','999.00')]:
        rows.append(','.join({3:stamp,12:text,13:value}.get(i,'') for i in range(18)))
    seen = admit(c,ids[BANK],rule,('\n'.join(rows)+'\n').encode())
    assert [row['row'] for row in seen] == [2,3,4]
    close_month.stage_extract(MONTH)
    queue = c.get(f'/api/queue/{MONTH}').json
    decisions = {g['id']:REFUND if g['rows'][0]['narration']=='Refund' else {'account':FOOD}
                 for g in queue['groups']}
    assert len(decisions)==3
    saved = c.patch(f'/api/queue/{MONTH}',json={'rev':queue['rev'],'decisions':decisions})
    assert all(g['resolved'] for g in saved.json['queue']['groups'])
    verify(tmp_path,c,[
        ('2026-08-17',[(BANK,-7),(FOOD,7)]),
        ('2026-08-17',[(BANK,-7),(FOOD,7)]),
        ('2026-08-31',[(BANK,'3.25'),(FOOD,'-3.25')]),
    ], Decimal('89.25'),0,Decimal('10.75'))
