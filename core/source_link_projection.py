"""Apply persisted source links to current month transactions after exact proof."""
from core.application.saved_review import saved_business_edit_ids
from core.application.extracted_transactions import extracted_txns
from core.contracts import queue_identity
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import correction_digest, transaction_content
from core.domain.manual_entries import decompose
from core.domain import manual_double
from core.domain.manual_source_facts import _facts, _find_source, _source_key, active_links as active_rows
from core.domain.voucher_transaction import deserialize
from core.matching_facts import cash_leg
from core.source_effective import effective


def active_links(root, *, read_links):
    """Observe the saved associations still effective for this ledger."""
    return active_rows(read_links(root))


def mark_imported(root,month,transactions,*,mode_of,source_files):
    # Only a saved explicit source decision may retire the manual posting.
    links=[v for v in active_links(root, read_links=source_files.manual_links) if v.get('imported') and v['imported']['month']==month]
    if not links:return transactions
    raw = extracted_txns(root,month,mode_of=mode_of, source_reads=source_files.source_reads)
    ids = queue_identity.txn_ids(raw)
    resolved = effective(root, month, raw, source_files=source_files)
    refs = [
        (dict(month=month, entry_id=(original.meta or {}).get("adjustment_id") or entry_id,
              stage="extracted", content_revision=correction_digest(transaction_content(original))), txn)
        for original, entry_id, txn in zip(raw, ids, resolved)
    ]
    annotations={}
    for link in links:
        imported=link['imported'];found=_find_source(link,refs)
        if found is None or (link.get('source_facts')!=_facts(found[1]) if link.get('source_facts') is not None
                             else _source_key(found[0])!=_source_key(imported)):
            raise CorrectionError('已关联的原始账单发生变化，请先重新核对手工记录关联。',
                                  code='source_link_stale',status=409)
        if link['decision']=='same_transaction':
            annotations[correction_digest(transaction_content(found[1]))]=link
    business_ids = saved_business_edit_ids(root, month)
    result=[]
    for txn in transactions:
        linked=annotations.get(correction_digest(transaction_content(txn)))
        if linked:
            if linked.get('manual_transaction') and not linked.get('use_source_decision') and (txn.meta or {}).get('source_entry_id',queue_identity.txn_id(txn)) not in business_ids:
                original=deserialize(linked['manual_transaction'])
                double = manual_double.record_of(original)
                if linked['manual']['source']=='adjustment' or double:
                    # An explicit association preserves the approved balanced
                    # multi-leg allocation, while native bank date/text remain.
                    funding=cash_leg(txn)
                    chosen=next((p for p in original.postings if p.account==funding.account and p.units==funding.units),None) if funding else None
                    if chosen is None:raise CorrectionError('专业分录的原资金腿不一致，请单独核对。',code='source_link_stale',status=409)
                    txn=txn._replace(postings=[chosen,*[p for p in original.postings if p is not chosen]])
                    if double and double.get("settlement_account"):
                        txn = txn._replace(meta={**txn.meta, "user_counter_account": double["settlement_account"]})
                else:
                    parts=decompose(original)
                    cash=cash_leg(txn)
                    counter=parts['to_account'] if parts['kind']=='transfer' else parts['category']
                    if cash is None or not counter:
                        raise CorrectionError('原手工分录的资金去向不完整，请重新核对关联。',code='source_link_unsupported',status=409)
                    others=[p for p in txn.postings if p is not cash]
                    if len(others)!=1:
                        raise CorrectionError('原账单不是单一资金对手，不能自动替换分录。',code='source_link_unsupported',status=409)
                    txn=txn._replace(postings=[p if p is cash else p._replace(account=counter) for p in txn.postings])
            txn=txn._replace(meta={**(txn.meta or {}),'supersedes_manual':linked['manual']['entry_id'],
                                  'manual_source_link':linked['revision'],
                                  **({'manual_source_use_decision':True} if linked.get('use_source_decision') else {})},
                             tags=frozenset(set(txn.tags or ())-{'confirmation-needed','durable'}))
        result.append(txn)
    return result
