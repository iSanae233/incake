"""Issuability checks against the existing Decimal accounting models.

Input grammar is not a promise that legacy numeric JSON/Excel can retain its
cents. No input or old API is rounded/retyped to make this check pass.
"""
from dataclasses import fields,is_dataclass
from datetime import date
from decimal import Decimal,InvalidOperation
import json

from core import report_model,reporting_integrity


def quantized(value):
    result=round(value,2)
    return Decimal('0.00') if result==0 else result


def precision_problem(value, path, *, encode):
    ""




    try:
        expected=quantized(value)
        emitted=Decimal(str(json.loads(json.dumps(encode(value)))))
        digits=list(expected.as_tuple().digits)
        while len(digits)>1 and digits[-1]==0:digits.pop()
        if not expected.is_finite() or emitted!=expected or len(digits)>15:
            return dict(field=path,expected=format(expected,'f'),serialized=str(emitted))
    except (ValueError,OverflowError,InvalidOperation):
        return dict(field=path,expected=str(value),serialized=None)
    return None


def inspect(entries,month,*,currencies,equity_technical,version,counterparty_presentation=None,
            cashflow_presentation=None):
    from core import statement_payloads as rj
    es=entries
    end=rj.cutoff_of(month);start=date.fromisoformat(month+'-01')
    ccys=reporting_integrity.reporting_currencies(es,currencies,end)
    cn=report_model.cn_map(es)
    rates=rj.rates_at(es,end,ccys=ccys)
    reporting_integrity.ensure(es,ccys,end,rates)
    bs=rj.bs_model(es,cn,end,ccys=ccys,eq_tech=equity_technical,accounting_version=version,
                   counterparty_presentation=counterparty_presentation)
    income=rj.is_model(es,cn,start,end,ccys=ccys,accounting_version=version)
    cashflow=rj.cf_model(es,start,end,ccys=ccys,cashflow_presentation=cashflow_presentation)
    problems=[]
    def check(value,path):
        if isinstance(value,Decimal):
            problem=precision_problem(value,path,encode=rj.num)
            if problem is not None:problems.append(problem)
        elif is_dataclass(value):
            for field in fields(value):
                if field.name not in ('rates','rates_open','opening_rates','closing_rates'):
                    check(getattr(value,field.name),path+'.'+field.name)
        elif isinstance(value,dict):
            for key,part in value.items():check(part,path+'.'+str(key))
        elif isinstance(value,(tuple,list)):
            for i,part in enumerate(value):check(part,path+'.'+str(i))
    for key,model in (('bs',bs),('is',income),('cf',cashflow)):check(model,key)
    cash=sum((g.cny for g in bs.assets if g.name=='货币资金'),Decimal(0))
    metrics={k:format(quantized(v),'f') for k,v in dict(assets=bs.assets_cny,liabilities=bs.liabs_cny,
        equity=bs.equity.total_cny,net_profit=income.net_cny,cash=cash).items()}
    return metrics,problems
