"""Audited effective-source overlay; raw extraction bytes remain authoritative proof."""
from core.domain import review_decisions
from core.contracts.legacy_hash import correction_digest
from core.contracts.errors import CorrectionError
from core.contracts import queue_identity
from core.contracts.identity import LEGACY_RESERVED_FIELDS, reject_reserved
from copy import deepcopy
from datetime import datetime, timezone

from core.application.saved_review import revision_for, saved_queue
from core.source_effective import PATH, active, effective, error, fingerprint, load, owner_month, replace, revision, verify_posted
from core.source_proposals import descriptor, projection_records, raw_index, validate, values
RESERVED=LEGACY_RESERVED_FIELDS


def refresh_item_facts(document,txns):
    """Keep independent human decisions; refresh only the source-fact snapshot."""
    from core import decision_model
    mapping=dict(zip(queue_identity.txn_ids(txns),txns))
    for item in document.get('items',[]):
        txn=mapping.get(item.get('id'))
        if txn is None:continue
        item.update(decision_model.item_of(txn),date=str(txn.date),payee=txn.payee or '',narration=txn.narration or '')
    return document


def refresh_business_facts(root, month, *, candidate, mode_of, source_files):
    candidate.require_source_root(root)
    doc = candidate.read_source_review(month)
    if doc is None:
        return
    original = deepcopy(doc)
    raw = raw_index(root,month,mode_of=mode_of, source_reads=source_files.source_reads)
    refresh_item_facts(doc, effective(root, month, list(raw.values()),source_files=source_files))
    if doc != original:
        candidate.save_source_review(month, doc)


def require_compatible_business(root,operations,*,queries):
    from core import decision_model
    from core.queue_projection import project
    from core.review_catalog import decision_catalog
    for op in operations:
        if op['type']!='source_correct':continue
        month=op['_source_month'];tid=op['target']['entry_id']
        doc=saved_queue(root,month);projection=project(root,month,doc,policy_files=queries.report_files.policy_files,source_files=queries.correction_facts)
        txn=dict(zip(queue_identity.txn_ids(projection['txns']),projection['txns'])).get(tid)
        if txn is None:continue  # A missing real source is never recreated.
        item=next((i for i in projection['doc'].get('items',[]) if i['id']==tid),None)
        facts={**decision_model.item_of(txn),'id':tid,'date':str(txn.date),'reason':'confirm',
               'decision':deepcopy((item or {}).get('decision') or review_decisions.blank_decision())}
        override=review_decisions.overrides(doc).get(tid) or {}
        if override.get('account'):facts['decision']={'account':override['account']}
        elif override.get('transfer_account'):facts['decision']={'transfer_account':override['transfer_account']}
        elif not review_decisions.has_decision(facts['decision']) and facts['counter_account'] not in ('Expenses:Uncategorized','Income:Uncategorized'):
            facts['decision']={'account':facts['counter_account']}
        try:
            decision_model.validate(facts,decision_catalog(root,month=month,doc=doc, refund_files=queries.refund_files),txn=txn)
            if not review_decisions.has_decision(facts['decision']):raise decision_model.DecisionError('请重新确认业务','decision')
        except decision_model.DecisionError as exc:
            raise CorrectionError('恢复后的来源事实与当前业务确认不相容，请在本批重新确认原业务。','decisions',
                'source_correction_business_review_required',409,confirmation_target=dict(month=month,group_id=tid),current_ref=op['target']) from exc


def apply(root, op, correction_id, *, queries, candidate, review_files, defer_business=False):
    """Prepare the source overlay inside the verified correction candidate."""
    candidate.require_source_root(root)
    checked=validate(root,op, queries=queries);document=candidate.read_source_overlay();previous=checked.get('previous')
    if previous is not None:
        previous=next(r for r in document['records'] if r['revision']==previous['revision'])
    if op.get('reset'):
        previous.update(withdrawn=True,withdrawn_by=correction_id,withdrawn_at=datetime.now(timezone.utc).isoformat(timespec="microseconds"))
    else:
        record={k:deepcopy(checked[k]) for k in ('source_month','entry_id','source','original_values','effective_values')}
        from core import correction_vouchers
        owner=correction_digest([correction_id,op['operation_id'],'source_original'])
        record['source']=correction_vouchers.save_proof(root,checked['source'],owner, queries=queries, remember_voucher=candidate.remember_voucher)
        record.update(source_revision=revision(checked['raw']),correction_id=correction_id,recorded_at=datetime.now(timezone.utc).isoformat(timespec="microseconds"))
        record['revision']=correction_digest(record)
        if previous:previous['superseded_by']=record['revision']
        document['records'].append(record)
    candidate.save_source_overlay(document)
    if not defer_business:
        month = checked['source_month']
        refresh_business_facts(root,month,candidate=candidate,mode_of=queries.report_files.policy_files.matching_mode, source_files=queries.correction_facts)
        if op.get('decision') is not None:
            from core.application.review_commands import patch_decisions

            patch_decisions(root, month, revision_for(root, month), {checked['entry_id']: op['decision']},
                            files=review_files, queries=queries)
    return checked




def projected(root, month, txns, operations, *, queries):
    return effective(root, month, txns, records=projection_records(root, month, operations, queries=queries))

