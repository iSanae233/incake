"""Replay already approved source facts using the persisted source revision."""
from copy import deepcopy
from datetime import date
from decimal import Decimal
from base64 import urlsafe_b64decode
import json

from core.journal.core import amount

from core.contracts.operation_paths import SOURCE_CORRECTIONS as PATH
from core.contracts.source_evidence import overlay_error as error
from core.contracts import queue_identity
from core.contracts.identity import reject_reserved, validate_legacy_overlay_link
from core.contracts.legacy_hash import correction_digest, transaction_content
from core.domain.merchant_rules import cash_direction
from core.matching_facts import cash_leg


def load(root, *, source_files):
    return source_files.source_overlay(root)


def active(root, source_month=None, *, source_files):
    return [row for row in load(root, source_files=source_files)["records"]
            if not row.get("superseded_by") and not row.get("withdrawn")
            and (source_month is None or row["source_month"] == source_month)]


def owner_month(root,month,tid,*,source_files):
    months={r['source_month'] for r in load(root,source_files=source_files)['records'] if r['entry_id']==tid
            and month in (r['source_month'],r['effective_values']['date'][:7])}
    if len(months)>1:raise error('原始来源所属月不唯一，请先核查。')
    return next(iter(months),month)


def fingerprint(root,month,*,source_files):
    """Root-independent protected overlay facts; copied proof locators may rebase."""
    records=deepcopy(active(root,month,source_files=source_files))
    for record in records:
        if record.get('source'):
            locator=record['source'].get('locator') or ''
            payload=json.loads(urlsafe_b64decode(locator+'='*(-len(locator)%4)))
            payload.pop('root',None)
            record['source']['locator']=correction_digest(payload)
    return correction_digest(records)


def revision(txn):
    return correction_digest(transaction_content(txn))


def replace(root,txn,new):
    leg = cash_leg(txn)
    funding = leg.account if leg is not None else None
    direction = cash_direction(leg.units) if leg is not None else "unknown"
    number = Decimal(new["amount"]) * (1 if direction == "in" else -1)
    return txn._replace(date=date.fromisoformat(new['date']),postings=[
        p._replace(account=new['account_id'],units=amount.Amount(number,new['currency'])) if p.account==funding else
        p._replace(units=amount.Amount(-number,new['currency'])) for p in txn.postings])


def active_source_months(root, effective_month, *, source_files):
    """Report the original source periods that now affect a selected month."""
    return [record["source_month"] for record in active(root, source_files=source_files)
            if record["effective_values"]["date"][:7] == effective_month]


def active_unreplaced_sources(root, source_month, replacing, *, source_files):
    """Retain original overlay facts outside the proposed replacement set."""
    return [record for record in active(root, source_month, source_files=source_files) if record["entry_id"] not in replacing]


def effective(root,month,txns,*,records=None,source_files=None):
    reject_reserved(txns)
    rows=active(root,month,source_files=source_files) if records is None else records
    if not rows:return list(txns)
    ids=queue_identity.txn_ids(txns);by_id=dict(zip(ids,txns));by_record={r['entry_id']:r for r in rows}
    if len(by_record)!=len(rows):raise error('同一来源存在相互冲突的活动更正，请先核查。')
    for tid,record in by_record.items():
        if tid not in by_id or revision(by_id[tid])!=record['source_revision']:
            raise error('已更正的原始来源已变化或缺失，请先撤回或重新核对该来源更正。')
    result=[]
    for tid,raw in zip(ids,txns):
        record=by_record.get(tid)
        if record is None:result.append(raw);continue
        txn=replace(root,raw,record['effective_values'])
        meta={**(txn.meta or {}),'source_entry_id':tid,'source_month':month,'source_original_revision':revision(raw)}
        if record:meta['source_correction_revision']=record['revision']
        result.append(txn._replace(meta=meta))
    return result


def verify_posted(root,txn,source_month,*,source_files):
    """Persisted reserved IDs are accepted only against real raw+overlay proof."""
    meta=txn.meta or {};tid=meta.get('source_entry_id')
    if not tid:return None
    if meta.get('source_month')!=source_month:raise error('来源所属月与有效账身份不一致。')
    # Preserve the last approved GL identity for inspection/reset even if a new
    # raw file has changed. Reapply (effective()) must still reject stale proof.
    record=next((r for r in load(root,source_files=source_files)['records'] if r['revision']==meta.get('source_correction_revision')
                 and r['source_month']==source_month and r['entry_id']==tid),None)
    try:validate_legacy_overlay_link(meta,source_month,record)
    except ValueError:raise error('有效账缺少已经确认的来源更正证明。') from None
    expected=record['effective_values']
    # The business counter may legitimately become a liability or another
    # expense through a separately audited decision. Validate only source facts.
    candidates=[p for p in txn.postings if p.account==expected['account_id'] and p.units
                and p.units.currency==expected['currency'] and abs(p.units.number)==Decimal(expected['amount'])]
    if str(txn.date)!=expected['date'] or len(candidates)!=1:
        raise error('有效账与已经确认的来源事实不一致。')
    return str(tid)
