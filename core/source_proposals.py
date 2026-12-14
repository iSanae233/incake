"""Validate source corrections and assemble their proposed overlay records."""
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

from core.domain import policy_rules as policy
from core import decision_model, entry_records as entries
from core.application.saved_review import saved_item, saved_item_and_document
from core.approved_financial_facts import records_for
from core.application.extracted_transactions import source_index as raw_index
from core.contracts.source_evidence import overlay_error as error
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import correction_digest
from core.domain import review_decisions
from core.domain.correction_intent import AMOUNT
from core.domain.voucher_transaction import AUTO_TXN_RANK
from core.manual_options import manual_options
from core.review_catalog import decision_catalog
from core.source_effective import replace, revision
from core.voucher_resolution import refs_for_month, resolve_ref


def values(root,txn,*,policy_files):
    facts=decision_model.item_of(txn);context=decision_model.context(facts,txn)
    try:decision_model._category_source(context,'source',None)
    except decision_model.DecisionError as exc:raise error(str(exc),'source','source_correction_unsupported',400) from exc
    pol = policy_files.optional_projection(root) or {}
    if (context['currency'] not in policy.currencies(pol) or context.get('_funded')
            or not facts['counter_account'].startswith(('Income:','Expenses:'))
            or not (AUTO_TXN_RANK.keys() | {'transfer', 'reversal'}).isdisjoint(txn.tags or ())
            or (txn.meta or {}).get('approved_purpose')):
        raise error('此来源包含受保护的持仓、组合资金或专门用途，不能任意更正。','source','source_correction_unsupported',400)
    return dict(date=str(txn.date),amount=context['amount'],currency=context['currency'],
                account_id=context['source_account'],sub_account=context['source_account'])


def projection_records(root, month, operations, *, queries):
    """Validated saved-batch sources for a pure proposed business form."""
    relevant=[]
    for op in operations:
        if op['type']!='source_correct':continue
        checked=validate(root,op, queries=queries)
        if checked['source_month']==month:relevant.append((op,checked))
    replaced={v['entry_id'] for op,v in relevant}
    records=[r for r in queries.source_reads.active_overlays(root,month) if r['entry_id'] not in replaced]
    for op,checked in relevant:
        if op.get('reset'):continue
        record=dict(entry_id=checked['entry_id'],source_revision=revision(checked['raw']),effective_values=checked['effective_values'])
        record['revision']=correction_digest(record)
        records.append(record)
    return records


def validate(root,op, *, queries):
    target,txn=resolve_ref(root,op['target'], queries=queries)
    if target['source']!='bill' or target['stage']!='posted' or target.get('archive'):
        raise error('请先打开当前已入账的来源凭证。','target','source_correction_unsupported',400)
    month=target.get('source_month') or (txn.meta or {}).get('source_month') or target['month']
    current_version=entries.version_of(entries.content_of(txn,entries.read_override(root,month,target['entry_id'], entry_files=queries.entry_files)))
    if op.get('version')!=current_version:raise error('原凭证或业务改判已变化，请重新打开。','version','voucher_stale')
    if target['entry_id'] in records_for(root,month, read_approved=queries.correction_facts.approved_document):
        raise error('这笔已有受保护用途依据，请从该次来源更正处理。','source','source_correction_unsupported',400)
    record=next((r for r in queries.source_reads.active_overlays(root,month) if r['entry_id']==target['entry_id']),None)
    raw=raw_index(root,month,mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads).get(target['entry_id'])
    if op.get('reset'):
        if op.get('reset') is not True or 'patch' in op or 'decision' in op:raise error('撤回来源更正不能同时填写其他修改。','reset',status=400)
        if not record or op.get('correction_revision')!=record['revision']:raise error('该来源更正已变化，请重新打开。','correction_revision')
        return dict(source_month=month,entry_id=target['entry_id'],previous=record,raw=raw)
    if raw is None:raise error('原始来源已缺失，未创建替代原单。','source')
    source,original=resolve_ref(root,op.get('source'), queries=queries)
    if source['stage']!='extracted' or source['month']!=month or source['entry_id']!=target['entry_id'] or op.get('source_revision')!=revision(raw):
        raise error('原始来源证明已有变化，请重新打开。','source_revision')
    old=values(root,raw,policy_files=queries.report_files.policy_files);new=deepcopy(record['effective_values'] if record else old)
    patch=op.get('patch')
    if not isinstance(patch,dict) or not patch or set(patch)-{'date','amount','currency','account_id','sub_account'}:
        raise error('请选择可更正的日期、正额、币种或来源账户。','patch','source_correction_unsupported',400)
    new.update(patch)
    if 'account_id' in patch and 'sub_account' not in patch:new['sub_account']=None
    when=entries.valid_date(new['date'])
    if not isinstance(new['amount'],str) or not AMOUNT.fullmatch(new['amount']) or Decimal(new['amount'])<=0:
        raise error('来源金额须为大于零的十进制数。','amount',status=400)
    with queries.scopes.account_date(root,when):
        try:account=entries.resolve_account(root,new['account_id'],sub=new.get('sub_account'))
        except entries.EntryError as exc:raise error(str(exc),exc.field,status=400) from exc
    choice=next((r for r in entries.account_choices(root,when,pol=queries.report_files.policy_files.optional_projection(root) or {}) if r['account']==account),None)
    if not choice or not choice['allowed'] or new['currency'] not in choice['currencies']:
        raise error('来源账户在所选日期不可用或不支持该币种。','account_id',status=400)
    new.update(account_id=account,sub_account=account)
    corrected=replace(root,raw,new)
    item, document = saved_item_and_document(root, month, target['entry_id'])
    incoming=op.get('decision')
    if incoming is not None and not isinstance(incoming,dict):raise error('请通过原业务表单重新确认。','decision',status=400)
    if incoming is not None:
        if set(incoming)-set(review_decisions.DECISION_FIELDS):raise error('业务确认包含不支持的字段。','decision',status=400)
        try:review_decisions.check_decision(target['entry_id'],incoming)
        except review_decisions.Invalid as exc:raise error(str(exc),'decision',status=400) from exc
    decision=review_decisions.merge_business_decision(target['entry_id'],(item or {}).get('decision'),incoming or {})
    facts=decision_model.item_of(corrected)
    if not review_decisions.has_decision(decision) and facts['counter_account'] not in ('Expenses:Uncategorized','Income:Uncategorized'):
        # Validate the unchanged existing category too; an undeclared currency
        # must not be saved and deferred to a loader failure in the preview.
        decision={**decision,'account':facts['counter_account']}
    facts.update(id=target['entry_id'],date=new['date'],reason=(item or {}).get('reason','confirm'),decision=decision)
    business_issue=None
    try:decision_model.validate(facts,decision_catalog(root,month=month,doc=document, refund_files=queries.refund_files),txn=corrected)
    except decision_model.DecisionError as exc:
        business_issue=str(exc)
    return dict(source_month=month,entry_id=target['entry_id'],previous=record,raw=raw,
                source=source,original_values=old,effective_values=new,business_issue=business_issue)


def descriptor(root, ref, txn, *, queries):
    if ref['source']!='bill' or ref['stage']!='posted' or ref.get('archive'):return None
    month=ref.get('source_month') or (txn.meta or {}).get('source_month') or ref['month']
    record=next((r for r in queries.source_reads.active_overlays(root,month) if r['entry_id']==ref['entry_id']),None)
    version=entries.version_of(entries.content_of(txn,entries.read_override(root,month,ref['entry_id'], entry_files=queries.entry_files)))
    item = saved_item(root, month, ref['entry_id'])
    value=dict(available=False,reason=None,source_ref=deepcopy(record.get('source')) if record else None,source_revision=None,version=version,
        original_values=record.get('original_values') if record else None,
        effective_values=record.get('effective_values') if record else None,direction=None,
        editable_fields=[],options=None,decision=deepcopy((item or {}).get('decision')),
        correction_revision=record['revision'] if record else None,reset_available=record is not None,
        reset_reason=None if record else '这笔没有活动的来源更正可撤回。')
    try:
        if ref['entry_id'] in records_for(root,month, read_approved=queries.correction_facts.approved_document):
            raise error('这笔已有受保护用途依据，请从该次来源更正处理。','source','source_correction_unsupported',400)
        raw=raw_index(root,month,mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads).get(ref['entry_id'])
        if raw is None:raise error('原始来源已缺失，请先撤回旧覆盖或重新核对原件。')
        original=values(root,raw,policy_files=queries.report_files.policy_files)
        if record and record['source_revision']!=revision(raw):raise error('原始来源已变化，请先撤回旧覆盖或重新核对。')
        source=next(r for r,t in refs_for_month(root,month,stage='extracted', queries=queries) if r['entry_id']==ref['entry_id'])
        effective_values=record['effective_values'] if record else original
        direction=decision_model.context(decision_model.item_of(raw),raw)['direction']
        opts=manual_options(root,entries.valid_date(effective_values['date']),kind='income' if direction=='in' else 'expense',
                              account_id=effective_values['account_id'],currency=effective_values['currency'],
                              policy_files=queries.report_files.policy_files)
        value.update(available=True,source_ref=source,source_revision=revision(raw),original_values=original,
            effective_values=effective_values,direction=direction,editable_fields=['date','amount','currency','account_id','sub_account'],options=opts)
    except CorrectionError as exc:value['reason']=exc.detail
    return value
