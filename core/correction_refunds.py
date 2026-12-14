"""Candidate-only, checked rebinding of previously selected original expenses.

New reference anchors remove archive-number/state churn from the basis of an
explicitly migrated original. Old issued inputs without anchors are unchanged.
All amount/currency/capacity checks still run through refund_links.
"""
from core.review_catalog import decision_catalog
from core.domain import review_decisions
from core.contracts import operation_paths
from core.application import review_commands
from core.application.saved_review import saved_queue
from core.contracts import queue_identity
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import correction_digest
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import uuid

from core import entry_records as entries, review_inputs
from core.application import refund_queries as refund_links

from core.domain.refund_reference import stable_facts
from core.refund_scope import document, live_source, scoped





def _cash(txn):
    return sorted((p.account,p.units.currency,p.units.number) for p in txn.postings
                  if isinstance(getattr(p.units,'number',None),Decimal) and p.account.startswith(('Assets:','Liabilities:')) and p.cost is None)




def _documents(root, queries):
    return {m:deepcopy(saved_queue(root,m)) for m in queries.month_reads.known_months(root)}


def capture(root,draft,*,queries):
    docs=_documents(root, queries)
    for op in draft['operations']:
        if op['type']!='queue_decisions':continue
        by={i['id']:i for i in docs[op['month']].get('items',[])}
        for identity,patch in op['decisions'].items():
            if identity not in by:continue
            if patch is None:by[identity]['decision']=review_decisions.blank_decision()
            else:by[identity]['decision']={**(by[identity].get('decision') or {}),**patch}
    proofs=[]
    first = min(draft.get('months') or docs, default=None)
    with scoped(root,[],docs):
        for month,doc in docs.items():
            if first is not None and month < first:
                continue
            raw=review_inputs.extracted_txns(root,month,mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads)
            txns=dict(zip(queue_identity.txn_ids(raw),raw))
            for item in doc.get('items',[]):
                reference=((item.get('decision') or {}).get('refund') or {}).get('original')
                if not reference:continue
                tid=item['id'];txn=txns.get(tid)
                if txn is None:raise CorrectionError('退款的原始来源不完整，请先核对本月来源',code='refund_source_stale',status=409)
                try:
                    refund_links.resolve_original(root,month,tid,reference,txn=txn,doc=doc, files=queries.refund_files)
                    context=refund_links._Context(root,month,tid,txn,doc, files=queries.refund_files)
                    original=context.original_txns[(reference['month'],reference['entry_id'])]
                    base=context.originals[(reference['month'],reference['entry_id'])]
                except refund_links.RefundLinkError as exc:
                    raise CorrectionError(str(exc),'refund.original',exc.code,409) from exc
                proofs.append(dict(month=month,entry_id=tid,original=reference,
                                   original_basis=stable_facts(original),original_cash=_cash(original),
                                   original_currency=base['original_currency'],original_amount=base['original_amount'],
                                   manual_id=(original.meta or {}).get('manual_id')))
    return proofs


def refresh(root,draft,proofs,live_months, *, queries, candidate_workspace, review_files):
    if not proofs:return [],set()
    docs=_documents(root, queries);root=Path(root)
    anchors=queries.correction_facts.refund_anchors(root)
    previous_anchors = dict(anchors)
    mappings={};manual_changes=set()
    for op in draft['operations']:
        if op['type']=='manual_update':
            ref=op['target'];key=(ref['month'],ref['entry_id'])
            mappings[key]=((op.get('patch') or {}).get('date',ref['month'])[:7],ref['entry_id'])
            manual_changes.add(key)
        elif op['type']=='source_link' and op['decision']=='same_transaction':
            mappings[(op['manual']['month'],op['manual']['entry_id'])]=(op['imported']['month'],op['imported']['entry_id'])
    for row in (draft.get('_legacy') or {}).get('changes',[]):
        manual_changes.update((row['month'],v['entry_id']) for v in row.get('changes',[]) if v['type']=='manual')
    changed=[];refreshed_months=set();write_months=set()
    with scoped(root,live_months,docs):
        for proof in proofs:
            month=proof['month'];tid=proof['entry_id']
            if month not in live_months:continue
            item=next((v for v in docs[month].get('items',[]) if v['id']==tid),None)
            if not item or not ((item.get('decision') or {}).get('refund') or {}).get('original'):continue
            old=proof['original'];oldkey=(old['month'],old['entry_id'])
            target=mappings.get(oldkey,oldkey)
            raw=review_inputs.extracted_txns(root,month,mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads);txns=dict(zip(queue_identity.txn_ids(raw),raw))
            txn=txns.get(tid)
            if txn is None:raise CorrectionError('退款原始来源已变化，请重新确认来源','refund','refund_source_stale',409)
            context=refund_links._Context(root,month,tid,txn,docs[month], files=queries.refund_files)
            base=context.originals.get(target);original=context.original_txns.get(target)
            if base is None or original is None:
                raise CorrectionError('所关联的原支出被移除或改变性质，请先在确认表单选择有效原单。',
                                        'refund.original','refund_source_stale',409)
            actual=stable_facts(original);expected=deepcopy(proof['original_basis'])
            if oldkey in mappings and not proof['manual_id']:
                raise CorrectionError('不能把未证明的来源替换当作原单不变','refund.original','refund_source_stale',409)
            if oldkey in manual_changes:
                if (original.meta or {}).get('manual_id')!=proof['manual_id']:
                    raise CorrectionError('原手工记录身份已变化','refund.original','refund_source_stale',409)
            elif oldkey in mappings:
                if _cash(original)!=proof['original_cash']:
                    raise CorrectionError('来源关联改变了原始资金事实，请核对原件','refund.original','refund_source_stale',409)
            else:
                # A category/note correction may change its matching refund,
                # but cash, native source identity and every numeric leg stay.
                for value in (actual,expected):
                    for p in value['postings']:
                        if p['account'].startswith('Expenses:'):p['account']='<expense>'
                if actual!=expected or base['original_currency']!=proof['original_currency'] or base['original_amount']!=proof['original_amount']:
                    raise CorrectionError('原支出的资金或原币事实已有变化，不能自动重新关联，请核对原始来源。',
                                            'refund.original','refund_source_stale',409)
            key=target[0]+'|'+target[1]
            # References into earlier issued periods retain the original edition's
            # proof. Only an original that will itself be rebuilt needs an anchor.
            if target[0] in live_months and key not in anchors:
                anchors[key] = 'ra-' + uuid.uuid4().hex
        if anchors != previous_anchors:
            candidate_workspace.save_refund_anchors(anchors)
    # Rebuild contexts after anchors exist, then update ALL references before
    # capacity validation, so a batch never validates half of its new links.
    with scoped(root,live_months,docs):
        for proof in proofs:
            month=proof['month'];tid=proof['entry_id']
            if month not in live_months:continue
            item=next((v for v in docs[month].get('items',[]) if v['id']==tid),None)
            if not item or not ((item.get('decision') or {}).get('refund') or {}).get('original'):continue
            raw=review_inputs.extracted_txns(root,month,mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads);txns=dict(zip(queue_identity.txn_ids(raw),raw))
            oldkey=(proof['original']['month'],proof['original']['entry_id']);target=mappings.get(oldkey,oldkey)
            context=refund_links._Context(root,month,tid,txns[tid],docs[month], files=queries.refund_files);base=context.originals[target]
            previous=item['decision']['refund']['original'];fresh=base['original']
            if previous!=fresh:
                item['decision']['refund']['original']=fresh
                changed.append(dict(month=month,entry_id=tid,before=previous,after=fresh))
                refreshed_months.add(month)
                write_months.add(month)
                refund_links.invalidate_read_scope()
    with scoped(root,live_months,docs):
        for proof in proofs:
            month=proof['month'];tid=proof['entry_id']
            if month not in live_months:continue
            item=next((v for v in docs[month].get('items',[]) if v['id']==tid),None)
            if not item or not ((item.get('decision') or {}).get('refund') or {}).get('original'):continue
            raw=review_inputs.extracted_txns(root,month,mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads);txns=dict(zip(queue_identity.txn_ids(raw),raw))
            try:
                result=refund_links.resolve_original(root,month,tid,item['decision']['refund']['original'],txn=txns[tid],doc=docs[month], files=queries.refund_files)
                snapshot=dict(original=result['original'],summary=result['summary'])
                if item.get('refund_original_snapshot')!=snapshot:
                    item['refund_original_snapshot']=snapshot;write_months.add(month)
            except refund_links.RefundLinkError as exc:raise CorrectionError(str(exc),'refund.original',exc.code,409) from exc
    for month in write_months:
        review_commands.write_document(operation_paths.queue_path(root,month),docs[month],files=review_files)
    # An open later month may already contain this refund, without being safe
    # to replay all its unrelated/unconfirmed imports. Rebuild only the exact
    # posted refund through the shared purpose builder; cash/date stay source.
    from core.domain import decision_rules as decision_model
    with scoped(root,live_months,docs):
        for month in refreshed_months:
            if queries.month_reads.is_closed(root,month):continue
            posted=entries.bill_index(root, queries=queries);replacements={}
            for proof in proofs:
                if proof['month']!=month:continue
                hit=posted.get(proof['entry_id'])
                if not hit or hit['month']!=month:continue
                txn=hit['txn'];item=deepcopy(next(v for v in docs[month]['items'] if v['id']==proof['entry_id']))
                category=entries.category_facets(txn)['category']
                if not category or len(txn.postings)!=2:
                    raise CorrectionError('进行中月份的退款组合需单独核对，未自动重写。','refund','refund_shape_unsupported',409)
                item['counter_account']=category
                updated=decision_model.apply_special(txn,item,decision_catalog(root,month=month,doc=docs[month], refund_files=queries.refund_files))
                if _cash(updated)!=_cash(txn) or updated.date!=txn.date:
                    raise CorrectionError('退款更正改变资金事实，未执行。','refund','refund_source_stale',409)
                replacements[txn.meta['lineno']]=updated
            if replacements:
                candidate_workspace.rewrite_refund_postings(month,replacements)
    return changed,refreshed_months
