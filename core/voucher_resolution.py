"""Look up current and retained references against their originating ledger."""
from base64 import urlsafe_b64decode
import json
from pathlib import Path

from core.journal.core import data
from core.contracts import request_memo
from core import entry_records as entries, review_inputs
from core.contracts import archive_paths
from core.application.voucher_locator import selected_voucher_ref
from core.contracts import queue_identity
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import correction_digest as digest, transaction_content as _txn_content
from core.contracts.period import correction_month


def _transactions(root, month, archive=None, stage='posted', *, queries, authored_only=False):
    source = Path(root)
    if archive:
        queries.report_files.assert_archive_available(root, month, archive)
        source = archive_paths.inputs_root(root, month, archive)
    if stage == 'extracted':
        if archive:
            raise CorrectionError('历史发行版不接受未入账的来源', 'stage')
        txns = review_inputs.extracted_txns(source, month,mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads)
        identities = {id(t): {'id': i, 'source': 'bill'} for i,t in zip(queue_identity.txn_ids(txns),txns)}
    else:
        if authored_only:
            # One source-review pass covers several months of the same loaded
            # book. Its publication guard revalidates all observed inputs.
            loaded = request_memo.memo("authored-voucher-population", (source, queries.scopes.current_scope(source)),
                                       lambda: queries.load(source).entries)
        else:
            loaded = queries.load(source).entries
        txns = [t for t in loaded if isinstance(t, data.Transaction) and str(t.date)[:7] == month]
        identities = request_memo.memo('voucher-source-classification',
            (str(source),id(loaded),queries.scopes.current_scope(source)),
            lambda:entries.classify(source, loaded, entry_files=queries.entry_files, include_refs=False))
    return source, txns, identities


def refs_for_month(root, month, archive=None, stage='posted', *, queries, authored_only=False):
    values=request_memo.memo('voucher-month-refs',(str(root),month,archive,stage,authored_only,queries.scopes.current_scope(root)),
        lambda:_refs_for_month(root,month,archive,stage, queries=queries, authored_only=authored_only))
    return [(dict(ref),txn) for ref,txn in values]


def _refs_for_month(root, month, archive=None, stage='posted', *, queries, authored_only=False):
    _,txns,identities = _transactions(root,month,archive,stage, queries=queries, authored_only=authored_only)
    collisions = {}
    out = []
    locator_root, edition = queries.scopes.voucher_selection(root, correction_month(month), archive)
    for t in txns:
        ident=identities.get(id(t),{})
        if authored_only and ident.get('source') not in ('manual','adjustment') and not (t.meta or {}).get('adjustment_id'):
            continue
        signature=digest(_txn_content(t));ordinal=collisions.get(signature,0)
        collisions[signature]=ordinal+1
        out.append((selected_voucher_ref(locator_root,month,t,ident.get('id'),ident.get('source','other'),
                                         edition,stage,ordinal,signature), t))
    return out


def resolve_ref(root, reference, *, queries):
    queries.require_visible(root)
    locator = reference.get('locator') if isinstance(reference,dict) else reference
    try:
        if not isinstance(locator,str) or len(locator)>16_384:
            raise ValueError()
        payload=json.loads(urlsafe_b64decode(locator+'='*(-len(locator)%4)))
        if payload['v']!=1 or payload['root']!=queries.scopes.root_key(root):
            raise ValueError()
        if payload.get('context_owner'):
            from core import voucher_proofs
            ref,txn,_=voucher_proofs.resolve(root,payload,reference if isinstance(reference,dict) else None, queries=queries)
            return ref,txn
        if payload.get('voucher_proof_owner'):
            from core import voucher_proofs
            ref,txn,_=voucher_proofs.resolve_saved(root,payload,reference if isinstance(reference,dict) else None,queries=queries)
            return ref,txn
        candidates=refs_for_month(root,payload['month'],payload['archive'],payload['stage'], queries=queries)
    except CorrectionError:
        raise
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        raise CorrectionError('这张凭证的来源已变化，请重新打开记录。', 'target', 'voucher_stale',409) from None
    hit=next(((r,t) for r,t in candidates if r['locator']==locator),None)
    if hit is None or (isinstance(reference,dict) and reference != hit[0]):
        raise CorrectionError('这张凭证已有变化，请查看当前记录后再更正。','target','voucher_stale',409)
    return hit


def resolve_posted(root,entry_id,month=None,source=None, *, queries):
    if not isinstance(entry_id,str) or not entry_id:
        raise CorrectionError('请选择有当前身份的记录。','entry_id',status=400)
    if month is not None:correction_month(month)
    if source not in (None,'manual','bill','adjustment'):
        raise CorrectionError('请选择有效的记录来源。','source',status=400)
    found=[ref for m in queries.month_reads.known_months(root) for ref,txn in refs_for_month(root,m, queries=queries)
           if ref['entry_id']==entry_id and ref['stage']=='posted' and (source is None or ref['source']==source)]
    if len(found)>1 and month:
        selected=[r for r in found if r['month']==month or r.get('source_month')==month]
        if selected:found=selected
    if not found:raise CorrectionError('找不到这笔当前记录，请刷新账簿。','entry_id','not_found',404)
    if len(found)!=1:raise CorrectionError('这笔编号对应多条记录，请先选择当前凭证。','entry_id','voucher_ambiguous',409,options=found)
    return found[0]
