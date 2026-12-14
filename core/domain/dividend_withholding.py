"""Normalize verified broker withholding and retain tax-only cash movements."""
from datetime import date
from decimal import Decimal
import hashlib
import json


from core.journal.core import data

from core.contracts.importer_versions import IMPORTER_VERSIONS


VERSION = IMPORTER_VERSIONS["dividend_tax"]
EXPENSE='Expenses:Invest:Taxes'
ASSET='Assets:Receivables:Tax:IBKR'
LEGACY='Assets:Invest:IBKR:Receivable'
CASH='Assets:Invest:IBKR:Cash'


def validate_claims(doc):
    if not isinstance(doc,dict) or doc.get('version',1)!=1:raise ValueError('股息税依据格式不正确')
    claims=doc.get('claims',[])
    if not isinstance(claims,list):raise ValueError('股息税依据须逐项登记')
    for row in claims:
        start,end=str(row.get('valid_from','')),str(row.get('valid_to',''))
        if date.fromisoformat(start).isoformat()!=start or date.fromisoformat(end).isoformat()!=end or start>=end:
            raise ValueError('股息税依据须有明确有效期间')
        rate=Decimal(str(row['rate']))
        if not rate.is_finite() or not 0<=rate<=1 or not row.get('source_account') or not row.get('currency'):
            raise ValueError('股息税依据缺少账户、币种或有效税率')
        if row.get('income_type')!='ordinary_dividend' or not row.get('evidence'):
            raise ValueError('股息税依据须限定收入性质并保留确认来源')
        country=row.get('issuer_country')
        if not isinstance(country,str) or len(country)!=2 or not country.isalpha():
            raise ValueError('股息税依据须限定发行地区，不能仅凭美元币种套用协定')
        row['issuer_country']=country.upper()
        row['valid_from'],row['valid_to']=start,end
    return doc


def _claim(doc,source_account,ccy,kind,day,country):
    matches=[r for r in doc.get('claims',[]) if r['source_account']==source_account and r['currency']==ccy
             and r['income_type']==kind and r['valid_from']<=day<r['valid_to'] and r.get('issuer_country')==country]
    if len(matches)>1:raise ValueError('同笔股息命中重叠税率依据，请先核对')
    return matches[0] if matches else None


def normalize(txn,doc):
    """Raw v3 or previously normalized transaction; cash/identity stay exact."""
    if not isinstance(txn,data.Transaction) or not (txn.narration or '').startswith('Dividend: '):return txn
    meta=dict(txn.meta or {})
    old_tax=[p for p in txn.postings if p.account==LEGACY and p.units is not None]
    previous=meta.get('dividend_tax_version')
    if previous is not None and str(previous)!=str(VERSION):raise ValueError('股息税变换版本不受支持')
    cash=[p for p in txn.postings if p.account==CASH and p.units is not None]
    if not cash and not old_tax and previous is None:return txn
    if len(cash)!=1 or cash[0].cost is not None:raise ValueError('股息实际现金腿不唯一，不能推定税款')
    money=cash[0].units
    if previous is None:
        if len(old_tax)>1 or any(p.cost or p.units.currency!=money.currency for p in old_tax):
            raise ValueError('旧股息预扣税原币依据不完整')
        paid=sum((p.units.number for p in old_tax),Decimal(0));gross=money.number+paid
    else:
        paid=Decimal(meta['dividend_tax_paid']);gross=Decimal(meta['dividend_tax_gross'])
        if meta['dividend_tax_currency']!=money.currency:raise ValueError('股息税原币来源已变化')
        posted=sum((p.units.number for p in txn.postings if p.account in (EXPENSE,ASSET) and p.units and p.units.currency==money.currency),Decimal(0))
        if posted!=paid:raise ValueError('已登记税款与原始实扣不符，请重新核对')
    if paid<0 or gross<0 or gross-paid!=money.number:raise ValueError('股息毛额、实际扣税与净现金不一致')
    kind='ordinary_dividend' if '(Ordinary Dividend)' in txn.narration else 'other_dividend'
    source=str(meta.get('account') or '')
    claim=_claim(doc,source,money.currency,kind,txn.date.isoformat(),str(meta.get('dividend_issuer_country') or '').upper())
    due=gross*Decimal(str(claim['rate'])) if claim else paid
    if due>paid:raise ValueError('适用税负超过实际扣税，须核对欠税，不能只登记退税资产')
    excess=paid-due
    verified=(meta.get('dividend_source_same_currency')=='flex'
              and meta.get('dividend_source_currency')==money.currency
              and Decimal(meta['dividend_source_gross'])==gross
              and Decimal(meta['dividend_source_withheld'])==paid
              and Decimal(meta['dividend_source_net'])==money.number)
    if meta.get('dividend_source_same_currency')=='flex' and not verified:
        raise ValueError('股息原件毛额、扣税、净额或币种不一致，未更改换算价格')
    native_income=verified and kind=='ordinary_dividend'
    # Exact source decimals: no per-payment cent rounding creates refund rights.
    removed={LEGACY,EXPENSE,ASSET}
    postings=[p for p in txn.postings if p.account not in removed]
    if native_income:
        incomes=[p for p in postings if p.account.startswith('Income:')]
        if len({p.account for p in incomes})!=1 or any(p.cost or p.price for p in incomes):
            raise ValueError('股息收入科目不唯一或混入其他计量，不能自动正规化')
        # Only verified ordinary dividends are changed. No FX transaction,
        # security cost or unrelated @1 annotation enters this branch.
        if cash[0].price is not None:meta['dividend_removed_cash_price']=str(cash[0].price)
        postings=[p._replace(price=None) if p.account==CASH else p for p in postings if not p.account.startswith('Income:')]
        postings.append(incomes[0]._replace(units=data.Amount(-gross,money.currency),cost=None,price=None))
        meta['dividend_income_basis']='source_currency'
    insert=next((i for i,p in enumerate(postings) if p.account.startswith('Income:')),len(postings))
    tax=[]
    for account,value in ((EXPENSE,due),(ASSET,excess)):
        if value:tax.append(data.Posting(account,data.Amount(value,money.currency),None,None,None,None))
    postings[insert:insert]=tax
    meta.update(dividend_tax_version=str(VERSION),dividend_tax_paid=str(paid),dividend_tax_gross=str(gross),
                dividend_tax_currency=money.currency,dividend_tax_basis='scoped_confirmed_claim' if claim else 'actual_withholding',
                dividend_tax_due=str(due),dividend_tax_excess=str(excess))
    if claim:
        basis=json.dumps(claim,ensure_ascii=False,sort_keys=True,separators=(',',':'))
        meta['dividend_tax_claim_sha256']=hashlib.sha256(basis.encode('utf-8')).hexdigest()
    else:meta.pop('dividend_tax_claim_sha256',None)
    return txn._replace(meta=meta,postings=postings)


def standalone(trx,cash=CASH,expense=EXPENSE):
    """Retain unmatched debits/credits as real source cash, with credit review."""
    value=trx.amount;positive=value>0
    meta=data.new_metadata('<ibkr-tax>',0,{'account':trx.accountId if hasattr(trx,'accountId') else '',
        'tax_source_type':'tax_credit_unmatched' if positive else 'tax_debit_without_dividend',
        'tax_source_transaction':str(getattr(trx,'transactionID','') or '')})
    return data.Transaction(meta,trx.dateTime.date(),'!' if positive else '*',None,
        'IBKR tax: '+trx.description,frozenset({'refund','confirmation-needed'}) if positive else frozenset(),frozenset(),[
        data.Posting(cash,data.Amount(value,trx.currency),None,None,None,None),
        data.Posting('Income:Uncategorized' if positive else expense,None,None,None,None,None)])
