"""Current voucher annotations, separate from financial inputs and archives.

Current value, audit and request receipts share one atomic document. Readers do
not mutate transactions or the financial cache. A bill annotation binds its
trusted source identity, never a similar merchant or amount.
"""
from datetime import datetime, timezone
from core.contracts import request_memo
from core.contracts import queue_identity
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import correction_digest
from copy import deepcopy
from pathlib import Path
import uuid

from core.contracts.operation_paths import VOUCHER_ANNOTATIONS as PATH


def load(root,*,queries):
    return request_memo.memo('voucher-annotations', str(root), lambda: queries.correction_facts.annotation_document(root), copy=True)


def legacy_note(txn,source,override=None):
    if override is not None and 'note' in override:return str(override['note'] or '')
    if 'note' in (txn.meta or {}):return str(txn.meta['note'] or '')
    return txn.narration or '' if source in ('manual','adjustment') else ''


def identity(root,ref,txn,*,mode_of,source_reads):
    source=ref['source'];eid=ref['entry_id']
    origin=dict(source=source,entry_id=eid)
    if source=='bill':
        from core import matching_rules as matching
        from core.application.extracted_transactions import source_index
        from core.source_effective import revision
        month=ref.get('source_month') or (txn.meta or {}).get('source_month') or ref['month']
        posted=txn.meta or {};native=('native_provider','native_instance','native_event_kind','native_event_id')
        if all(posted.get(k) for k in native):


            origin.update(source_month=month,proof={k:str(posted[k]) for k in (*native,'source_account_id') if posted.get(k)})
            return correction_digest(origin),origin
        raw=source_index(root,month,mode_of=mode_of,source_reads=source_reads).get(eid)
        if raw is None:
            raise CorrectionError('原始来源已变化，请先重新核对这笔记录。',code='annotation_source_stale',status=409)
        meta=raw.meta or {};native=('native_provider','native_instance','native_event_kind','native_event_id')
        original=posted.get('source_original_revision')
        cash=matching.cash_leg(raw)
        if original:
            consistent=str(original)==revision(raw)
        else:
            from decimal import Decimal
            amount=sum((p.units.number for p in txn.postings if cash is not None and p.account==cash.account
                and getattr(p.units,'currency',None)==cash.units.currency and isinstance(getattr(p.units,'number',None),Decimal)),Decimal(0))
            consistent=(cash is None or amount==cash.units.number) and str(txn.date)==str(raw.date)
            consistent=consistent and posted.get(queue_identity.PAYEE_RAW_META,txn.payee)==meta.get(queue_identity.PAYEE_RAW_META,raw.payee) and txn.narration==raw.narration
        if not consistent:
            raise CorrectionError('当前记账与重新识别的来源不一致，请先核对来源。',code='annotation_source_stale',status=409)
        if all(meta.get(k) for k in native):
            proof={k:str(meta[k]) for k in (*native,'source_account_id') if meta.get(k)}
        else:
            proof=dict(date=str(raw.date),payee=meta.get(queue_identity.PAYEE_RAW_META,raw.payee) or '',narration=raw.narration or '',
                       cash=[cash.account,format(cash.units.number.normalize(),'f'),cash.units.currency] if cash else None)
            if cash is None:
                from decimal import Decimal
                proof['cash_legs']=sorted((p.account,format(p.units.number.normalize(),'f'),p.units.currency,str(p.cost),str(p.price))
                    for p in raw.postings if p.account.startswith(('Assets:','Liabilities:'))
                    and isinstance(getattr(p.units,'number',None),Decimal))
            path=Path(root)/'ledger'/f'extracted-{month}.bean'
            sections=matching.extracted_sources(path)
            proof['sources']=sorted({name for name,t in matching.with_sources([raw],sections) if name})
        origin.update(source_month=month,proof=proof)
    return correction_digest(origin),origin


def state(root,ref,txn,override=None,*,document,mode_of,source_reads):
    doc=document
    base=legacy_note(txn,ref['source'],override)
    # Empty stores need no source lookup on ordinary read paths.
    if not any(row['origin']['source']==ref['source'] and row['origin']['entry_id']==ref['entry_id']
               for row in doc['records'].values()):
        return dict(value=base,revision='0',history=[],key=None,origin=None)
    try:key,origin=identity(root,ref,txn,mode_of=mode_of,source_reads=source_reads)
    except CorrectionError as exc:
        if exc.code!='annotation_source_stale':raise
        return dict(value=base,revision='0',history=[],key=None,origin=None,source_stale=True)
    row=doc['records'].get(key)
    return dict(value=row['note'] if row else base,revision=row['revision'] if row else '0',
                history=deepcopy(row['history']) if row else [],key=key,origin=origin)


def current(root,ref,txn,override=None,*,document=None,queries):
    if ref.get('archive') or ref.get('stage')!='posted':
        return dict(value=legacy_note(txn,ref['source'],override),revision='0',history=[],key=None,origin=None)
    return state(root,ref,txn,override,document=load(root,queries=queries) if document is None else document,mode_of=queries.report_files.policy_files.matching_mode,source_reads=queries.source_reads)


def change(document,root,ref,txn,note,expected,*,override=None,event_id=None,recorded_at=None,mode_of,source_reads):
    """Apply to an owned document; caller publishes it within the correct lock/WAL."""
    if not isinstance(note,str):raise CorrectionError('请填写文字备注。','changes.note',status=400)
    before=state(root,ref,txn,override,document=document,mode_of=mode_of,source_reads=source_reads)
    if before['revision']!=expected:
        raise CorrectionError('这笔备注已变化，请重新打开后保存。','version','annotation_conflict',409)
    if before['value']==note:return False
    key,origin=(before['key'],before['origin']) if before['key'] else identity(root,ref,txn,mode_of=mode_of,source_reads=source_reads)
    event=dict(id=event_id or 'an-'+uuid.uuid4().hex,recorded_at=recorded_at or datetime.now(timezone.utc).isoformat(timespec='microseconds'),before=before['value'],after=note)
    history=[*before['history'],event]
    document['records'][key]=dict(origin=origin,note=note,history=history,
                                  revision=correction_digest(dict(previous=expected,event=event)))
    return True


def apply_to_view(root,view,txn,override=None,*,document=None,queries):
    """Current presentation only; raw fields and financial versions stay intact."""
    ref=view.get('voucher_ref')
    if ref is None or ref.get('archive') or ref.get('stage')!='posted':return view
    doc=load(root,queries=queries) if document is None else document
    if not doc['records']:return view
    row=state(root,ref,txn,override,document=doc,mode_of=queries.report_files.policy_files.matching_mode,source_reads=queries.source_reads)
    if row['revision']=='0':return view
    out=dict(view);out['note']=row['value']
    return out


def scoped(draft):
    for op in draft.get('_stored_operations',draft.get('operations',[])):
        if op['type']=='voucher_update' or 'note' in (op.get('patch') or {}):return True
        if op['type']=='queue_decisions' and any('note' in (d or {}) for d in op['decisions'].values()):return True
    return False


def only(draft):
    ops=draft.get('_stored_operations',draft.get('operations',[]))
    return bool(ops) and all(op['type']=='voucher_update' and set(op['changes'])=={'note'} for op in ops)



def guard_legacy_patch(root,ref,txn,patch,override=None,*,queries):
    if 'note' not in patch:return
    row=state(root,ref,txn,override,document=load(root,queries=queries),mode_of=queries.report_files.policy_files.matching_mode,source_reads=queries.source_reads)
    if row['revision']!='0' and row['value']!=str(patch['note'] or ''):
        raise CorrectionError('这笔已有独立保存的备注，请从调整凭证入口修改。','note','annotation_conflict',409,current_ref=ref)
