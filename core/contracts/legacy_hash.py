"""The existing correction JSON digest only; other hash meanings stay separate."""
import hashlib
import json


def correction_digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,
                                    separators=(',',':'),default=str).encode()).hexdigest()


def transaction_content(txn):
    return dict(date=str(txn.date), payee=txn.payee or '', narration=txn.narration or '',
                tags=sorted(txn.tags or ()), links=sorted(txn.links or ()),
                meta={k: str(v) for k,v in (txn.meta or {}).items()
                      if k not in ('filename', 'lineno') and not k.startswith('__')},
                    postings=[dict(account=p.account, units=str(getattr(p.units,'number',None)) if hasattr(p.units,'number') else None,
                                   unit=getattr(p.units,'currency',None), cost=str(p.cost),
                               price=str(p.price)) for p in txn.postings])

