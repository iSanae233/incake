"""Exact-identity funding evidence; no FX inference and no merchant rules."""
from core.application.saved_review import saved_queue
from core.adapters.wise_funding_records import read_record_document
from core.contracts.source_formats import WISE_FUNDING_RECORDS_PATH as RELATIVE_PATH
from core.domain import review_decisions
from core.application.authored_ledger import authored_in_month
from datetime import datetime,timezone
from decimal import Decimal
import re

from core.contracts.source_errors import SourceError

from core.contracts.importer_versions import IMPORTER_VERSIONS
from core.domain.wise_funding_facts import (
    META, complete_currencies, components, encoded_metadata, money, number, projection, record, revision,
    supplemental as supplemental_from_csv,
)

VERSION = IMPORTER_VERSIONS["wise_funding"]


def load(root, month):
    """Validate only the saved funding facts that can affect this period."""
    exists, doc = read_record_document(root)
    if not exists:
        return []
    if not isinstance(doc,dict) or doc.get('version')!=1 or not isinstance(doc.get('records'),list):
        raise SourceError('Wise','出资补充来源', 'protocol')
    out=[];keys=set()
    for row in doc['records']:
        if not isinstance(row,dict):raise SourceError('Wise','出资补充来源','protocol')
        original=(row or {}).get('source_basis') or {}
        if not isinstance(original,dict):raise SourceError('Wise','出资补充来源','protocol')
        if str(original.get('date',''))[:7]!=month: continue
        if not isinstance(row.get('provenance'),dict) or row['provenance'].get('kind')!='user_confirmed':
            raise SourceError('Wise','出资来源尚未经确认')
        if row.get('source_revision')!=revision(original):raise SourceError('Wise','出资补充来源版本')
        key=(original.get('account'),original.get('activity_id'),original.get('resource_id'))
        if not all(isinstance(v,str) and v for v in key) or key in keys:
            raise SourceError('Wise','出资补充来源身份')
        keys.add(key)
        out.append(record(original,row.get('funding'),row.get('provenance') or {}))
    return out


def manual_entries(root, month, *, source_reads):
    rows, errors = authored_in_month(root, month, read_authored=source_reads.authored_month)
    if errors:
        raise SourceError('Wise','已有人工分录来源','protocol')
    return rows


def input_dependencies(root, month, *, include_csv=True, observe_csv=False, source_reads):
    """Return the held funding, explicit manual links and relevant CSV basis."""
    records=load(root,month)
    result={'@wise_funding/'+month:revision([{'source_basis':r['source_basis'],'funding':r['funding']}
        for r in sorted(records,key=lambda r:r['source_revision'])])} if records else {}
    if include_csv and not observe_csv:
        result.update(source_reads.strict_funding_csv(root, month))
    from core.domain.source_transaction import txn_basis
    covered=[txn_basis(t) for t in manual_entries(root,month,source_reads=source_reads)
             if (t.meta or {}).get('wise_activity_id') and (t.meta or {}).get('wise_resource_id')]
    if covered:result['@wise_funding/manual/'+month]=revision(covered)
    if include_csv and observe_csv:
        result.update(source_reads.observed_funding_csv(root, month))
    return result



def basis(activity,account,primary,secondary,clean,*,csv_rows=()):
    resource=activity.get('resource') or {}
    aid,rid=activity.get('id'),resource.get('id')
    raw=clean(activity.get('secondaryAmount') or '')
    labels=([secondary[1]] if secondary else [x.strip() for x in raw.split(',')]
            if raw else [primary[1]] if primary else [])
    truncated = bool(labels and labels[-1] in ('…', '...'))
    if truncated:
        labels.pop()
    when=None
    try:
        when=datetime.fromisoformat(activity['createdOn'].replace('Z','+00:00'))
    except (KeyError,ValueError,TypeError): pass
    if (not isinstance(aid,(str,int)) or isinstance(aid,bool) or not str(aid)
            or not isinstance(rid,(str,int)) or isinstance(rid,bool) or not str(rid)
            or resource.get('type')!='CARD_TRANSACTION' or activity.get('type')!='CARD_PAYMENT'
            or activity.get('status')!='COMPLETED' or not primary or primary[0]<=0 or primary[2]
            or not when or when.tzinfo is None or not labels
            or not all(re.fullmatch('[A-Z]{3}',c) for c in labels)):
        raise SourceError('Wise','付款来源身份或资金币种')
    original = {'account':account,'activity_id':str(aid),'resource_id':str(rid),
        'created_at':when.astimezone(timezone.utc).isoformat().replace('+00:00','Z'),
        'date':when.astimezone(timezone.utc).date().isoformat(),
        'merchant':clean(activity.get('title') or ''),'narration':clean(activity.get('description') or ''),
        'merchant_money':{'amount':money(primary[0]),'currency':primary[1]},
        'funding_currencies':sorted(set(labels))}
    if truncated:
        original['funding_currencies'] = complete_currencies(csv_rows, original)
    return original


def already_booked(root,original,funding,*, source_reads):
    if root is None:return False
    from decimal import Decimal
    expected={r['currency']:-number(r['total_debited']) for r in funding['funding']}
    exact=[];unbound=[]
    for txn in manual_entries(root,original['date'][:7],source_reads=source_reads):
        vector={}
        for p in txn.postings:
            if p.account==original['account'] and getattr(p.units,'currency',None):
                vector[p.units.currency]=vector.get(p.units.currency,Decimal(0))+p.units.number
        if not vector:continue
        meta=txn.meta or {}
        identity=(str(meta.get('wise_activity_id'))==original['activity_id']
                  and str(meta.get('wise_resource_id'))==original['resource_id'])
        if identity:
            if str(txn.date)!=original['date'] or vector!=expected:
                raise SourceError('Wise','已有人工覆盖与实际出资冲突')
            exact.append(txn)
        elif str(txn.date)==original['date'] and vector==expected:
            unbound.append(txn)
    if len(exact)==1 and not unbound:return True
    if exact or unbound:
        raise SourceError('Wise','本笔可能已有人工覆盖但缺少唯一来源绑定，请核对后重识别')
    return False


def supplemental(root,original):
    rows=load(root,original['date'][:7]) if root is not None else []
    same=[r for r in rows if r['source_basis'].get('account')==original['account']
          and r['source_basis'].get('activity_id')==original['activity_id']]
    if not same:return None
    if len(same)!=1 or same[0]['source_basis']!=original:
        raise SourceError('Wise','出资补充与原活动事实不一致')
    return same[0]


def confirmed_category(root,original,*,mode_of,source_reads):
    """Reuse an existing human decision only for the exact API source identity."""
    if root is None:return None
    from core import decision_model
    from core.application.extracted_transactions import raw_transactions
    month=original['date'][:7]
    previous=raw_transactions(root,month,mode_of=mode_of,source_reads=source_reads)
    matches=[(tid,t) for tid,t in previous.items()
             if str((t.meta or {}).get('wise_activity_id'))==original['activity_id']
             and str((t.meta or {}).get('wise_resource_id'))==original['resource_id']]
    if len(matches)!=1:return None
    tid,txn=matches[0];doc=saved_queue(root, month)
    item=next((i for i in doc.get('items') or [] if i.get('id')==tid),{})
    d=item.get('decision') or {};override=review_decisions.overrides(doc).get(tid) or {}
    if any(d.get(k) or override.get(k) for k in ('transfer_account','refund','repayment','borrowing','external_purpose','durable')):
        return None
    target=override.get('account') or d.get('account')
    if not target and d.get('confirmed') is True:
        target=decision_model.item_of(txn)['counter_account']
    return target if isinstance(target,str) and target.startswith('Expenses:') and target!='Expenses:Uncategorized' else None


def preserve_linked_original(root,original,funding,*,saved_refunds,mode_of,source_reads):
    ""





    if root is None or len(funding['funding']) != 1:
        return False
    from core.contracts.errors import RefundLinkError
    from core.application.extracted_transactions import raw_transactions
    month=original['date'][:7]
    previous=raw_transactions(root,month,mode_of=mode_of,source_reads=source_reads)
    matches=[(tid,t) for tid,t in previous.items()
             if str((t.meta or {}).get('wise_activity_id'))==original['activity_id']
             and str((t.meta or {}).get('wise_resource_id'))==original['resource_id']]
    if len(matches)!=1:
        return False
    tid,txn=matches[0]
    try:
        linked=any(ref['entry_id']==tid and ref['month']==month
                   for ref in saved_refunds(root))
    except RefundLinkError:
        raise SourceError('Wise','已有跨月退款引用依据不完整') from None
    if not linked or META in (txn.meta or {}) or len(txn.postings)!=2:
        return False
    leg=txn.postings[0];part=funding['funding'][0]
    if (str(txn.date)!=original['date'] or (txn.payee or '')!=original['merchant']
            or txn.narration!=(original['narration'] or 'CARD_PAYMENT') or leg.account!=original['account']
            or getattr(leg.units,'currency',None)!=part['currency']
            or leg.units.number!=-number(part['total_debited'])):
        raise SourceError('Wise','已有退款原单与当前实际出资不一致')
    return True


def from_statements(original,statements):
    """COMPACT JSON, exact CARD resource reference; never date/amount matching."""
    rows=[]
    for ccy in original['funding_currencies']:
        body=statements.get(ccy)
        if not isinstance(body,dict) or not isinstance(body.get('transactions'),list):
            raise SourceError('Wise','分币种账单来源')
        query=body.get('query') or {}
        if query.get('currency')!=ccy:raise SourceError('Wise','账单币种来源')
        selected=[r for r in body['transactions'] if r.get('referenceNumber')=='CARD-'+original['resource_id']]
        if not selected:raise SourceError('Wise','账单中的付款资源身份')
        total=fee=Decimal(0)
        for item in selected:
            cash=item.get('amount') or {};fees=item.get('totalFees') or {}
            if (item.get('type')!='DEBIT' or str(item.get('date',''))[:10]!=original['date']
                    or cash.get('currency')!=ccy or fees.get('currency')!=ccy
                    or cash.get('value') is None or fees.get('value') is None):
                raise SourceError('Wise','账单付款出资明细')
            total+=abs(number(cash['value']));fee+=number(fees['value'])
        rows.append({'currency':ccy,'total_debited':str(total),'included_fee':str(fee)})
    return record(original,rows,{'kind':'balance_statement','statement_type':'COMPACT'})


def resolve(root,original,statement_reader,*,csv_rows=None,source_reads):
    saved=supplemental(root,original)
    if csv_rows is None:
        csv_rows = source_reads.funding_csv_rows(root)
    exported = supplemental_from_csv(csv_rows, original)
    if exported is not None:
        if saved is not None and exported['funding']!=saved['funding']:
            raise SourceError('Wise','CSV 与已确认出资来源冲突')
        return exported
    unavailable=None
    try:
        statements={ccy:statement_reader(ccy) for ccy in original['funding_currencies']}
    except SourceError as exc:
        unavailable=exc
    if unavailable is not None:
        if saved is not None:
            return saved
        raise unavailable
    automatic=from_statements(original,statements)
    if saved is not None and automatic['funding']!=saved['funding']:
        raise SourceError('Wise','在线账单与已确认出资来源冲突')
    return automatic


