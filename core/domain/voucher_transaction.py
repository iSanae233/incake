"""Voucher transaction ordering and lossless encoding of persisted proof records."""
from datetime import date, datetime
from decimal import Decimal
import math

from core.journal.core import amount, data, position
from core.journal.core.number import MISSING
from core.contracts.errors import CorrectionError
from core.domain.counterparty_settlement import AUTO_TAG


def _pack(value):
    if value is MISSING:return {'missing':True}
    if value is None or isinstance(value,(str,bool,int)):return value
    if isinstance(value,Decimal):return {'decimal':str(value)}
    if isinstance(value,datetime):return {'datetime':value.isoformat()}
    if isinstance(value,date):return {'date':str(value)}
    if isinstance(value,amount.Amount):return {'amount':[str(value.number),value.currency]}
    if isinstance(value,float) and math.isfinite(value):return {'float':repr(value)}
    if isinstance(value,dict):return {'dict':[[k,_pack(v)] for k,v in value.items()]}
    if isinstance(value,list):return {'list':[_pack(v) for v in value]}
    if isinstance(value,tuple):return {'tuple':[_pack(v) for v in value]}
    if isinstance(value,(set,frozenset)):return {'set':[_pack(v) for v in sorted(value,key=str)]}
    raise CorrectionError('原凭证含无法完整保留的资料类型，未回收其来源版',code='voucher_proof_unsupported',status=409)


def _unpack(value):
    if not isinstance(value,dict):return value
    if len(value)!=1:raise CorrectionError('历史凭证证明格式异常',code='voucher_proof_corrupt',status=422)
    typ,body=next(iter(value.items()))
    if typ=='missing' and body is True:return MISSING
    if typ=='decimal':return Decimal(body)
    if typ=='date':return date.fromisoformat(body)
    if typ=='datetime':return datetime.fromisoformat(body)
    if typ=='amount':return amount.Amount(Decimal(body[0]),body[1])
    if typ=='float':return float(body)
    if typ=='dict':return {k:_unpack(v) for k,v in body}
    if typ=='list':return [_unpack(v) for v in body]
    if typ=='tuple':return tuple(_unpack(v) for v in body)
    if typ=='set':return frozenset(_unpack(v) for v in body)
    raise CorrectionError('历史凭证证明格式暂不受支持',code='voucher_proof_corrupt',status=422)


def serialize(txn):
    postings=[]
    for p in txn.postings:
        cost=None
        if p.cost:
            cost=dict(kind='cost' if isinstance(p.cost,position.Cost) else 'spec',
                      values=[_pack(v) for v in p.cost])
        postings.append(dict(account=p.account,units=_pack(p.units),cost=cost,price=_pack(p.price),
                             flag=p.flag,meta=_pack(p.meta)))
    meta={k:v for k,v in (txn.meta or {}).items() if k not in ('filename','lineno') and not k.startswith('__')}
    return dict(meta=_pack(meta),date=str(txn.date),flag=txn.flag,payee=txn.payee,narration=txn.narration,
                tags=sorted(txn.tags or ()),links=sorted(txn.links or ()),postings=postings)


def deserialize(value):
    postings=[]
    for p in value['postings']:
        spec=p['cost'];cost=None
        if spec:
            constructor=position.Cost if spec['kind']=='cost' else position.CostSpec
            cost=constructor(*[_unpack(v) for v in spec['values']])
        postings.append(data.Posting(p['account'],_unpack(p['units']),cost,_unpack(p['price']),p['flag'],_unpack(p['meta'])))
    return data.Transaction(_unpack(value['meta']),date.fromisoformat(value['date']),value['flag'],
                            value['payee'],value['narration'],frozenset(value['tags']),frozenset(value['links']),postings)


# 月末计量凭证排到当日最后：折旧 → 公允价值变动 → 往来冲销 → 汇兑损益
AUTO_TXN_RANK = {"dep-auto": 1, "fv-auto": 2, AUTO_TAG: 3, "fx-auto": 4}

def journal_sort_key(entry):
    """序时账与有效账本摘要共用的纯排序键：日期、月末计量次序。

    调用方须稳定排序，保持同日同 rank 的原始次序；不按金额/文本破并列。
    """
    rank = max((AUTO_TXN_RANK.get(tag, 0) for tag in (entry.tags or ())), default=0)
    return entry.date, rank
