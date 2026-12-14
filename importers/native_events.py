"""Explicit provider-native payment IDs, not generic serial-based fuzzy dedup.

The bundled Alipay mobile parser maps its 交易订单号 column to serial; the
bundled WeChat parser maps 交易单号 (not 商户单号). Refund rows are deliberately
not promoted: those exports do not prove a distinct unique refund-event ID.
"""
from core.domain import review_decisions
from core.adapters import review_queue_file
from core.contracts import queue_identity
from pathlib import Path
import json
from core.journal.core import data
from core import native_identity as native

from core.contracts.importer_versions import IMPORTER_VERSIONS

VERSION = IMPORTER_VERSIONS["native_events"]
REPORT_ENV='LEDGER_NATIVE_EVENT_REPORT'


def annotate(transactions,provider,instance):
    result=[]
    for txn in transactions:
        meta=getattr(txn,'meta',None) or {}
        serial=str(meta.get('serial') or '').strip()
        refund=('refund' in (getattr(txn,'tags',None) or ()) or '退款' in str(meta.get('status') or '')
                or '退款' in str(meta.get('imported_category') or ''))
        if isinstance(txn,data.Transaction) and serial and not refund:
            txn=txn._replace(meta={**meta,'native_event_id':serial,'native_event_kind':'payment',
                                  'native_provider':provider,'native_instance':str(instance)})
        result.append(txn)
    return result


def identity(txn):
    meta=txn.meta or {}
    if meta.get('native_provider') not in ('alipay_cn','wechat'):return None
    if not all(meta.get(k) for k in ('native_event_id','native_event_kind','native_instance')):return None
    funding=sorted({p.account for p in txn.postings if p.account.startswith(('Assets:','Liabilities:')) and p.units is not None})
    if not funding:return None
    instance=str(meta.get('source_account_id') or meta['native_instance'])+'|'+ '|'.join(funding)
    return native.NativeIdentity(meta['native_provider'],instance,meta['native_event_kind'],meta['native_event_id'])


def facts(txn):
    from core.journal.core.number import MISSING
    return dict(date=txn.date,payee=txn.payee,narration=txn.narration,
        postings=[dict(account=p.account,number=getattr(p.units,'number',None) if getattr(p.units,'number',None) is not MISSING else None,
                       currency=getattr(p.units,'currency',None),cost=str(p.cost) if p.cost else None,price=str(p.price) if p.price else None) for p in txn.postings],
        source={k:(txn.meta or {}).get(k) for k in ('time','status','imported_category','payment_method')})


def make_hook(registry, root, *, month=..., report_path=..., collect=None):
    """Validate whole batch before returning any replacement extraction output."""
    import os
    month = os.environ.get('LEDGER_MONTH') if month is ... else month
    report_path = os.environ.get(REPORT_ENV) if report_path is ... else report_path

    def hook(extracted,existing_entries):
        flattened=[];positions=[]
        for gi,(filename,values,account,importer) in enumerate(extracted):
            for ei,txn in enumerate(values):
                if isinstance(txn,data.Transaction):flattened.append(txn);positions.append((gi,ei,Path(filename).name))
        from core.contracts.identity import reject_reserved
        def report(groups,detail):
            if not report_path and collect is None:return
            conflicts=[]
            for indices in groups:
                conflicts.append(dict(code='source_identity_conflict',detail=detail,source_name=positions[indices[0]][2],blocking=True,
                    entries=[dict(id=(identity(flattened[i]).native_id if identity(flattened[i]) else None),
                        summary=' · '.join((str(flattened[i].date),flattened[i].payee or '',flattened[i].narration or '',
                            '；'.join(str(p.units) for p in flattened[i].postings if p.units)))) for i in indices],
                    action=dict(label='核对本期来源',href=f'/app/month/{month}') if month else None))
            payload = dict(version=1, identity_conflicts=conflicts)
            if collect is not None:
                collect(payload)
            if report_path:
                Path(report_path).write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        try:reject_reserved(flattened)
        except ValueError as exc:
            report([tuple(range(len(flattened)))],str(exc))
            raise
        planned=native.plan([native.Record(identity(t),facts(t)) for t in flattened])
        try:planned.safe_indices
        except native.NativeIdentityConflict as exc:
            from core.contracts.errors import CorrectionError
            report([v.indices for v in exc.conflicts],str(exc))
            raise CorrectionError(str(exc),code='source_identity_conflict',status=409) from exc
        removed=set();replacement={}
        # Existing collapsed occurrence IDs with independent human judgments
        # cannot be dropped just because a new importer proves the duplicate.
        previous=review_queue_file.load_queue(root,month) if month else {}
        decisions={it.get('id'):it.get('decision') for it in previous.get('items',[])}
        old_ids=queue_identity.txn_ids(flattened)
        for duplicate in planned.duplicates:
            authored=[]
            for index in duplicate.indices:
                decision=decisions.get(old_ids[index]);override=review_decisions.overrides(previous).get(old_ids[index])
                authored.append((decision if review_decisions.has_decision(decision) else None,
                                 override if review_decisions.has_decision(override) else None))
            if len({json.dumps(row,sort_keys=True,default=str) for row in authored})>1:
                from core.contracts.errors import CorrectionError
                report([duplicate.indices],'重复流水已有不同人工决定，请先核对，未替换原识别结果。')
                raise CorrectionError('重复流水已有不同人工决定，请先核对，未替换原识别结果。',code='source_identity_conflict',status=409)
            first=duplicate.indices[0];g,e,_=positions[first]
            proof=[dict(file=positions[i][2],line=(flattened[i].meta or {}).get('lineno')) for i in duplicate.indices]
            from core.source_membership import join
            merged = flattened[first]._replace(meta={**flattened[first].meta,
                'native_duplicate_sources': json.dumps(proof, ensure_ascii=False, sort_keys=True)})
            replacement[(g,e)] = join(merged, (flattened[index] for index in duplicate.indices))
            removed.update((positions[i][0],positions[i][1]) for i in duplicate.indices[1:])
        report([], '')
        return [(filename,[replacement.get((gi,ei),txn) for ei,txn in enumerate(values) if (gi,ei) not in removed],account,imp)
                for gi,(filename,values,account,imp) in enumerate(extracted)]
    return hook
