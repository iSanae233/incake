"""Monthly-sliced daily income, expense and cash flows on observed entries."""
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from core.journal.core.data import Open, Transaction
from core import report_model as rm, reporting_integrity
from core.domain.investment_facts import external_reward_amount
from core.contracts.period import month_last_day
from core.domain.cashflow import compute_cashflow
from core.domain.market_prices import exchange_rates

ZERO = Decimal(0)


NONCASH_INCOME_GROUPS=('公允价值变动损益','汇兑损益')
NONCASH_EXPENSE_GROUPS=('折旧费用',)


@dataclass(frozen=True)
class DailyIncomeStatement(rm.IncomeStatement):
    basis: str='daily_cash'


def income_statement(entries,cn,start,end,rates,currencies):


    selected=[e for e in entries if not (isinstance(e,Transaction) and start<=e.date<end
                                        and external_reward_amount(e) is not None)]
    full=rm.income_statement(selected,cn,start,end,rates,currencies)
    income=tuple(g for g in full.income if g.name not in NONCASH_INCOME_GROUPS)
    expense=tuple(g for g in full.expense if g.name not in NONCASH_EXPENSE_GROUPS)
    inc=sum((g.cny for g in income),Decimal(0));exp=sum((g.cny for g in expense),Decimal(0))
    return DailyIncomeStatement(**{**vars(full),'income':income,'expense':expense,
                                  'income_cny':inc,'expense_cny':exp,'net_cny':inc-exp})


def aggregate(entries,cn,start,end,ccys,version):
    ""
    models=[];profit=fv=fx=ZERO;cashflow=defaultdict(Decimal);rates_by_month={}
    by_month=defaultdict(list)
    declarations=[e for e in entries if isinstance(e,Open)]
    for txn in entries:
        if isinstance(txn,Transaction) and start<=txn.date<end:
            by_month[txn.date.strftime('%Y-%m')].append(txn)
    configured = ccys
    for month,transactions in sorted(by_month.items()):
        left=max(start,date.fromisoformat(month+'-01'));right=min(end,month_last_day(month)+timedelta(days=1))
        ccys = reporting_integrity.reporting_currencies(entries, configured, right)
        rates=exchange_rates(entries,right,ccys);rates_by_month[month]=rates
        # Inspect only period monetary events. An unrelated old holding's price
        # must not prevent viewing known daily income/expenses.
        reporting_integrity.ensure([*declarations,*transactions],ccys,right,rates)
        models.append(income_statement(transactions,cn,left,right,rates,ccys))
        full=rm.income_statement(transactions,cn,left,right,rates,ccys,version)
        profit+=full.net_cny
        fv+=sum((g.cny for g in full.income if g.name=='公允价值变动损益'),ZERO)
        fx+=sum((g.cny for g in full.income if g.name=='汇兑损益'),ZERO)
        flows,_,_=compute_cashflow([*declarations,*transactions],left,right)
        for ccy,categories in flows.items():
            if ccy in rates:
                for kind,value in categories.items():cashflow[kind]+=value*rates[ccy]
    if not models:
        models=[income_statement([],cn,start,end,exchange_rates(entries,end,ccys),ccys)]
    def combine(side):
        grouped={}
        for model in models:
            for group in getattr(model,side):
                bucket=grouped.setdefault(group.name,dict(rows={},cny=ZERO,ccy=defaultdict(Decimal)))
                bucket['cny']+=group.cny
                for c,v in group.ccy.items():bucket['ccy'][c]+=v
                for row in group.rows:
                    target=bucket['rows'].setdefault(row.account,dict(label=row.label,cny=ZERO,ccy=defaultdict(Decimal)))
                    target['cny']+=row.cny
                    for c,v in row.ccy.items():target['ccy'][c]+=v
        order=rm.IS_INCOME_ORDER if side=='income' else rm.IS_EXPENSE_ORDER
        names=[n for n in order if n in grouped]+sorted(set(grouped)-set(order));result=[]
        for name in names:
            b=grouped[name]
            rows=tuple(rm.Row(v['label'],account,dict(v['ccy']),v['cny']) for account,v in sorted(b['rows'].items()))
            detail=rows if len(rows)>1 or rows and rows[0].label!=name else ()
            result.append(rm.Group(name,rows,dict(b['ccy']),b['cny'],detail))
        return tuple(result)
    income,expense=combine('income'),combine('expense')
    inc=sum((g.cny for g in income),ZERO);exp=sum((g.cny for g in expense),ZERO)
    combined=replace(models[0],start=start,end=end,income=income,expense=expense,
                     income_cny=inc,expense_cny=exp,net_cny=inc-exp)
    return dict(model=combined,income=inc,expense=exp,surplus=inc-exp,profit=profit,fv=fv,fx=fx,
                cashflow=cashflow,rates=rates_by_month)
