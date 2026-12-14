"""One versioned edit intent; annotations save directly, finance uses corrections."""
from core.review_query import decision_catalog
from core.contracts import write_receipt as wire
from copy import deepcopy
from decimal import Decimal,InvalidOperation
from pathlib import Path

from core import voucher_annotations as annotations

from core.voucher_query import COMMAND, TARGET_KIND, _annotation_scope, _override, enrich, observe, readonly
from core.voucher_resolution import resolve_posted as resolve
from core.domain.correction_intent import execution_draft
from core.voucher_changes import _clean, normalize




def _response(value, status, named, receipt=None):
    if named:
        if not receipt:
            from core.application import corrections as c
            raise c.CorrectionError('本次保存尚无可核实的备注回执。','idempotency_key','receipt_unavailable',409)
        return {**value, 'receipt': receipt}, status
    return value, status


def _stored_response(record, named):
    return _response(record['response'], record['status'], named, record.get('receipt'))


MAX_RECEIPTS=256










def inspect(root,body, *, queries):
    from core.application import corrections as c
    if not isinstance(body,dict) or set(body)-{'phase','target','version','changes','plan_token','idempotency_key','correction_id','draft_revision'}:
        raise c.CorrectionError('请检查凭证修改请求。',status=400)
    if bool(body.get('correction_id'))!=bool(body.get('draft_revision')):
        raise c.CorrectionError('更正批次和版本须同时提供。','draft_revision',status=400)
    ref,txn=c.resolve_ref(root,body.get('target'), queries=queries)
    if ref.get('archive') or ref['stage']!='posted':raise c.CorrectionError('请先查看当前记录后修改。','target','voucher_stale',409)
    context={k:body[k] for k in ('correction_id','draft_revision') if body.get(k)}
    view=c.voucher(root,ref['locator'],**context, queries=queries)
    if not view['edit_form']['available']:raise c.CorrectionError(view['edit_form']['reason'],'target',status=400)
    if body.get('version')!=view['edit_form']['version']:
        raise c.CorrectionError('记录或备注已有变化，请重新打开。','version','voucher_stale',409,current_ref=view['current_ref'])
    draft=queries.correction_facts.correction_draft(root,body['correction_id']) if context else None
    sources=[op for op in draft['operations'] if op['type']=='source_correct'] if draft else []
    pending=next((op for op in draft['operations'] if op['type']=='voucher_update' and op['target']['entry_id']==ref['entry_id']),None) if draft else None
    if pending and pending['edit_version']!=c.voucher(root,ref['locator'], queries=queries)['edit_form']['version']:
        raise c.CorrectionError('已保存计划引用的凭证或备注已变化，请重新核对。','version','voucher_stale',409,current_ref=ref)
    changes=normalize(root,ref,txn,body.get('changes'),view,source_operations=sources,pending=pending['changes'] if pending else None, queries=queries)
    outcome=('noop' if pending and changes==pending['changes'] else 'draft_only' if pending and not changes else
        'preview_required' if (set(changes)-{'note'} or changes and draft and draft['operations']) else 'metadata_only' if changes else 'noop')
    others=[op for op in draft['operations'] if op is not pending] if draft else []
    annotation_plan=(outcome=='preview_required' and set(changes)=={'note'} and draft is not None
        and all(op['type']=='voucher_update' and set(op['changes'])=={'note'} for op in others))
    token=c.digest(dict(root=queries.scopes.root_key(root),ref=ref,version=body['version'],changes=changes,context=context))
    public=dict(outcome=outcome,plan_token=token,impact=dict(status='requires_preview' if outcome=='preview_required' and not annotation_plan else 'known',
        notice='将先预览本次修改对账目的实际影响，确认后再执行。' if outcome=='preview_required' and not annotation_plan else None),
        next_action={'noop':'none','metadata_only':'save','draft_only':'save','preview_required':'preview'}[outcome])
    return public,dict(ref=ref,txn=txn,view=view,changes=changes,draft=draft,sources=sources)


def _canonical(value,key=None):
    if isinstance(value,dict):return {k:_canonical(v,k) for k,v in value.items() if k not in ('phase','idempotency_key')}
    if isinstance(value,list):return [_canonical(v) for v in value]
    if key in ('amount','principal','interest','debit','credit') and isinstance(value,str):
        try:
            number=Decimal(value)
            if number.is_finite():return format(number.normalize(),'f')
        except InvalidOperation:pass
    return value



def _record(root,records,key,value,*,persist):
    records[key]={**value,'sequence':max((row.get('sequence',0) for row in records.values()),default=0)+1}
    while len(records)>MAX_RECEIPTS:
        oldest=min((item for item in records if item!=key),key=lambda item:records[item].get('sequence',0))
        records.pop(oldest)
    persist(root,records)


def submit(root,body,*,named=False,queries,write_notes,requests,draft_actions,write_scope):
    from core.application import corrections as c
    if not isinstance(body,dict) or body.get('phase') not in ('inspect','save'):
        raise c.CorrectionError('请检查修改请求阶段。','phase',status=400)
    if body['phase']=='inspect':
        result, plan = inspect(root,body, queries=queries)
        if named:
            result['receipt_scope'] = (_annotation_scope(root, plan['ref'], plan['txn'], queries=queries)
                                       if result['outcome'] == 'metadata_only' else None)
        return result,200
    key=body.get('idempotency_key')
    if not isinstance(key,str) or not 1<=len(key)<=200:
        raise c.CorrectionError('请重新提交本次修改。','idempotency_key',status=400)
    intent = key
    digest=c.digest(_canonical(body));key=c.digest(key)
    with write_scope(root):
        receipts=requests.read(root);old=receipts.get(key)
        if old:
            if old['request']!=digest:raise c.CorrectionError('同一次保存的内容已变化，请重新提交。','idempotency_key','conflict',409)
            if old.get('response') is not None:return _stored_response(old,named)
            ann=annotations.load(root, queries=queries);saved=ann['requests'].get(key)
            if saved:
                try:_record(root,receipts,key,saved,persist=requests.save)
                except OSError:pass # The authoritative annotation receipt is already durable.
                return _stored_response(saved,named)
            found=next((d for d in queries.correction_facts.owned_corrections(root) if d.get('_create_key')=='voucher-adjust:'+key+':'+digest),None)
            if found:
                response=dict(outcome='draft',correction_id=found['id'],revision=found['revision'],next_action='preview')
                try:_record(root,receipts,key,dict(request=digest,response=response,status=201),persist=requests.save)
                except OSError:pass # The existing correction draft is the durable outcome.
                return _response(response,201,named)
            resumed=next((d['_voucher_adjust_receipts'][key] for d in queries.correction_facts.owned_corrections(root) if key in d.get('_voucher_adjust_receipts',{})),None)
            if resumed:
                if resumed['request']!=digest:raise c.CorrectionError('同一次修改的内容已变化。','idempotency_key','conflict',409)
                try:_record(root,receipts,key,resumed,persist=requests.save)
                except OSError:pass
                return _stored_response(resumed,named)
        result,plan=inspect(root,body, queries=queries)
        if body.get('plan_token')!=result['plan_token']:
            raise c.CorrectionError('本次修改依据已变化，请重新检查。','plan_token','conflict',409)
        if named and result['outcome'] != 'metadata_only':
            raise c.CorrectionError('选定的回执仅支持本次备注保存。','target','receipt_context',409)
        _record(root,receipts,key,dict(request=digest,response=None,status=None),persist=requests.save)
        receipt = None
        if result['outcome']=='noop':response,status=dict(outcome='unchanged'),200
        elif result['outcome']=='metadata_only':
            doc=annotations.load(root, queries=queries);ref=plan['ref'];txn=plan['txn']
            state=annotations.state(root,ref,txn,_override(root,ref, entry_files=queries.entry_files),document=doc,mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads)
            annotations.change(doc,root,ref,txn,plan['changes']['note'],state['revision'],override=_override(root,ref, entry_files=queries.entry_files),event_id='an-'+key,mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads)
            updated=enrich(root,ref,txn,plan['view'],document=doc,queries=queries)
            after = annotations.state(root, ref, txn, _override(root, ref, entry_files=queries.entry_files), document=doc,mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads)
            binding = wire.scope(queries.scopes.root_key(root), TARGET_KIND, after['key'])
            receipt = wire.receipt(binding, intent, COMMAND, outcome='committed',
                                   effect='metadata', revision=after['revision'],
                                   invalidations=[wire.invalidation('vouchers', after['key'], after['revision'])])
            response,status=dict(outcome='saved',voucher=updated),200
            doc['requests'][key]=dict(request=digest,response=response,status=status,receipt=receipt,
                sequence=max((row.get('sequence',0) for row in doc['requests'].values()),default=0)+1)
            while len(doc['requests'])>MAX_RECEIPTS:
                oldest=min((item for item in doc['requests'] if item!=key),key=lambda item:doc['requests'][item].get('sequence',0))
                doc['requests'].pop(oldest)
            write_notes(root,doc)
        else:
            ref=plan['ref'];base=c.voucher(root,ref['locator'], queries=queries);state=annotations.state(root,ref,plan['txn'],_override(root,ref, entry_files=queries.entry_files), document=annotations.load(root,queries=queries),mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads)
            op=dict(type='voucher_update',target=ref,edit_version=base['edit_form']['version'],
                    annotation_revision=state['revision'],changes=plan['changes'])
            if plan['draft']:
                d=plan['draft'];ops=[_clean(v) for v in d['operations'] if not (v['type']=='voucher_update' and v['target']['entry_id']==ref['entry_id'])]
                existing=next((v for v in d['operations'] if v['type']=='voucher_update' and v['target']['entry_id']==ref['entry_id']),None)
                if existing:op['operation_id']=existing['operation_id']
                if plan['changes']:ops.append(op)
                if ops==[_clean(v) for v in d['operations']]:updated=d
                else:updated=draft_actions.update(root,d['id'],dict(revision=d['revision'],reason=d['reason'],operations=ops),
                                     request_receipt=dict(key=key,request=digest), queries=queries)['correction']
            else:
                updated=draft_actions.create(root,dict(idempotency_key='voucher-adjust:'+key+':'+digest,
                    operations=[op]), queries=queries)[0]['correction']
            response,status=dict(outcome='draft',correction_id=updated['id'],revision=updated['revision'],next_action='preview' if updated['operations'] else 'none'),201
        record = dict(request=digest,response=response,status=status)
        if receipt is not None:
            record['receipt'] = receipt
        try:_record(root,receipts,key,record,persist=requests.save)
        except OSError:
            # The durable pending intent and authoritative annotation/draft
            # allow an exact retry to recover this acknowledgement.
            pass
        return _response(response,status,named,receipt)
