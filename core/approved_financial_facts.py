""




from core.contracts import queue_identity
from core.contracts.source_evidence import digest

from core.domain.approved_purpose import (
    NATIVE_PARTY, apply_record, apply_source_record, build_native_record, build_record, current_purpose, posted_purpose,
    record_digest, signature, source_identity,
)

from core.contracts.source_evidence import APPROVED_FINANCIAL_FACTS_PATH as PATH
VERSION=1


def load(root, *, read_approved):
    doc = read_approved(root)
    doc=doc or {}
    if not isinstance(doc,dict) or doc.get('version',1)!=1:raise ValueError('已确认往来依据格式不正确')
    records=doc.get('records',[])
    if not isinstance(records,list):raise ValueError('已确认往来依据须逐笔登记')
    seen=set()
    for r in records:
        key=(r['month'],r['entry_id'])
        if key in seen or r['kind'] not in ('advance_cny','repayment_cny',NATIVE_PARTY):raise ValueError('往来依据重复或类型不正确')
        seen.add(key)
        if not r['receivable_account'].startswith('Assets:') or not r.get('evidence'):
            raise ValueError('代付依据须有应收科目和明确确认来源')
    return records



def records_for(root,month=None,*,read_approved):
    return {r['entry_id']:r for r in load(root,read_approved=read_approved) if month is None or r['month']==month}


def input_dependencies(root, month, *, read_approved):
    """Fingerprint only the approved records that can affect this extraction."""
    records = [record for record in load(root,read_approved=read_approved) if record['month'] == month]
    return {'@approved_financial_facts/' + PATH: digest(records)} if records else {}




def lookup(root, month, tid, txn=None, names=None, *, raw_transaction=None, read_approved):
    record=records_for(root,month,read_approved=read_approved).get(tid)
    if record and txn is not None and (txn.meta or {}).get('approved_financial_fact'):
        txn = raw_transaction
    return current_purpose(record,txn,names) if record else None


def guard_write(root,month,tids,*,note_values=None,read_approved):
    protected=records_for(root,month,read_approved=read_approved)
    for tid in tids:
        if tid not in protected:continue
        if note_values is not None and 'note' in note_values and not set(note_values)-{'note','decided_on'}:continue
        raise ValueError('这笔已按确认的往来结算依据更正；此处不能更改用途、学习规则或撤销，请先核对该次更正。')






def reconcile(root,month,transactions,*,read_approved):
    records={r['entry_id']:r for r in load(root,read_approved=read_approved) if r['month']==month}
    if not records:return transactions
    ids=queue_identity.txn_ids(transactions)
    if set(records)-set(ids):raise ValueError('已确认往来的原流水缺失，请先核对来源')
    return [apply_record(t,records[tid]) if tid in records else t for tid,t in zip(ids,transactions)]
