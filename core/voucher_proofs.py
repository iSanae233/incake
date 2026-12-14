""
from base64 import urlsafe_b64decode, urlsafe_b64encode
import json

from core.contracts import archive_paths
from core.application.voucher_locator import bind_saved
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import correction_digest, transaction_content
from core.journal.core import data
from core.domain.voucher_transaction import deserialize, serialize
from core.voucher_snapshot import snapshot


def resolve_saved(root,payload,reference=None,*,queries):
    owner=payload.get('voucher_proof_owner')
    row=queries.saved_voucher_proof(root,owner)
    if not row or correction_digest(row.get('proof'))!=row.get('sha256'):
        raise CorrectionError('所关联的原凭证证明缺失或已变化','locator','voucher_proof_corrupt',422)
    proof=row['proof'];ref=bind_saved(root,proof['ref'],owner,scopes=queries.scopes)
    expected=json.loads(urlsafe_b64decode(ref['locator']+'='*(-len(ref['locator'])%4)))
    txn=deserialize(proof['transaction'])
    if (payload!=expected or reference is not None and reference!=ref
            or correction_digest(transaction_content(txn))!=ref['content_revision']):
        raise CorrectionError('原凭证引用与冻结内容不同','locator','voucher_stale',409)
    return ref,txn,proof






def proof_key(ref):
    payload=json.loads(urlsafe_b64decode(ref['locator']+'='*(-len(ref['locator'])%4)))
    return correction_digest({k:payload.get(k) for k in ('month','entry_id','source','archive','stage','signature','ordinal')})


def bind(ref,owner,key,*,workspace_key):
    payload=json.loads(urlsafe_b64decode(ref['locator']+'='*(-len(ref['locator'])%4)))
    payload.update(root=workspace_key,context_owner=owner,context_key=key)
    result={**ref,'locator':urlsafe_b64encode(json.dumps(payload,sort_keys=True).encode()).decode().rstrip('=')}
    return result


def _from_retained_inputs(root,owner,content,key, *, queries):
    """Read-only upgrade for an older context: exact content signature only.

    A retained next-month input can prove a prior voucher only if its entire
    transaction matches the already frozen reference. Never search today's GL.
    """
    reference=None;labels={}
    for drill in content.get('drills',{}).values():
        for section in (drill.get('journal') or {}).get('months',[]):
            for row in section.get('rows',[]):
                ref=row.get('voucher_ref')
                if ref and proof_key(ref)==key:
                    reference=ref
                    if row.get('l2') or row.get('l1'):labels[row['acct']]=row.get('l2') or row['l1']
    if reference is None:return None
    frozen=archive_paths.inputs_root(root,owner['month'],owner['archive'])
    from core import entry_records as entries
    txns=queries.load(frozen).entries;identities=entries.classify(frozen,txns, entry_files=queries.entry_files)
    matches=[t for t in txns if isinstance(t,data.Transaction)
             and correction_digest(transaction_content(t))==reference['content_revision']
             and (reference['entry_id'] is None or (identities.get(id(t)) or {}).get('id')==reference['entry_id']
                  or (t.meta or {}).get('adjustment_id')==reference['entry_id'])]
    if len(matches)!=1:
        raise CorrectionError('保留资料不能唯一证明这张旧凭证，未用当前记录替代。','locator','voucher_proof_unavailable',422)
    txn=matches[0];details=snapshot(root,reference,txn,source_root=frozen, queries=queries)
    for posting in details['postings']:
        posting['account_name']=labels.get(posting['account'],'历史科目（旧版名称未单独保存）')
    if details.get('entry_view'):
        for posting in details['entry_view']['postings']:
            posting['account_cn']=labels.get(posting['account'],'历史科目（旧版名称未单独保存）')
    # The original issue timestamp is part of the retained comparison column's
    # source context when available, not the current retrieval time.
    created=queries.report_files.archive_created_at(root,reference['month'],reference['archive'])
    return dict(ref=reference,transaction=serialize(txn),snapshot=details,
                as_issued=dict(month=reference['month'],archive=reference['archive'],created_at=created))


def resolve(root,payload,reference=None, *, queries):
    owner=payload.get('context_owner')
    if not isinstance(owner,dict) or set(owner)!={'month','archive'}:
        raise CorrectionError('历史凭证的保留来源不完整','locator','voucher_stale',409)
    record=queries.report_files.comparison_record(root,owner['month'],owner['archive'])
    envelope, manifest_digest = record or (None,None)
    if (not envelope or envelope.get('manifest_sha256')!=manifest_digest
            or envelope.get('content_sha256')!=correction_digest(envelope.get('content'))):
        raise CorrectionError('保留的历史凭证资料校验未通过','locator','voucher_proof_corrupt',422)
    proof=envelope['content'].get('vouchers',{}).get(payload.get('context_key'))
    if proof is None:proof=_from_retained_inputs(root,owner,envelope['content'],payload.get('context_key'), queries=queries)
    if not proof:raise CorrectionError('此凭证未包含在保留版比较期资料中','locator','voucher_stale',409)
    ref=bind(proof['ref'],owner,payload['context_key'],workspace_key=queries.scopes.root_key(root))
    expected=json.loads(urlsafe_b64decode(ref['locator']+'='*(-len(ref['locator'])%4)))
    if payload!=expected or (reference is not None and reference!=ref) or ref['content_revision']!=payload.get('signature'):
        raise CorrectionError('历史凭证的引用不一致','locator','voucher_stale',409)
    txn=deserialize(proof['transaction'])
    if correction_digest(transaction_content(txn))!=ref['content_revision']:
        raise CorrectionError('历史凭证内容与冻结依据不同','locator','voucher_proof_corrupt',422)
    return ref,txn,proof
