"""The source cash, identity and compatibility facts of a saved association."""
from decimal import Decimal
from core.domain import manual_double


def _source_key(ref):
    return {k:ref.get(k) for k in ('month','entry_id','stage','content_revision')}


def _facts(txn):
    """Source cash/identity survives reclassification, never an amount change."""
    meta={k:str(v) for k,v in (txn.meta or {}).items() if k not in (
        'filename','lineno','recorded_at','updated_at','note','rule_source','rule_priority',
        'category_source','classification','classification_source','counter_account',
        'source_entry_id','source_month','source_original_revision','source_correction_revision') and not k.startswith('__')}
    return dict(date=str(txn.date),payee=txn.payee or '',narration=txn.narration or '',meta=meta,
                cash=[dict(account=a,currency=ccy,amount=str(v.normalize())) for (a,ccy),v in sorted(_cash(txn).items())],
                costs=[str((p.cost,p.price)) for p in txn.postings if p.cost or p.price])


def _find_source(link,imported):
    found=[(r,t) for r,t in imported if r['month']==link['imported']['month'] and r['entry_id']==link['imported']['entry_id']]
    if len(found)==1:return found[0]
    # A changed amount changes queue id. Only a unique native source identity
    # may reconnect it; merchant/date/amount similarity is not identity proof.
    metadata=(link.get('source_facts') or {}).get('meta',{})
    keys=('native_provider','native_instance','native_event_kind','native_event_id','source_account_id')
    if all(metadata.get(k) for k in keys[:4]):
        matches=[(r,t) for r,t in imported if r['month']==link['imported']['month']
                 and all(str((t.meta or {}).get(k) or '')==str(metadata.get(k) or '') for k in keys)]
        if len(matches)==1:return matches[0]
    return None


def _can_replace(txn):
    # Securities/native FX and specially classified refunds/borrowing retain
    # their own source-purpose workflow; this link cannot rewrite them.
    return bool(_cash(txn) and not (set(txn.tags or ()) & {'refund','borrow','repayment'})
                and all(not p.cost and not p.price for p in txn.postings)
                and all(p.account.startswith(('Assets:','Liabilities:','Expenses:','Income:')) for p in txn.postings))


def _cash(txn):
    funders = None
    if (txn.meta or {}).get(manual_double.META):
        try:
            funders = set(manual_double.record_of(txn).get("funding_accounts") or ())
        except ValueError:
            return {}
    result={}
    for p in txn.postings:
        if (isinstance(getattr(p.units,'number',None),Decimal)
                and p.account.startswith(('Assets:','Liabilities:')) and p.cost is None):
            if funders is not None and p.account not in funders:
                continue
            key=(p.account,p.units.currency)
            result[key]=result.get(key,Decimal(0))+p.units.number
    return {key:value for key,value in result.items() if value}


def _summary(txn):
    return dict(date=str(txn.date),payee=txn.payee or '',narration=txn.narration or '',
                amounts=[dict(account=a,currency=ccy,amount=format(v,'f')) for (a,ccy),v in _cash(txn).items()])


def active_links(document):
    return [row for row in document.get("links",[]) if not row.get("replaced_by")]
