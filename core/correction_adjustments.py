"""Validate an adjustment's authorized accounts, dates and exact decimal balance."""
from decimal import Decimal

from core.contracts.errors import CorrectionError
from core.domain.correction_intent import AMOUNT
from core.entry_records import account_choices, valid_date
from core.voucher_resolution import resolve_ref


def validate_adjustment(root, body, *, queries):
    if not isinstance(body,dict) or set(body)-{'date','narration','related_original','lines'}:
        raise CorrectionError('调整凭证内容不完整或包含不能修改的项','voucher')
    when=valid_date(body.get('date'));text=body.get('narration')
    if not isinstance(text,str) or not text.strip() or len(text)>1000:
        raise CorrectionError('请填写不超过1000字的凭证摘要','narration')
    lines=body.get('lines')
    if not isinstance(lines,list) or not 2<=len(lines)<=50:
        raise CorrectionError('调整凭证需要2至50行','lines')
    policy_facts = queries.report_files.policy_files.optional_projection(root) or {}
    choices={r['account']:r for r in account_choices(root,when,pol=policy_facts)};unit=None;total=Decimal(0)
    result=[]
    for i,line in enumerate(lines):
        field=f'lines.{i}'
        if not isinstance(line,dict) or set(line)-{'account','debit','credit','currency'}:
            raise CorrectionError('请检查这一行科目和借贷金额',field)
        row=choices.get(line.get('account'))
        if not row or not row['allowed']:
            raise CorrectionError(row['reason'] if row else '请选择可用于调整的科目',field+'.account')
        side=[s for s in ('debit','credit') if line.get(s) not in ('',None)]
        if len(side)!=1:
            raise CorrectionError('每行只能填写借方或贷方其中一个金额',field)
        raw=line[side[0]]
        if not isinstance(raw,str) or not AMOUNT.fullmatch(raw) or Decimal(raw)<=0:
            raise CorrectionError('请填写大于零的十进制金额，最多8位小数',field+'.'+side[0])
        currency=line.get('currency')
        if currency not in row['currencies'] or (unit is not None and currency!=unit):
            raise CorrectionError('一张调整凭证只能使用一种已配置的法币',field+'.currency')
        unit=currency
        total+=Decimal(raw) if side[0]=='debit' else -Decimal(raw)
        result.append(dict(account=line['account'],debit=raw if side[0]=='debit' else None,
                           credit=raw if side[0]=='credit' else None,currency=currency))
    if total:
        raise CorrectionError('借方与贷方合计不相等，请核对每行金额','lines')
    clean=dict(date=str(when),narration=text.strip(),lines=result)
    if body.get('related_original'):
        ref,_=resolve_ref(root,body['related_original'], queries=queries);clean['related_original']=ref
    return clean
