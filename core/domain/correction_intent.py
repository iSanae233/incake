"""Effective periods owned by a financial correction intent."""
from copy import deepcopy
import re


AMOUNT = re.compile(r'[0-9]{1,15}(?:\.[0-9]{1,8})?')


def operation_months(operations):
    financial=[op for op in operations if op['type']!='voucher_update' or set(op['changes'])-{'note'}]
    return sorted({str(value)[:7] for op in financial for value in (
        (op.get('target') or {}).get('month'),(op.get('target') or {}).get('source_month'),(op.get('entry') or {}).get('date'),
        (op.get('patch') or {}).get('date'),(op.get('voucher') or {}).get('date'),
        (op.get('manual') or {}).get('month'),(op.get('imported') or {}).get('month'),op.get('month'),op.get('_source_month')) if value}
        |{m for op in financial for m in (*op.get('_review_months',[]),*op.get('_effective_months',[]))})


def execution_draft(draft):
    value=deepcopy(draft);value['_stored_operations']=value['operations']
    value['operations']=[deepcopy(op['_business_operation']) if op['type']=='voucher_update' else op
        for op in value['operations'] if op['type']!='voucher_update' or op.get('_business_operation')]
    return value
