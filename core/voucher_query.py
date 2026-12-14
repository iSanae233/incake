"""Voucher detail, capabilities and annotation acknowledgement."""
from base64 import urlsafe_b64decode
from copy import deepcopy
import json
from pathlib import Path

from core import entry_records as entries, review_query, voucher_annotations as annotations
from core.domain.correction_status import summary
from core.contracts import queue_identity, write_receipt as wire
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import correction_digest
from core.ledger_months import impacted_closed
from core.voucher_proofs import resolve as resolve_retained, resolve_saved
from core.voucher_resolution import refs_for_month, resolve_ref
from core.voucher_snapshot import snapshot, snapshot_changes

COMMAND = 'voucher.annotation.save'
TARGET_KIND = 'voucher_annotation'


def business_editor(root,ref,txn,*,source_operations=(),decision_overrides=None, queries):
    if ref['source']!='bill' or ref['stage']!='posted':return None
    source_month=ref.get('source_month') or ref['month']
    try:document=review_query.read_queue(root,source_month,business_ids=(ref['entry_id'],),source_operations=source_operations,decision_overrides=decision_overrides, queries=queries)
    except CorrectionError as exc:
        if exc.code!='source_correction_stale':raise
        revision=queries.correction_facts.review_revision(root,source_month)
        return dict(month=source_month,entry_id=ref['entry_id'],queue_revision=revision or None,
                    decision=None,group=None,operation_type='queue_decisions',available=False,reason=exc.detail)
    group=next((g for g in document['groups'] if g['id']==ref['entry_id']),None)
    if group is None:
        group=next((g for g in document['groups'] if g['id']==queue_identity.base_id(ref['entry_id'])),None)
    reason=None
    source_issue=next((n for n in document.get('correction_notices',[]) if n.get('code') in ('source_correction_stale','source_link_stale')),None)
    if source_issue:reason=source_issue['detail']
    elif group is None:reason='原确认记录已失效或缺失，请先核对来源并重新识别。'
    elif group.get('covered_by'):reason='这笔已与主笔关联，请从主笔打开原业务更正。'
    elif group.get('approved_purpose'):reason='这笔已有单独确认的用途依据，请先核对该次来源更正。'
    elif not group.get('actions',{}).get('allowed'):reason='当前来源不支持可执行的原业务更正，请先核对来源。'
    return dict(month=source_month,entry_id=group['id'] if group else ref['entry_id'],
        queue_revision=document['rev'] if document['exists'] else None,decision=group.get('decision') if group else None,
        group=group,operation_type='queue_decisions',available=reason is None,reason=reason)


def _locator_payload(locator):
    try:
        return json.loads(urlsafe_b64decode(locator + "=" * (-len(locator) % 4))) if isinstance(locator, str) else {}
    except (ValueError, TypeError, UnicodeDecodeError):
        return {}


def _draft_business_inputs(root, ref, correction_id, revision, queries, *, current=None):
    if not correction_id or not revision:
        raise CorrectionError("更正批次和有效版本须同时提供。", "draft_revision")
    if ref.get("archive") or ref["stage"] != "posted":
        raise CorrectionError("请先转到真实当前凭证，再查看本批业务。", "locator", "voucher_stale", 409, current_ref=current)
    draft = queries.correction_facts.correction_draft(root, correction_id)
    if draft["revision"] != revision:
        raise CorrectionError("更正草稿已变化，请重新打开。", "draft_revision", "conflict", 409)
    sources = [op for op in draft["operations"] if op["type"] == "source_correct"]
    entry_id = ref["entry_id"]
    update = next((op for op in draft["operations"]
                   if op["type"] == "voucher_update" and op["target"]["entry_id"] == entry_id), None)
    if update is None and not any(op["target"]["entry_id"] == entry_id for op in sources):
        raise CorrectionError("该凭证不是本批来源更正目标。", "correction_id", "voucher_stale", 409)
    decisions = {entry_id: update["changes"]["decision"]} if update and "decision" in update["changes"] else {}
    return sources, decisions


def preview_voucher_purchase(root, month, entry_id, terms, *, locator, correction_id, draft_revision, queries, prepaid=False):
    payload = _locator_payload(locator)
    if not isinstance(payload, dict) or payload.get("context_owner") or payload.get("voucher_proof_owner"):
        raise CorrectionError("请从当前凭证打开本批试算。", "locator", "voucher_stale", 409)
    ref, _ = resolve_ref(root, locator, queries=queries)
    source_month = ref.get("source_month") or ref["month"]
    if (ref["source"] != "bill" or source_month != month or not ref.get("entry_id")
            or entry_id not in (ref["entry_id"], queue_identity.base_id(ref["entry_id"]))):
        raise CorrectionError("凭证和试算记录不匹配，请重新打开。", "locator", "voucher_stale", 409)
    sources, decisions = _draft_business_inputs(root, ref, correction_id, draft_revision, queries)
    overrides = {entry_id: decisions[ref["entry_id"]]} if decisions else {}
    return review_query.preview_purchase(root, month, entry_id, terms, queries=queries, prepaid=prepaid,
                                        source_operations=sources, decision_overrides=overrides)


def voucher(root, locator, *,correction_id=None,draft_revision=None, queries):
    context_requested=correction_id is not None or draft_revision is not None
    if context_requested and (not isinstance(correction_id,str) or not correction_id or not isinstance(draft_revision,str) or not draft_revision):
        raise CorrectionError('更正批次和有效版本须同时提供。','draft_revision')
    payload = _locator_payload(locator)
    if payload.get('context_owner') or payload.get('voucher_proof_owner'):
        if context_requested:raise CorrectionError('本批业务投影只接受真实当前凭证，请先转到当前记录。','locator','voucher_stale',409)
        if payload.get('root')!=queries.scopes.root_key(root):raise CorrectionError('这份凭证不属于当前账本','locator','voucher_stale',409)
        return readonly(_retained_view(root,payload, queries=queries))
    ref,txn=resolve_ref(root,locator, queries=queries)
    from core import voucher_identity
    identity = voucher_identity.for_reference(root, ref, txn, queries=queries)
    current = ref if not ref['archive'] else None
    if ref['archive'] and identity is not None:
        posting = voucher_identity.current_posting(root, identity, queries=queries)
        if posting is not None:
            month, path, line = posting
            current = next((candidate for candidate, entry in refs_for_month(root, month, queries=queries)
                            if (entry.meta or {}).get('lineno') == line
                            and Path((entry.meta or {}).get('filename') or '.').resolve() == path), None)
    elif ref['archive'] and ref['entry_id']:
        current=next((r for r,t in refs_for_month(root,ref['month'], queries=queries) if r['entry_id']==ref['entry_id']),None)
        if current is None and ref['source'] in ('manual','bill'):
            hit=(queries.entry_files.manual_index(root) if ref['source']=='manual' else entries.bill_index(root, queries=queries)).get(ref['entry_id'])
            if hit:current=next((r for r,t in refs_for_month(root,hit['month'], queries=queries) if r['entry_id']==ref['entry_id'] and r['source']==ref['source']),None)
    actions=[];fields=[];blockers=[]
    selected=ref
    if current:
        selected,live=resolve_ref(root,current, queries=queries)
        if selected['stage']=='posted' and selected['source']=='manual':
            actions=['manual_update','manual_void'];fields=list(entries.manual_fields_for(live))
        elif selected['stage']=='posted' and selected['source']=='bill':
            fields=list(entries.bill_fields_for(live));actions=['bill_override','bill_undo']
        elif selected['source']=='adjustment':
            actions=['adjustment_update','adjustment_void']
    if not actions:
        blockers=[dict(code='source_readonly',detail='这张凭证只能查看和关联，更正应通过它的原始来源或台账。')]
    mode='correction' if impacted_closed(root, [selected['month'], selected.get('source_month') or selected['month']],
                                         has_issued=queries.month_reads.has_issued, list_months=queries.month_reads.known_months) else 'direct'
    if selected['source']=='adjustment':mode='correction'
    if not actions:mode='readonly'
    snap=snapshot(root,ref,txn, queries=queries)
    changes=[]
    if current and current!=ref:
        _,ct=resolve_ref(root,current, queries=queries);cs=snapshot(root,current,ct, queries=queries)
        changes=snapshot_changes(snap,cs)
    issued=None
    if ref['archive']:
        manifest=queries.report_files.manifest(root,ref['month'],ref['archive'])
        issued=dict(month=ref['month'],archive=ref['archive'],created_at=manifest['created_at'])
    histories=linked_history(root,ref,queries=queries)
    business=business_editor(root,selected,live, queries=queries) if current else None
    if bool(correction_id)!=bool(draft_revision):raise CorrectionError('更正批次和版本须同时提供。','draft_revision')
    if correction_id:
        sources, decisions = _draft_business_inputs(root, ref, correction_id, draft_revision, queries, current=current)
        business=business_editor(root,selected,live,source_operations=sources,decision_overrides=decisions, queries=queries)
    if business and business['available'] and snap.get('entry_view') is not None:
        from core.transaction_view import SPECIAL_KINDS,transaction_kind
        if transaction_kind(live) in SPECIAL_KINDS:
            ev=snap['entry_view'];ev['confirmation_target']=dict(month=business['month'],group_id=business['entry_id'])
            if 'return_to_confirmation' not in ev['allowed_actions']:ev['allowed_actions'].append('return_to_confirmation')
    from core.source_proposals import descriptor
    result=dict(voucher_ref=ref,current_ref=current,as_issued=issued,**snap,current_changes=changes,
                capabilities=dict(actions=actions,editable_fields=fields,save_mode=mode,blockers=blockers),
                correction_history=histories,business_edit=business,
                source_edit=descriptor(root,selected,live, queries=queries) if current else None)
    if identity is not None:
        result["identity"] = identity
    return enrich(root,ref,live if current else txn,result,
        context=dict(correction_id=correction_id,draft_revision=draft_revision) if correction_id else None,queries=queries)


def linked_history(root,ref,*,queries):
    def matches(other):
        return (isinstance(other,dict) and (bool(ref['entry_id']) or other.get('month')==ref['month']) and
                (other.get('entry_id')==ref['entry_id'] if ref['entry_id'] else other.get('content_revision')==ref['content_revision']))
    return [summary(d) for d in queries.correction_facts.completed_corrections(root) if any(
        any(matches(other) for other in (op.get('target'),op.get('manual'),op.get('imported'),op.get('related_original'),
                                        (op.get('voucher') or {}).get('related_original'))) for op in d['operations'])]


def _retained_view(root,payload, *, queries):
    if payload.get('voucher_proof_owner'):
        ref,txn,proof=resolve_saved(root,payload,queries=queries)
    else:
        ref,txn,proof=resolve_retained(root,payload,queries=queries)
    frozen=deepcopy(proof['snapshot'])
    if frozen.get('entry_view') is not None:frozen['entry_view']['voucher_ref']=ref
    current=None
    if ref['entry_id']:
        months=[ref['month']]
        if ref['source'] in ('manual','adjustment'):
            months=queries.month_reads.known_months(root)
        for month in months:
            current=next((r for r,t in refs_for_month(root,month, queries=queries) if r['entry_id']==ref['entry_id'] and r['source']==ref['source']),None)
            if current:break
    caps=dict(actions=[],editable_fields=[],save_mode='readonly',blockers=[
        dict(code='historical_voucher',detail='这份冻结凭证只供查看和关联，不能直接改写。')])
    changes=[]
    if current:
        now=voucher(root,current['locator'], queries=queries);caps=now['capabilities']
        changes=snapshot_changes(frozen,now)
    return dict(voucher_ref=ref,current_ref=current,as_issued=proof['as_issued'],**frozen,
                current_changes=changes,capabilities=caps,correction_history=linked_history(root,ref,queries=queries),
                business_edit=now.get('business_edit') if current else None,source_edit=now.get('source_edit') if current else None)


def _annotation_scope(root, ref, txn, *, queries):
    identity, _ = annotations.identity(root, ref, txn,mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads)
    return wire.scope(queries.scopes.root_key(root), TARGET_KIND, identity)


def observe(root, view, intent, *, queries):
    """Bind the read to the same atomic annotation document as its revision."""
    ref = view['voucher_ref']
    if ref.get('archive') or ref.get('stage') != 'posted' or not ref.get('entry_id'):
        raise CorrectionError('请读取当前可编辑凭证核实备注。','target','receipt_context',409)
    ref, txn = resolve_ref(root, ref, queries=queries)
    binding = _annotation_scope(root, ref, txn, queries=queries)
    document = annotations.load(root, queries=queries)
    state = annotations.state(root, ref, txn, _override(root, ref, entry_files=queries.entry_files), document=document,mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads)
    key = correction_digest(intent) if intent else None
    saved = document['requests'].get(key, {}) if key else {}
    result = saved.get('receipt')
    if (not result or result.get('ledger') != binding['ledger'] or result.get('target') != binding['target']
            or result.get('intent_id') != intent or result.get('command') != COMMAND
            or not any(item['id'] == 'an-' + key for item in state['history'])):
        result = None
    covers = [wire.coverage(result)] if result and state['revision'] != result['revision'] else []
    return dict(receipt_scope=binding, receipt=result, observation=wire.observation(binding, state['revision'], covers))


def readonly(view):
    out=dict(view)
    out['edit_form']=dict(available=False,reason='请打开当前记录后调整。',version=correction_digest(view['voucher_ref']),
        business_mode='none',business_fields=[],note=dict(editable=False,value=view['transaction']['note']))
    out['annotation_history']=[]
    return out


def _override(root,ref,*,entry_files):
    return entries.read_override(root,ref.get('source_month') or ref['month'],ref['entry_id'],entry_files=entry_files) if ref['source']=='bill' else {}


def enrich(root,ref,txn,view,*,context=None,document=None,queries):
    current=not ref.get('archive') and ref.get('stage')=='posted' and bool(ref.get('entry_id'))
    caps=view.get('capabilities') or {};actions=caps.get('actions') or []
    business=view.get('business_edit') or {}
    mode=('manual' if 'manual_update' in actions else 'decision' if business.get('available') else
          'adjustment' if 'adjustment_update' in actions else 'none') if current else 'none'
    editable=current and ('note' in caps.get('editable_fields',[]) or mode!='none')
    row=annotations.current(root,ref,txn,_override(root,ref,entry_files=queries.entry_files) if current else {},document=document, queries=queries)
    fields=(list(caps.get('editable_fields') or []) if mode!='decision' else list((business.get('group') or {}).get('actions',{}).get('allowed') or []))
    fields=[v for v in fields if v!='note']
    version=correction_digest(dict(root=queries.scopes.root_key(root),ref=ref,financial=(view.get('transaction') or {}).get('version'),
        business=business,annotation=row['revision'],note=row['value'],mode=mode,fields=fields,context=context))
    out=dict(view)
    if current and row['revision']!='0':
        out['transaction']={**out['transaction'],'note':row['value']}
        if out.get('entry_view') is not None:out['entry_view']={**out['entry_view'],'note':row['value']}
        if out.get('edit_values') is not None:out['edit_values']={**out['edit_values'],'note':row['value']}
    note=row['value']
    if context:
        draft=queries.correction_facts.correction_draft(root,context['correction_id'])
        pending=next((op for op in draft['operations'] if op['type']=='voucher_update' and op['target']['entry_id']==ref['entry_id']),None)
        if pending and 'note' in pending['changes']:note=pending['changes']['note']
        if pending and 'manual' in pending['changes'] and out.get('edit_values') is not None:
            out['edit_values']={**out['edit_values'],**pending['changes']['manual']}
        if pending and 'adjustment' in pending['changes']:
            out['adjustment_value']=deepcopy(pending['changes']['adjustment'])
    out['edit_form']=dict(available=bool(editable or mode!='none'),reason=None if editable or mode!='none' else '这份记录只供查看，请打开当前可编辑记录。',
        version=version,business_mode=mode,business_fields=fields,note=dict(editable=bool(editable),value=note))
    out['annotation_history']=row['history'] if current else []
    return out
