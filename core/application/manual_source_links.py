"""Explicit hand-entered/imported transaction links; hints never merge cash."""
from core.domain.manual_source_facts import _can_replace, _cash, _facts, _find_source, _source_key, _summary, active_links
from core.source_review import candidates, notices
from datetime import datetime, timezone

from core import entry_records as entries
from core.contracts.errors import CorrectionError
from core.contracts.period import MONTH
from core.contracts.legacy_hash import correction_digest
from core.voucher_resolution import refs_for_month, resolve_ref
from core.voucher_snapshot import snapshot

from core.contracts.operation_paths import MANUAL_SOURCE_LINKS as PATH, MANUAL_SOURCE_LINK_VERSION as VERSION


def validate(root, op, *, queries):
    from core import source_review
    return source_review.validate(root,op, queries=queries)


def apply(root,op,correction_id, *, queries, remember_voucher, save_manual_links, write_manual, adjustment_blocks=None):
    from core import source_review, source_corrections
    target=source_review.revalidate_for_apply(root,op, queries=queries)
    document=queries.correction_facts.manual_links(root)
    manual,txn=source_review.resolve_effective_manual(root,op, queries=queries)
    saved_snapshot=snapshot(root,manual,txn, queries=queries)
    from core import correction_vouchers as proofs
    owner=correction_digest([correction_id,op['operation_id'],'manual_source'])
    frozen=proofs.save_proof(root,manual,owner, queries=queries, remember_voucher=remember_voucher)
    previous=next((row for row in active_links(document) if row['manual']['entry_id']==manual['entry_id']),None)
    current=next(((r,t) for r,t in refs_for_month(root,manual['month'], queries=queries) if r['entry_id']==manual['entry_id']),None)
    if op['decision']=='same_transaction':
        hit=queries.entry_files.manual_index(root).get(manual['entry_id']) if manual['source']=='manual' else None
        if current is None and previous is None:
            raise CorrectionError('原手工记录已变化，未移除任何记录','manual','source_link_stale',409)
        if current:
            if manual['source']=='manual':
                chunks=queries.entry_files.read_chunks(root,manual['month']);del chunks[hit['idx']]
                write_manual(root,manual['month'],chunks)
            else:
                if adjustment_blocks is None:
                    raise CorrectionError('调整区缺少更正候选操作。',code='invalid_execution_ticket',status=409)
                adjustment_blocks.replace_adjustments(manual['month'],[
                    t for t in adjustment_blocks.read_adjustments(manual['month'])
                    if (t.meta or {}).get('adjustment_id')!=manual['entry_id']])
    elif current is None and previous:
        if manual['source']=='manual':
            write_manual(root,manual['month'],[*queries.entry_files.read_chunks(root,manual['month']),entries.render(txn)])
        else:
            if adjustment_blocks is None:
                raise CorrectionError('调整区缺少更正候选操作。',code='invalid_execution_ticket',status=409)
            adjustment_blocks.replace_adjustments(manual['month'],[*adjustment_blocks.read_adjustments(manual['month']),txn])
    raw=None
    if op.get('imported'):
        ref,_=resolve_ref(root,op['imported'], queries=queries);batch=source_corrections.raw_index(root,ref['month'],mode_of=queries.report_files.policy_files.matching_mode,source_reads=queries.source_reads)
        raw=dict(zip(batch,source_corrections.effective(root,ref['month'],list(batch.values()),source_files=queries.correction_facts)))[ref['entry_id']]
    record=dict(candidate_id=target.get('candidate_id'),revision=target['revision'],manual=manual,
                imported=op.get('imported'),decision=op['decision'],at=datetime.now(timezone.utc).isoformat(timespec='microseconds'),correction_id=correction_id,
                scope_revision=target.get('scope_revision'),manual_effective_facts=source_review.final_facts(txn),
                use_source_decision=op.get('use_source_decision') is True,
                manual_snapshot=saved_snapshot,manual_proof=frozen,source_facts=_facts(raw) if raw else None,manual_transaction=proofs.serialize(txn))
    record['source_months']=sorted(set(([op['imported']['month']] if op.get('imported') else
        source_review.decode(record['scope_revision'])['months'])+
        ([previous['imported']['month']] if previous and previous.get('imported') else [])))
    if previous:previous['replaced_by']=record['revision']
    document.setdefault('links',[]).append(record)
    save_manual_links(root,document)
    return record


def require_resolved(root,month, *, queries):
    from core import source_review
    source_review.require_resolved(root,month, queries=queries)
