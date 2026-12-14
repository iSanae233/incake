""




from core.review_catalog import decision_catalog
from core.contracts import queue_identity
from core.contracts import operation_paths
from core.domain import review_decisions
from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import date
from decimal import Decimal
from functools import partial
from pathlib import Path
import json
import re
import uuid

from core.journal.core import data
from core import entry_records as entries, review_inputs
from core.source_input_snapshot import input_snapshot
from core.account_declarations import list_accounts
from core.entry_records import account_choices, valid_date, validate_daily
from core.correction_adjustments import AMOUNT, validate_adjustment
from core.domain.correction_intent import operation_months
from core.application.market_correction import MARKET_REVIEW, missing_basis as market_basis
from core.application import month_review_issues
from core.ledger_months import impacted_closed
from core.manual_options import manual_options, option_target as _manual_option_target
from core.voucher_query import business_editor, linked_history, preview_voucher_purchase, voucher
from core.voucher_resolution import _refs_for_month, _transactions, refs_for_month, resolve_ref
from core.voucher_snapshot import snapshot as _snapshot, snapshot_changes
from core.application import write_admission
from core.application.write_admission import applying
from core.contracts.legacy_hash import correction_digest as digest, transaction_content as _txn_content

POLICY_RESTATEMENT = "policy_restatement"

OP_ID = re.compile(r'op-[0-9a-f]{32}')
OP_TYPES = ('manual_create', 'manual_update', 'manual_void', 'bill_override', 'bill_undo',
            'adjustment_create', 'adjustment_update', 'adjustment_void', 'source_link','queue_decisions','queue_balances','source_correct','voucher_update', MARKET_REVIEW, month_review_issues.REPORTING_FACT, POLICY_RESTATEMENT)


from core.contracts.errors import CorrectionError
from core.contracts.period import MONTH, correction_month as _month
from core.application.saved_review import saved_queue
from core.correction_commands import REASONS
from core.domain.correction_status import allowed_actions, public


def guard_closed(root, months, operation=None, *, queries):
    if write_admission.controlled(root):
        return
    closed = impacted_closed(root, months, has_issued=queries.month_reads.has_issued, list_months=queries.month_reads.known_months)
    if closed:
        if callable(operation):operation=operation()
        if operation is not None:
            checked=_operations(root,[operation], queries=queries)
            if len(checked)==1:operation={k:v for k,v in checked[0].items() if not k.startswith('_')}
            else:
                operation={**operation,'operation_id':checked[0]['operation_id']}
        raise CorrectionError('这个月份已经结账，请先保存为更正草稿，预览后再确认发行新版。',
                              'date', 'correction_required', 409,
                              closed_months=closed, suggested_operation=operation,
                              **({'current_ref':operation['target'],'version':operation.get('version')} if operation and operation.get('target') else {}))



def bill_suggestion(root,month,tid,values=None,undo=False, *, queries):
    found=next(((r,t) for r,t in refs_for_month(root,month, queries=queries) if r['entry_id']==tid and r['source']=='bill'),None)
    if found is None:
        hit=entries.bill_index(root, queries=queries).get(tid)
        if hit and hit.get('source_month')==month:
            found=next(((r,t) for r,t in refs_for_month(root,hit['month'], queries=queries) if r['entry_id']==tid and r['source']=='bill'),None)
    if not found:raise CorrectionError('当前凭证已变化，请重新打开记录','id','voucher_stale',409)
    ref,txn=found;version=entries.version_of(entries.content_of(txn,entries.read_override(root,month,tid, entry_files=queries.entry_files)))
    if undo:return dict(type='bill_undo',target=ref,version=version)
    aliases={'account':'category','transfer_account':'transfer_account_id'}
    patch={aliases.get(k,k):v for k,v in (values or {}).items() if k in ('account','transfer_account','note','add_rule')}
    return dict(type='bill_override',target=ref,version=version,patch=patch)














def options(root, when=None, months=None,*,kind=None,account_id=None,sub_account=None,currency=None,target_locator=None, queries):
    from core import correction_legacy, source_review
    target=_manual_option_target(root,target_locator, queries=queries)
    when=valid_date(when) if when else target.date if target is not None else date.today()
    labels={'manual_create':'补记一笔','manual_update':'更正手工记录','manual_void':'撤销手工记录',
            'bill_override':'更正账单分类','bill_undo':'撤销账单改判','adjustment_create':'新增调整凭证',
            'adjustment_update':'更正调整凭证','adjustment_void':'撤销调整凭证','source_link':'关联补传账单',
            'queue_decisions':'确认重新识别的账单','queue_balances':'更正月末余额','source_correct':'修订识别结果','voucher_update':'调整该笔凭证'}
    values=dict(reason_options=[dict(code=k,label=v,requires_text=k in ('other', 'material_prior_error')) for k,v in REASONS.items()],
                operation_types=[dict(type=t,label=labels[t],enabled=True,reason=None) for t in OP_TYPES if t in labels],
                accounts=account_choices(root,when,pol=queries.report_files.policy_files.optional_projection(root) or {}),
                limits=dict(max_operations=100,min_adjustment_lines=2,max_adjustment_lines=50,
                            amount_integer_digits=15,amount_fraction_digits=8,single_currency_adjustment=True,
                            currencies=queries.report_files.policy_files.currencies(root)),
                capabilities=dict(manual_create_mode='correction' if impacted_closed(root, [str(when)[:7]], has_issued=queries.month_reads.has_issued, list_months=queries.month_reads.known_months) else 'direct',
                                  market_review=dict(type=MARKET_REVIEW, eligible='issued_month_with_missing_quotes'),
                                  reporting_fact=dict(type=month_review_issues.REPORTING_FACT, eligible='issued_month_with_reporting_issue'),
                                  policy_restatement=dict(type=POLICY_RESTATEMENT, eligibility_href='/api/policy'),
                                  material_prior_error=dict(reason_code='material_prior_error', required_fields=['text', 'evidence'],
                                                            eligibility='issued_financial_correction')),
                manual_source_candidates=source_review.candidates(root,months, queries=queries),
                legacy_pending=correction_legacy.legacy_pending(root,months, queries=queries),
                manual_options=manual_options(root,when,kind=kind,account_id=account_id,sub_account=sub_account,currency=currency,target=target,
                                              policy_files=queries.report_files.policy_files,include_counters=True))
    return dict(revision=digest(values),**values)





def _reason(value):
    value=value or dict(code=None,text='',confirmed=False)
    allowed = {'code', 'text', 'confirmed'}
    if isinstance(value, dict) and value.get('code') == 'material_prior_error':
        allowed.add('evidence')
    if not isinstance(value,dict) or set(value)-allowed:
        raise CorrectionError('请选择更正原因','reason')
    code=value.get('code');text=value.get('text') or '';confirmed=value.get('confirmed',False)
    if code is not None and code not in REASONS:
        raise CorrectionError('请选择有效的更正原因','reason.code')
    if not isinstance(text,str) or len(text)>2000 or not isinstance(confirmed,bool):
        raise CorrectionError('请检查更正原因说明','reason')
    if confirmed and (code is None or (code=='other' and not text.strip())):
        raise CorrectionError('请先选择并说明更正原因','reason')
    if code == "material_prior_error":
        evidence = value.get("evidence")
        if not text.strip() or not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 2000:
            raise CorrectionError("请说明重大错报的性质及当时可取得的可靠资料。", "reason.evidence")
        return dict(code=code, text=text.strip(), confirmed=confirmed, evidence=evidence.strip())
    return dict(code=code,text=text.strip(),confirmed=confirmed)


def _check_reason_scope(reason, operations):
    if reason["code"] != "material_prior_error":
        return
    if any(op["type"] == POLICY_RESTATEMENT or
           (op["type"] == "voucher_update" and set(op["changes"]) == {"note"}) for op in operations):
        raise CorrectionError("重大前期差错须对应需更正的财务事实。", "reason")


def _operations(root, values, *, queries, prepare_policy=None):
    if not isinstance(values,list) or len(values)>100:
        raise CorrectionError('一个更正批次最多100项，请分批整理','operations')
    expanded=[]
    for raw in values:
        if isinstance(raw,dict) and raw.get('type')=='queue_decisions' and isinstance(raw.get('decisions'),dict) and len(raw['decisions'])>1:
            for n,(tid,decision) in enumerate(raw['decisions'].items()):
                op={**raw,'decisions':{tid:decision}}
                if n:op.pop('operation_id',None)
                expanded.append(op)
        else:expanded.append(raw)
    if len(expanded)>100:raise CorrectionError('一个更正批次最多100项，请分批整理','operations')
    weight=sum(max(1,len(op.get('balances',{}))) if isinstance(op,dict) and op.get('type')=='queue_balances' and isinstance(op.get('balances'),dict) else 1 for op in expanded)
    if weight>100:raise CorrectionError('一个更正批次最多100项，请分批整理','operations')
    result=[];targets=set();identities=set()
    for i,raw in enumerate(expanded):
        if not isinstance(raw,dict) or raw.get('type') not in OP_TYPES:
            raise CorrectionError('请选择有效的更正操作',f'operations.{i}.type')
        op=dict(raw);typ=op['type'];oid=op.get('operation_id') or 'op-'+uuid.uuid4().hex
        if typ in ('queue_decisions', 'queue_balances', MARKET_REVIEW, month_review_issues.REPORTING_FACT, POLICY_RESTATEMENT):
            op.pop('display_changes',None);op.pop('summary',None)
        if not OP_ID.fullmatch(oid) or oid in identities:
            raise CorrectionError('更正操作编号有误或重复',f'operations.{i}.operation_id')
        identities.add(oid);op['operation_id']=oid
        if typ == POLICY_RESTATEMENT:
            if len(expanded) != 1 or prepare_policy is None:
                raise CorrectionError('会计政策追溯须单独建立更正草稿。', 'operations')
            if set(op) - {'type', 'operation_id', 'month', 'rev', 'amendment'}:
                raise CorrectionError('请只提交政策版本与决议内容。', 'operations')
            prepared = prepare_policy(root, op.get('rev'), op.get('amendment'), queries=queries)
            month = prepared.record['effective_from']
            if op.get('month', month) != month:
                raise CorrectionError('所选月份与政策生效月份不符。', 'month')
            op.update(month=month, _effective_months=prepared.affected_months, _summary='追溯调整会计政策')
            result.append(op)
            continue
        if typ == month_review_issues.REPORTING_FACT:
            if any(not isinstance(row, dict) or row.get("type") != typ for row in expanded):
                raise CorrectionError("列报依据与其他更正事项请分别预览。", f"operations.{i}")
            checked = month_review_issues.prepare_operation(root, op, queries=queries)
            target = (checked["month"], checked["issue_id"])
            if target in targets:
                raise CorrectionError("同一列报事项请合并为一次修改。", f"operations.{i}")
            targets.add(target)
            result.append(checked)
            continue
        if typ == MARKET_REVIEW:
            if len(expanded) != 1 or set(op) != {'type', 'operation_id', 'month'}:
                raise CorrectionError('重核月末行情只接受一个已发行月份，并单独预览。', f'operations.{i}')
            op['month'] = _month(op['month'])
            op['_market_basis'] = market_basis(root, op['month'], queries=queries)
            op['_summary'] = '重核月末行情'
            result.append(op)
            continue
        permitted={'type','operation_id','related_original'}
        if typ=='manual_create':permitted.add('entry')
        elif typ in ('manual_update','bill_override'):permitted.update(('target','patch','version'))
        elif typ in ('manual_void','bill_undo','adjustment_void'):permitted.update(('target','version'))
        elif typ=='adjustment_create':permitted.add('voucher')
        elif typ=='adjustment_update':permitted.update(('target','version','voucher'))
        elif typ=='source_link':permitted.update(('candidate_id','revision','manual','imported','decision','scope_revision','review_id','use_source_decision','review_context'))
        elif typ=='queue_decisions':permitted.update(('month','queue_revision','decisions'))
        elif typ=='queue_balances':permitted.update(('month','queue_revision','balances','snapshot_currency'))
        elif typ=='source_correct':permitted.update(('target','version','source','source_revision','patch','decision','reset','correction_revision'))
        elif typ=='voucher_update':permitted.update(('target','edit_version','annotation_revision','changes'))
        if set(op)-permitted:
            raise CorrectionError('这项操作包含不支持的修改内容',f'operations.{i}')
        if typ=='manual_create':
            entry=op.get('entry')
            if not isinstance(entry,dict):raise CorrectionError('请填写要补记的内容',f'operations.{i}.entry')
            from core.domain.manual_double import FIELDS as DOUBLE_FIELDS, KIND as DOUBLE_KIND
            allowed=(set(DOUBLE_FIELDS) if entry.get('kind') == DOUBLE_KIND else
                     {'kind','date','account_id','sub_account','amount','currency','category','to_account_id','to_sub_account','note','payee','prepaid'})
            if set(entry)-allowed:raise CorrectionError('记账内容包含不支持的项',f'operations.{i}.entry')
            valid_date(entry.get('date'))
            if not isinstance(entry.get('amount'),str) or not AMOUNT.fullmatch(entry['amount']) or Decimal(entry['amount'])<=0:
                raise CorrectionError('请填写大于零的金额',f'operations.{i}.entry.amount')
            if entry.get('kind') not in entries.KINDS:raise CorrectionError('请选择收支或转账',f'operations.{i}.entry.kind')
            from core.application.manual_prepayment import local_quote
            if entry.get('kind') == DOUBLE_KIND:
                from core.application.manual_double import prepare
                normalized = prepare(root, entry, queries=queries)
                op['_manual_settlement'] = normalized['_basis']
            else:
                normalized=validate_daily(root,entry,policy_files=queries.report_files.policy_files,
                                          quote_lookup=partial(local_quote,queries=queries))
            op['_bound_accounts']=[normalized['account'],normalized['to_account']]
        if 'target' in permitted:
            target,txn=resolve_ref(root,op.get('target'), queries=queries)
            if target['archive'] or target['stage']!='posted':
                raise CorrectionError('请查看当前已入账记录后再更正',f'operations.{i}.target','voucher_stale',409)
            if not any(r==target for r,_ in refs_for_month(root,target['month'], queries=queries)):
                raise CorrectionError('这份原凭证已是冻结记录，请先打开当前记录',f'operations.{i}.target','voucher_stale',409)
            expected=target['source'] if typ=='voucher_update' else 'manual' if typ.startswith('manual_') else 'bill' if typ.startswith('bill_') or typ=='source_correct' else 'adjustment'
            if target['source']!=expected or not target['entry_id']:
                raise CorrectionError('这张凭证不支持所选更正操作',f'operations.{i}.target')
            key=(target['month'],target['entry_id'])
            source_business_pair=(typ=='source_correct' and op.get('decision') is None and
                any(v['type']=='queue_decisions' and v.get('month')==(target.get('source_month') or target['month'])
                    and target['entry_id'] in v['decisions'] for v in result))
            source_business_pair=source_business_pair or (typ=='voucher_update' and any(
                v['type']=='source_correct' and v.get('decision') is None and v['target']['entry_id']==target['entry_id'] for v in result))
            if key in targets and not source_business_pair and not (typ in ('source_correct','manual_update') and
                any(v['type']=='source_link' and (v.get('imported') or v.get('manual',{})).get('entry_id')==key[1] for v in result)
                and not any((v.get('target') or {}).get('entry_id')==key[1] for v in result)):
                raise CorrectionError('同一张凭证请合并为一项更正',f'operations.{i}.target')
            targets.add(key);op['target']=target
            old=entries.content_of(txn,entries.read_override(root,target['month'],target['entry_id'], entry_files=queries.entry_files) if expected=='bill' else {})
            if typ!='voucher_update' and op.get('version')!=entries.version_of(old):
                raise CorrectionError('这张凭证已有变化，请重新打开',f'operations.{i}.version','voucher_stale',409)
            if typ=='source_correct':
                from core import source_proposals
                checked=source_proposals.validate(root,op, queries=queries)
                op['_source_month']=checked['source_month']
            elif 'patch' in permitted:
                patch=op.get('patch')
                if not isinstance(patch,dict) or not patch:
                    raise CorrectionError('这张凭证不允许修改所选内容',f'operations.{i}.patch')
                try:fields=entries.manual_patch_fields(txn,patch) if expected=='manual' else entries.bill_fields_for(txn)
                except entries.EntryError as exc:raise CorrectionError(str(exc),f'operations.{i}.patch.{exc.field}') from exc
                if expected=='bill' and 'transfer_account_id' in fields:fields=(*fields,'transfer_sub_account')
                if set(patch)-set(fields):raise CorrectionError('这张凭证不允许修改所选内容',f'operations.{i}.patch')
                if 'date' in patch:valid_date(patch['date'])
                if 'amount' in patch and (not isinstance(patch['amount'],str) or not AMOUNT.fullmatch(patch['amount']) or Decimal(patch['amount'])<=0):
                    raise CorrectionError('请填写大于零的十进制金额',f'operations.{i}.patch.amount')
                if expected=='bill':
                    from core import approved_financial_facts
                    try:approved_financial_facts.guard_write(root,target['month'],[target['entry_id']],note_values=patch, read_approved=queries.correction_facts.approved_document)
                    except ValueError as exc:
                        raise CorrectionError(str(exc),f'operations.{i}.patch','protected_purpose',409) from exc
                elif expected=='manual':
                    try:changed=entries.manual_replacement_body(txn,patch)
                    except entries.EntryError as exc:raise CorrectionError(str(exc),f'operations.{i}.patch.{exc.field}') from exc
                    from core.domain.manual_double import KIND as DOUBLE_KIND
                    if changed['kind'] == DOUBLE_KIND:
                        from core.application.manual_double import prepare
                        op['_manual_settlement'] = prepare(root, changed, queries=queries, prior=txn)['_basis']
                    else:
                        validate_daily(root,changed,policy_files=queries.report_files.policy_files,prior=txn)
            if typ=='bill_undo':
                from core import approved_financial_facts
                try:approved_financial_facts.guard_write(root,target['month'],[target['entry_id']], read_approved=queries.correction_facts.approved_document)
                except ValueError as exc:raise CorrectionError(str(exc),'target','protected_purpose',409) from exc
            if typ=='voucher_update':
                from core import voucher_changes
                if any(v['type']=='voucher_update' and v['target']['entry_id']==target['entry_id'] for v in result):
                    raise CorrectionError('同一凭证请合并为一次修改。','target',status=400)
                sources=[v for v in result if v['type']=='source_correct']
                op=voucher_changes.validate_operation(root,op,validate_replacement=partial(_operations,queries=queries),
                                                      source_operations=sources, queries=queries)
        if 'voucher' in permitted:op['voucher']=validate_adjustment(root,op.get('voucher'), queries=queries)
        if op.get('related_original'):
            ref,_=resolve_ref(root,op['related_original'], queries=queries);op['related_original']=ref
        if typ=='source_link':
            from core import source_review
            if not op.get('review_context'):source_review.validate(root,op, queries=queries)
            key=((op.get('imported') or op['manual'])['month'],(op.get('imported') or op['manual'])['entry_id'])
            if key in targets and not any(v['type'] in ('source_correct','manual_update') and (v.get('target') or {}).get('entry_id')==key[1] for v in result):
                raise CorrectionError('同一账单的关联与更正请合并处理',f'operations.{i}')
            targets.add(key)
        if typ=='queue_decisions':
            month=_month(op.get('month'));decisions=op.get('decisions')
            current_revision=queries.correction_facts.review_revision(root,month)
            if not current_revision or not isinstance(op.get('queue_revision'),str) or current_revision!=op['queue_revision']:
                raise CorrectionError('确认清单已有变化，请重新读取','queue_revision','conflict',409)
            if not isinstance(decisions,dict) or not decisions:
                raise CorrectionError('请选择至少一笔需要确认的账单','decisions')
            doc=saved_queue(root,month)
            from core.review_query import project_review
            source_ops=[v for v in expanded if isinstance(v,dict) and v.get('type')=='source_correct']
            projection=project_review(root,month,doc,business_ids=tuple(decisions),source_operations=source_ops, queries=queries)
            items={r['id']:r for r in projection['doc'].get('items',[])}
            from core.domain import decision_rules as decision_model
            model_rows=decision_catalog(root,month=month,doc=projection['doc'], refund_files=queries.refund_files)
            projected_txns=dict(zip(queue_identity.txn_ids(projection['txns']),projection['txns']))
            names=review_inputs.account_names(root);changes=[]
            for tid,decision in decisions.items():
                if tid not in items:raise CorrectionError('这笔账单已不在当前确认清单中','decisions','conflict',409)
                key=(month,tid)
                if key in targets and not any(v.get('decision') is None and (v.get('target') or {}).get('entry_id')==tid for v in source_ops):
                    raise CorrectionError('同一账单不能同时确认和另作改判','decisions')
                targets.add(key)
                source_txn=dict(zip(queue_identity.txn_ids(projection['txns']),projection['txns'])).get(tid)
                old=entries.bill_index(root, queries=queries).get(tid)
                op['_effective_months']=sorted({m for m in (old['month'] if old else None,str(source_txn.date)[:7] if source_txn else None) if m})
                if decision is not None:
                    try:review_decisions.check_decision(tid,decision)
                    except review_decisions.Invalid as exc:raise CorrectionError(str(exc),exc.field) from exc
                    decision = review_decisions.with_accepted_rule(items[tid], decision)
                    combined=review_decisions.merge_business_decision(tid,items[tid].get('decision'),decision)
                    try:decision_model.validate({**items[tid],'decision':combined},model_rows,txn=projected_txns.get(tid),allow_unpriced_durable=True,
                        allow_legacy=not ('transfer_account' in decision and decision['transfer_account']!=(items[tid].get('decision') or {}).get('transfer_account')))
                    except decision_model.DecisionError as exc:raise CorrectionError(str(exc),f'decisions.{tid}.{exc.field}') from exc
                from core import approved_financial_facts
                try:approved_financial_facts.guard_write(root,month,[tid],note_values=decision, read_approved=queries.correction_facts.approved_document)
                except ValueError as exc:raise CorrectionError(str(exc),'decisions','protected_purpose',409) from exc
                old=(items[tid].get('decision') or {})
                def label(value):
                    if value is None:return '撤销确认'
                    if value.get('account'):return names.get(value['account'],value['account'])
                    if value.get('transfer_account'):return '账户间划转：'+names.get(value['transfer_account'],value['transfer_account'])
                    if value.get('refund'):return '退款及其原单关联'
                    if value.get('confirmed'):return '确认当前记法'
                    return '按确认表单处理' if any(value.values()) else '待确认'
                changes.append(dict(label=f"{items[tid].get('date',month)} {items[tid].get('payee') or '账单记录'}",before=label(old),after=label(decision)))
            op['_display_changes']=changes;op['_summary']='确认'+str(len(decisions))+'笔账单'
            op['_source_basis']=input_snapshot(root,month,source_reads=queries.source_reads)
        if typ=='queue_balances':
            month=_month(op.get('month'));balances=op.get('balances')
            current_revision=queries.correction_facts.review_revision(root,month)
            if not current_revision or not isinstance(op.get('queue_revision'),str) or current_revision!=op['queue_revision']:
                raise CorrectionError('确认清单已有变化，请重新读取','queue_revision','conflict',409)
            if not isinstance(balances,dict) or not balances:
                raise CorrectionError('请选择要更正的月末余额','balances')
            doc=saved_queue(root,month)
            allowed=set(doc.get('balances') or {})
            if set(balances)-allowed:raise CorrectionError('只能修改当前清单中的人工余额','balances')
            if 'snapshot_currency' in op:
                from core.balance_verification import amounts
                accounts = queries.report_files.policy_files.snapshot_accounts(root)
                currency = op['snapshot_currency']
                if (not isinstance(currency, str) or len(balances) != 1 or not set(balances) <= accounts):
                    raise CorrectionError('请选择一个净值账户和原币。','snapshot_currency')
                account, value = next(iter(balances.items()))
                try:
                    before, chosen = amounts(doc['balances'][account]), amounts(value)
                except ValueError as exc:
                    raise CorrectionError(str(exc),'balances') from exc
                other = lambda rows: {ccy: amount for ccy, amount in rows.items() if ccy != currency}
                if currency not in chosen or other(before) != other(chosen):
                    raise CorrectionError('本次只能补指定币种的净值。','snapshot_currency')
            names=review_inputs.account_names(root);changes=[]
            for account,value in balances.items():
                key=(month,'balance:'+account)
                if key in targets:raise CorrectionError('同一余额不能在本批重复更正','balances')
                targets.add(key)
                values=value if isinstance(value,list) else [value]
                if any(v not in ('',None) and (not isinstance(v,str) or not review_decisions.BAL_RE.fullmatch(v.strip())) for v in values):
                    raise CorrectionError('请按清单要求填写原币余额','balances')
                changes.append(dict(label=names.get(account,account),before=(doc.get('balances') or {}).get(account),after=value))
            op['_display_changes']=changes;op['_summary']='更正'+str(len(balances))+'项月末余额'
            op['_source_basis']=input_snapshot(root,month,source_reads=queries.source_reads)
        result.append(op)
    from core import source_review
    source_review.check_batch(root,result, queries=queries)
    return result



def _manual_plans(root,operations,*,drafts,existing=None,recorded_at,entry_files):
    ""
    prior={op['operation_id']:op for op in (existing or {}).get('operations',[]) if op['type']=='manual_create'}
    taken=set(entry_files.manual_index(root))
    for draft in drafts.owned_drafts(root):taken.update(op['_manual_id'] for op in draft.get('operations',[]) if op.get('_manual_id'))
    for op in operations:
        if op['type']!='manual_create':continue
        old=prior.get(op['operation_id']) or {}
        identity=old.get('_manual_id')
        if identity and identity in entry_files.manual_index(root):
            raise CorrectionError('补记的计划编号已被其他正式记录占用，请先核查。','operations','voucher_stale',409)
        op['_manual_id']=identity or entries._mint_id(root,taken=taken,entry_files=entry_files)
        op['_manual_recorded_at']=old.get('_manual_recorded_at') or recorded_at
        taken.add(op['_manual_id'])


def _draft_summary(operations, legacy):
    if legacy:
        return f"整理{len(legacy['months'])}个月的已有改动"
    if len(operations) == 1 and operations[0]['type'] == POLICY_RESTATEMENT:
        return '按修订政策重新发行报表'
    if len(operations) == 1 and operations[0]['type'] == MARKET_REVIEW:
        return f"重核 {operations[0]['month']} 月末行情"
    if operations and all(op['type'] == month_review_issues.REPORTING_FACT for op in operations):
        return "补充列报依据"
    return '修改记录'


def _source_and_facts(legacy, operations):
    from core.correction_legacy import source_update
    return (len(legacy['months']) == 1 and all(source_update(row) for row in legacy['changes'])
            and isinstance(operations,list) and operations
            and all(isinstance(op,dict) and op.get('type') == month_review_issues.REPORTING_FACT
                    and op.get('month') == legacy['months'][0] for op in operations))


def _adopted_operations(ops):
    return [{key:value for key,value in op.items() if key != 'operation_id'} for op in ops]


def create(root,body,*,queries,drafts,prepare_policy):
    if not isinstance(body,dict) or set(body)-{'idempotency_key','reason','operations','adopt_legacy'}:
        raise CorrectionError('请检查更正草稿内容')
    key=body.get('idempotency_key')
    if not isinstance(key,str) or not 1<=len(key)<=200:raise CorrectionError('请重新保存更正草稿','idempotency_key')
    with drafts.lock(root) as root:
        for existing in drafts.owned_drafts(root):
            if existing.get('_create_key')==key:
                if existing['_create_fingerprint']!=digest(body):
                    raise CorrectionError('同一次保存的内容已变化，请重新保存','idempotency_key','conflict',409)
                return dict(correction=public(existing)),False
        reason=_reason(body.get('reason'))
        from core.source_review import check_draft_owner
        check_draft_owner(body.get('operations') or [])
        if 'adopt_legacy' in body:
            from core.correction_legacy import adopt_legacy
            ops,legacy=adopt_legacy(root,body['adopt_legacy'], queries=queries)
            if 'operations' in body:
                requested = body['operations']
                if not _source_and_facts(legacy, requested):
                    raise CorrectionError('请先分别核对所选变更。','operations')
                ops = _operations(root,requested,queries=queries)
            # Different visits may have different request keys, but there is
            # just one pending adoption of the same financial facts and reason.
            for existing in drafts.owned_drafts(root):
                if (existing.get('_legacy') == legacy
                        and _adopted_operations(existing.get('operations',[])) == _adopted_operations(ops)
                        and existing.get('reason') == reason
                        and existing['state'] in ('draft','failed','previewing','ready')):
                    return dict(correction=public(existing)),False
        else:
            ops=_operations(root,body.get('operations',[]), queries=queries,prepare_policy=prepare_policy);legacy=None
        _check_reason_scope(reason, ops)
        now=drafts.timestamp();cid='cor-'+uuid.uuid4().hex
        _manual_plans(root,ops,drafts=drafts,recorded_at=now, entry_files=queries.entry_files)
        months=legacy['months'] if legacy else operation_months(ops)
        summary=_draft_summary(ops, legacy)
        d=drafts.create(root,cid,created_at=now,reason=reason,operations=ops,months=months,
                       summary=summary,create_key=key,create_fingerprint=digest(body),legacy=legacy)
        drafts.append_event(root,cid,'draft_saved','已保存更正草稿，尚未修改正式账本')
        return dict(correction=public(d)),True


def update(root,cid,body,*,request_receipt=None,queries,drafts,prepare_policy):
    if not isinstance(body,dict) or set(body)-{'revision','reason','operations'}:
        raise CorrectionError('请检查更正草稿内容')
    with drafts.lock(root) as root:
        d=drafts.load(root,cid)
        if body.get('revision')!=d['revision']:
            raise CorrectionError('更正草稿已有变化，请查看当前内容','revision','conflict',409,current=public(d))
        if 'edit' not in allowed_actions(d):raise CorrectionError('当前批次暂时不能编辑','state','busy',409)
        from core.source_review import check_draft_owner
        check_draft_owner(body.get('operations') or [],cid)
        reason=_reason(body.get('reason'));operations=_operations(root,body.get('operations',[]), queries=queries,prepare_policy=prepare_policy)
        if (d.get('_legacy') and any(op['type'] in (MARKET_REVIEW, month_review_issues.REPORTING_FACT, POLICY_RESTATEMENT) for op in operations)
                and not _source_and_facts(d['_legacy'], operations)):
            raise CorrectionError('请先分别核对所选变更。', 'operations')
        _check_reason_scope(reason, operations)
        _manual_plans(root,operations,drafts=drafts,existing=d,recorded_at=drafts.timestamp(), entry_files=queries.entry_files)
        drafts.discard_preview(root,d)
        retrying = d['state']=='failed' and bool(d.get('_execution'))
        d.update(reason=reason,operations=operations,
                 state='draft',error=None,updated_at=drafts.timestamp())
        d['months']=sorted(set(operation_months(d['operations']))|set((d.get('_legacy') or {}).get('months',[])))
        d['summary']=_draft_summary(operations, d.get('_legacy'))
        if request_receipt is not None:
            revision=digest({k:d.get(k) for k in ('id','reason','operations','legacy_pending')})
            receipts=d.setdefault('_voucher_adjust_receipts',{})
            receipts[request_receipt['key']]=dict(request=request_receipt['request'],status=201,
                response=dict(outcome='draft',correction_id=cid,revision=revision,next_action='preview' if operations else 'none'),
                sequence=max((row.get('sequence',0) for row in receipts.values()),default=0)+1)
            while len(receipts)>256:
                oldest=min((key for key in receipts if key!=request_receipt['key']),key=lambda key:receipts[key].get('sequence',0))
                receipts.pop(oldest)
        if retrying:
            # Keep the normalized execution outcome when reopening a failed task.
            d.pop('_preview',None);d.pop('_preview_request',None)
            drafts.reopen(root,d)
        else:
            d=drafts.update(root,cid,revision=body['revision'],updated_at=d['updated_at'],reason=d['reason'],
                           operations=d['operations'],months=d['months'],summary=d['summary'],
                           receipts=d.get('_voucher_adjust_receipts'))
        return dict(correction=public(d))
