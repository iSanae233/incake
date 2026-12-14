"""Check one voucher edit and prepare its explicit lower-level business intent."""
from copy import deepcopy

from core import entry_records as entries, voucher_annotations as annotations
from core.domain import decision_rules as decision_model
from core.contracts import queue_identity
from core.contracts.errors import CorrectionError
from core.correction_adjustments import validate_adjustment
from core.domain import queue_business, review_decisions
from core.domain.correction_intent import operation_months
from core.review_catalog import decision_catalog
from core.voucher_query import _override, business_editor, voucher
from core.voucher_resolution import resolve_ref


def _clean(value):
    if isinstance(value,dict):return {k:_clean(v) for k,v in value.items() if not k.startswith('_')}
    if isinstance(value,list):return [_clean(v) for v in value]
    return value


def _manual_values(parts):
    from core.domain.manual_double import FIELDS, KIND

    if parts['kind'] == KIND:
        request = parts.get('double_record', {}).get('request') or parts
        out = {key: request[key] for key in FIELDS if key in request and key not in ('note', 'preview_token')}
        out['amount'] = format(parts['amount'], 'f')
        out['payee'] = parts.get('payee') or ''
        return out
    prepaid = parts.get('prepaid')
    if prepaid:
        prepaid = dict(prepaid)
        evidence = (parts.get('prepaid_quotes') or {}).get(parts['currency']) or {}
        if evidence.get('provider') == 'manual_document':
            prepaid['base_amount'] = format(parts['prepaid_cost'], 'f')
    return dict(kind=parts['kind'],date=str(parts['date']),account_id=parts['account'],
                amount=format(parts['amount'].normalize(),'f'),currency=parts['currency'],
                **({'to_account_id':parts['to_account']} if parts['kind']=='transfer' else {'category':parts['category']}),
                **({'prepaid':prepaid} if prepaid else {}),
                payee=parts.get('payee') or '')


def normalize(root,ref,txn,changes,view,*,source_operations=(),pending=None, queries):
    if not isinstance(changes,dict) or set(changes)-{'note','manual','decision','adjustment'}:
        raise CorrectionError('请检查本次修改内容。','changes',status=400)
    provided=deepcopy(changes);pending=pending or {}
    changes={**deepcopy(pending),**changes}
    modes=[key for key in ('manual','decision','adjustment') if key in changes]
    form=view['edit_form'];mode=form['business_mode']
    if len(modes)>1 or modes and modes[0]!=mode:
        raise CorrectionError('这笔记录不支持所选修改方式。','changes',status=400)
    out={}
    if 'note' in changes:
        if not form['note']['editable'] or not isinstance(changes['note'],str):
            raise CorrectionError('这笔备注不可编辑或内容不是文字。','changes.note',status=400)
        actual=annotations.state(root,ref,txn,_override(root,ref, entry_files=queries.entry_files), document=annotations.load(root,queries=queries),mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads)
        if actual['value']!=changes['note']:
            annotations.identity(root,ref,txn,mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads)
            out['note']=changes['note']
    if not modes:return out
    value=changes[mode]
    if not isinstance(value,dict) or 'note' in value:
        raise CorrectionError('请将备注填写在同一表单的备注栏。','changes.'+mode,status=400)
    try:
        if mode=='manual':
            from core.application.entry_commands import _normalize_for_write
            from core.application.manual_prepayment import local_quote
            def quote_lookup(selected, request):
                return local_quote(selected, request, queries=queries)

            initial=txn
            if pending.get('manual'):
                initial_body=entries.manual_replacement_body(txn,pending['manual'])
                initial_parts=_normalize_for_write(root,initial_body,queries=queries,quote_lookup=quote_lookup,prior=txn)
                initial=entries.build_txn(initial_parts,ref['entry_id'],str((txn.meta or {}).get(entries.META_RECORDED) or ''))
                value=provided.get('manual',{})
            body=entries.manual_replacement_body(initial,value)
            parts=_normalize_for_write(root,body,queries=queries,quote_lookup=quote_lookup,prior=initial)
            before=_manual_values({**entries.decompose(txn),'date':txn.date})
            after=_manual_values(parts)
            if before!=after:
                if 'prepaid' in before and 'prepaid' not in after:
                    after['prepaid'] = None
                if 'double_record' in parts and body.get('preview_token'):
                    after['preview_token'] = body['preview_token']
                out['manual']=after
        elif mode=='adjustment':
            clean=validate_adjustment(root,value, queries=queries)
            before=validate_adjustment(root,view['adjustment_value'], queries=queries)
            if clean!=before:out['adjustment']=clean
        else:
            b=view['business_edit'];tid=b['entry_id'];month=b['month']
            # Reuse the exact source projection and decision validation. Do not
            # write a trial queue or interpret sign/category in the client.
            from core.review_query import project_review
            projected=project_review(root,month,business_ids=(tid,),source_operations=source_operations, queries=queries)
            doc=projected['doc'];it=next((i for i in doc['items'] if i['id']==tid),None)
            if it is None:raise CorrectionError('原业务确认记录已变化，请重新打开。','changes.decision','voucher_stale',409)
            review_decisions.check_decision(tid,value)
            # A supplied decision is a complete business choice, not a deep
            # patch into a previous pending repayment/refund/purpose object.
            value = review_decisions.with_accepted_rule(it, value)
            final=review_decisions.merge_business_decision(tid,review_decisions.blank_decision(),value)
            source_txn=dict(zip(queue_identity.txn_ids(projected['txns']),projected['txns']))[tid]
            model=decision_catalog(root,month=month,doc=doc, refund_files=queries.refund_files)
            kind,norm=decision_model.validate({**it,'decision':final},model,txn=source_txn,allow_unpriced_durable=True)
            if kind in ('repayment','external_purpose','refund','borrowing','prepaid'):final[kind]=norm
            if kind not in ('durable', 'prepaid') and not queue_business.is_resolved({**it,'decision':final},model,source_txn):
                raise CorrectionError('请选择完整的记账方式后再保存。','changes.decision',status=400)
            prior=dict(it.get('decision') or {})
            # Description/audit keys are outside the business choice.
            for record in (prior,final):record.pop('note',None)
            facets=entries.category_facets(txn)
            effective=final.get('account') or (it.get('counter_account') if final.get('confirmed') else None)
            unchanged_category=(kind is None and (b.get('group') or {}).get('resolved') is True
                and it.get('reason')!='durable-confirm' and not facets['is_transfer']
                and not {'refund','repayment','borrow','durable','prepaid-service'}.intersection(txn.tags or ())
                and effective==facets['category'] and final.get('add_rule',[])==prior.get('add_rule',[])
                and not any(final.get(k)!=prior.get(k) for k in set(final)|set(prior) if k.startswith('durable')))
            if final!=prior and not unchanged_category:
                out['decision']={k:v for k,v in final.items() if k in review_decisions.DECISION_FIELDS and k!='note'}
    except entries.EntryError as exc:
        raise CorrectionError(str(exc),'changes.'+mode+('.'+exc.field if exc.field else ''),status=400) from exc
    except (decision_model.DecisionError,review_decisions.Invalid) as exc:
        raise CorrectionError(str(exc),'changes.decision'+('.'+str(exc.field) if getattr(exc,'field',None) else ''),status=400) from exc
    return out


def validate_operation(root,op,*,validate_replacement,source_operations=(), queries):
    """Persist only server-checked current bases, independent of draft revision."""
    ref,txn=resolve_ref(root,op.get('target'), queries=queries)
    if ref.get('archive') or ref['stage']!='posted' or ref['source'] not in ('manual','bill','adjustment'):
        raise CorrectionError('请先打开当前可编辑凭证。','target','voucher_stale',409)
    view=voucher(root,ref['locator'], queries=queries)
    if op.get('edit_version')!=view['edit_form']['version']:
        raise CorrectionError('凭证或备注已变化，请重新打开。','edit_version','voucher_stale',409,current_ref=ref)
    state=annotations.state(root,ref,txn,_override(root,ref, entry_files=queries.entry_files), document=annotations.load(root,queries=queries),mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads)
    if not isinstance(op.get('annotation_revision'),str) or op['annotation_revision']!=state['revision']:
        raise CorrectionError('备注已变化，请重新打开。','annotation_revision','annotation_conflict',409)
    editor=deepcopy(view)
    if source_operations:
        editor['business_edit']=business_editor(root,ref,txn,source_operations=source_operations, queries=queries)
    changes=normalize(root,ref,txn,op.get('changes'),editor,source_operations=source_operations, queries=queries)
    if not changes:raise CorrectionError('没有需要保存的修改。','changes',status=400)
    result={**op,'target':ref,'changes':changes}
    version=entries.version_of(entries.content_of(txn,_override(root,ref, entry_files=queries.entry_files)))
    if 'manual' in changes:
        lower=dict(type='manual_update',target=ref,version=version,patch=changes['manual'])
    elif 'adjustment' in changes:
        lower=dict(type='adjustment_update',target=ref,version=version,voucher=changes['adjustment'])
    elif 'decision' in changes:
        b=editor['business_edit']
        lower=dict(type='queue_decisions',month=b['month'],queue_revision=b['queue_revision'],decisions={b['entry_id']:changes['decision']})
    else:lower=None
    if lower:
        checked=validate_replacement(root,[*[_clean(v) for v in source_operations],lower])[-1]
        checked['operation_id']=op['operation_id'];result['_business_operation']=checked
        result['_effective_months']=operation_months([checked])
    return result


def apply_candidate_notes(root, draft, annotation_jobs, events, *, queries, write_notes):
    """Apply all prepared notes to the candidate before collecting their final views."""
    from core.contracts.legacy_hash import correction_digest
    from core.voucher_snapshot import snapshot

    document=annotations.load(root, queries=queries)
    for op,ref,txn,override in annotation_jobs:
        before=snapshot(root,ref,txn, queries=queries)
        annotations.change(document,root,ref,txn,op['changes']['note'],op['annotation_revision'],override=override,
            event_id='an-'+correction_digest([draft['id'],op['operation_id']]),recorded_at=draft['updated_at'],mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads)
        if not any(v['operation_id']==op['operation_id'] for v in events):events.append(dict(operation_id=op['operation_id'],before=before,after=None))
    write_notes(document)
    for op,ref,txn,override in annotation_jobs:
        event=next(v for v in events if v['operation_id']==op['operation_id'])
        if event['after'] is None:event['after']=snapshot(root,ref,txn, queries=queries)
