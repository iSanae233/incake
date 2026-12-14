""
from pathlib import Path

from core.application.saved_review import saved_queue
from core.contracts import archive_paths
from core.domain.source_transaction import txn_basis as _txn_basis
from core.application.refund_queries import (
    RefundLinkError, STALE, _Context, _FIELD, _plain, _proof_key, _retention_sources,
)
from core.refund_scope import read_scope


def materialize_retention_proofs(root,reclaimed,*,queries,extend_proofs):
    """Keep only referenced voucher facts, not full old archive dependency trees."""
    files=queries.refund_files
    root=Path(root).resolve();targets={(r['month'],r['archive']) for r in reclaimed}
    original_months={m for m,_a in targets}
    for parent in queries.report_files.archives(root):
        if (parent['month'],parent['archive']) in targets:continue
        frozen=archive_paths.inputs_root(root,parent['month'],parent['archive'])
        doc = saved_queue(frozen, parent["month"])
        consumers=[]
        for item in doc.get("items") or ():
            decision=item.get('decision') or {}
            original=(decision.get('refund') or {}).get('original')
            if original and original.get('month') in original_months:
                consumers.append((item['id'],original))
        if not consumers:continue
        with extend_proofs(root, parent['month'], parent['archive']) as proofs:
            for identity,original in consumers:
                key=_proof_key(parent['month'],identity,original)
                if key in proofs:continue
                refund=files.posted(frozen,parent['month']).get(identity)
                if refund is None:raise RefundLinkError('保留版本缺少已确认退款的现金记录',_FIELD,STALE)
                found=None
                for source in reversed(queries.report_files.archives(root,original['month'])):
                    if original['month']==parent['month'] and source['archive']!=parent['archive']:continue
                    overrides={(str(root),parent['month']):parent['archive'],
                               (str(root),original['month']):source['archive']}
                    token=_retention_sources.set(overrides)
                    try:
                        with read_scope():
                            context=_Context(root,parent['month'],identity,refund,doc,files=files)
                            base=context.originals.get((original['month'],original['entry_id']))
                            if base and (base['original']==original or context.issued_same_month_ref(
                                    (original['month'],original['entry_id']),original)):
                                posted=files.posted(frozen,original['month']).get(original['entry_id'])
                                if posted is None:raise RefundLinkError('保留版本缺少原支出记录',_FIELD,STALE)
                                found=dict(summary=_plain(base),refund_basis=_plain(_txn_basis(refund)),
                                           posted_original_basis=_plain(_txn_basis(posted)),
                                           source_month=original['month'],source_archive=source['archive'],
                                           source_watermark=source['watermark'])
                                break
                    finally:_retention_sources.reset(token)
                if found is None:raise RefundLinkError('无法证明历史退款引用的原支出版本，未回收旧版本',_FIELD,STALE)
                proofs[key]=found
