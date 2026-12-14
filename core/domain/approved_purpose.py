"""Canonical signatures and posted purpose values for explicitly approved financial facts."""
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json

from core.journal.core import data
from core.journal.core.number import MISSING

from core.domain.wise_funding_facts import META as WISE_FUNDING, purchase_evidence
from core.matching_facts import bank_fee_components


NATIVE_PARTY = "counterparty_native"


def signature(txn):
    def number(n):return str(n.normalize()) if isinstance(n,Decimal) else str(n)
    body=dict(date=str(txn.date),payee=txn.payee,narration=txn.narration,postings=[
        dict(account=p.account,units=None if p.units is None or p.units is MISSING else [number(p.units.number),p.units.currency],
             cost=str(p.cost) if p.cost else None,price=None if p.price is None else [number(p.price.number),p.price.currency])
        for p in txn.postings])
    return hashlib.sha256(json.dumps(body,sort_keys=True,ensure_ascii=False).encode('utf-8')).hexdigest()


def record_digest(record):
    return hashlib.sha256(json.dumps(record,sort_keys=True,ensure_ascii=False).encode('utf-8')).hexdigest()


def posted_purpose(txn):
    """Formal settlement purpose carried by the approved posting producer."""
    meta=txn.meta or {}
    kind=meta.get('approved_financial_purpose')
    return kind if meta.get('approved_financial_fact') and kind in ('advance_cny','repayment_cny') else None


def source_identity(txn,funding_account):
    funds=[p for p in txn.postings if p.account==funding_account and p.units is not None]
    if len(funds)!=1:return None
    p=funds[0]
    value=dict(date=str(txn.date),payee=txn.payee,narration=txn.narration,account=funding_account,
               number=str(p.units.number.normalize()),currency=p.units.currency,cost=str(p.cost),price=str(p.price))
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode('utf-8')).hexdigest()


def current_purpose(record,txn=None,names=None):
    valid=False
    if txn is not None:
        try:
            # Construction is pure and checks every posting as well as the
            # pinned result. Reads and apply must accept the exact same source.
            apply_source_record(txn,record)
        except ValueError:
            pass
        else:
            valid=True
    if record['kind'] == NATIVE_PARTY:
        account = record['receivable_account']
        amount = -Decimal(record['source_amount'])
        return dict(kind=NATIVE_PARTY, label='往来付款' if amount > 0 else '往来收款',
                    account=account, account_cn=(names or {}).get(account,account),
                    currency=record['source_currency'], amount=str(amount),
                    recognition_month=record['month'], recognition_rate=None, source_valid=valid,
                    read_only_reason=('已按确认的原币金额计入往来。' if valid else
                                      '原始收付款依据已变化，请重新核对。'))
    value=Decimal(record['cny_amount'])
    if record['kind']=='repayment_cny':value=-value
    account=record['receivable_account']
    return dict(kind=record['kind'],label='代付应收' if record['kind']=='advance_cny' else '收到代付回款',
        account=account,account_cn=(names or {}).get(account,account),currency='CNY',amount=str(value),
        recognition_month=record['month'],recognition_rate=record['recognition_rate'],source_valid=valid,
        read_only_reason=('已按你确认的人民币结算依据更正；修改用途需先核对该次更正。' if valid else
                          '原始资金依据已变化，请先核对已确认的代付更正。'))


def apply_record(txn,record):
    tag=record_digest(record)
    if (txn.meta or {}).get('approved_financial_fact')==tag:
        if signature(txn)!=record['after_signature']:raise ValueError('已更正分录又有变化，请重新审核代付依据')
        return txn
    if record['kind'] == NATIVE_PARTY:
        return _apply_native(txn, record)
    if signature(txn)!=record['before_signature']:raise ValueError('代付原现金或原分录已变化，请重新审核，未覆盖原账')
    return _replacement(txn,record)


def apply_source_record(txn,record):
    if (txn.meta or {}).get('approved_financial_fact')==record_digest(record):return apply_record(txn,record)
    if record['kind'] == NATIVE_PARTY:
        return _apply_native(txn, record)
    if source_identity(txn,record['funding_account'])!=record.get('source_identity'):
        raise ValueError('已确认代付的原始资金依据已变化，请先重新核对')
    for p in txn.postings:
        if p.account==record['funding_account']:continue
        if (not p.account.startswith(('Expenses:','Income:')) or p.cost or p.price
                or p.units is not None and p.units is not MISSING and p.units.currency!=record['source_currency']):
            raise ValueError('代付原流水出现其他资产或跨币分录，请先重新核对')
    return _replacement(txn,record)


def _replacement(txn,record):
    tag=record_digest(record)
    funding=[p for p in txn.postings if p.account==record['funding_account'] and p.units is not None]
    if len(funding)!=1 or funding[0].cost:raise ValueError('代付资金腿不唯一，未猜测记账')
    source=funding[0];value=Decimal(record['cny_amount'])
    if value<=0 or not value.is_finite():raise ValueError('人民币结算金额必须为正数')
    if record['kind']=='advance_cny':
        if source.units.number>=0:raise ValueError('代付须对应真实付款')
        units=data.Amount(value,'CNY')
        price=data.Amount(-source.units.number/value,source.units.currency) if source.units.currency!='CNY' else None
        if source.units.currency=='CNY' and -source.units.number!=value:raise ValueError('代付人民币金额不一致')
    else:
        if source.units.currency!='CNY' or source.units.number!=value:raise ValueError('部分回款与实际人民币现金不一致')
        units=data.Amount(-value,'CNY');price=None
    target=data.Posting(record['receivable_account'],units,None,price,None,None)
    meta={k:v for k,v in (txn.meta or {}).items() if k not in ('borrowing_liability','borrowing_note')}
    if 'initial_note' in record:meta['note']=record['initial_note']
    meta.update(approved_financial_fact=tag,approved_financial_purpose=record['kind'],approved_financial_evidence=record['evidence'])
    result=txn._replace(meta=meta,postings=[source,target],tags=frozenset(set(txn.tags or ())|{'transfer'}))
    # The expected output is itself reviewed and pinned in the plan.
    if record.get('after_signature') and signature(result)!=record['after_signature']:
        raise ValueError('代付更正结果与审核计划不一致')
    return result


def build_record(txn,month,entry_id,kind,funding_account,receivable_account,rate,evidence):
    funds=[p for p in txn.postings if p.account==funding_account and p.units is not None]
    if len(funds)!=1:raise ValueError('审批来源缺少唯一资金腿')
    source=funds[0].units
    cny=(abs(source.number)*rate).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
    record=dict(month=month,entry_id=entry_id,kind=kind,funding_account=funding_account,
        receivable_account=receivable_account,cny_amount=str(cny),recognition_rate=str(rate),
        evidence=evidence,before_signature=signature(txn),source_identity=source_identity(txn,funding_account),
        source_amount=str(source.number),source_currency=source.currency,source_date=str(txn.date),
        initial_note=str((txn.meta or {}).get('note') or ''))
    record['after_signature']=signature(apply_record(txn,record))
    return record


def _native_source(txn, funding_account):
    """One funded amount, its ordinary purpose, and optionally source-proved fees."""
    funding = [p for p in txn.postings if p.account == funding_account]
    if len(funding) != 1 or not funding_account.startswith(('Assets:', 'Liabilities:')):
        raise ValueError('往来结算缺少唯一的原币资金腿')
    cash = funding[0]
    amount = getattr(cash.units, 'number', None)
    if (not isinstance(amount, Decimal) or not amount.is_finite() or not amount
            or cash.cost is not None or cash.price is not None):
        raise ValueError('往来结算的资金金额或计价无效')
    counters = [p for p in txn.postings if p is not cash]
    if any(not p.account.startswith(('Expenses:', 'Income:')) or p.cost or p.price for p in counters):
        raise ValueError('往来结算存在未确认的其他科目或币种')
    meta = txn.meta or {}
    if WISE_FUNDING in meta:
        if cash.account != meta.get('wise_funding_account') or not purchase_evidence(txn):
            raise ValueError('原始购置出资金额或费用已变化')
    elif len(counters) == 1:
        units = counters[0].units
        if units is not None and units is not MISSING and units != -cash.units:
            raise ValueError('往来金额与收付款金额不符')
    elif not bank_fee_components(txn):
        raise ValueError('合并往来本金和费用需要同一笔收付的完整资金依据')
    # Carry immutable source identifiers and fee evidence in addition to the
    # economic postings. An equal total with a different receipt is not a retry.
    basis = {key: meta[key] for key in (
        'serial', 'time', 'reversal_pair', 'wise_activity_id', 'wise_statement_ref',
        'wise_statement_rows', 'wise_funding_revision', WISE_FUNDING, 'wise_merchant_money'
    ) if key in meta}
    return cash, record_digest(basis)


def _apply_native(txn, record):
    cash, proof = _native_source(txn, record['funding_account'])
    if (source_identity(txn, cash.account) != record['source_identity']
            or proof != record['source_detail_digest'] or signature(txn) != record['before_signature']
            or cash.units.currency != record['source_currency'] or cash.units.number != Decimal(record['source_amount'])):
        raise ValueError('已确认往来的原始凭证或原币资金依据已变化，请重新核对')
    account = record['receivable_account']
    if not account.startswith('Assets:') or account == cash.account:
        raise ValueError('原币往来须有独立的往来明细科目')
    target = data.Posting(account, -cash.units, None, None, None, None)
    meta = dict(txn.meta or {}, user_counter_account=account, approved_financial_fact=record_digest(record),
                approved_financial_purpose=NATIVE_PARTY, approved_financial_evidence=record['evidence'])
    result = txn._replace(meta=meta, postings=[cash, target], tags=frozenset(txn.tags or ()) | {'transfer'})
    if record.get('after_signature') and signature(result) != record['after_signature']:
        raise ValueError('原币往来与已确认结果不一致')
    return result


def build_native_record(txn, month, entry_id, funding_account, receivable_account, evidence):
    """Approve the entire debited/credited amount in the funding currency."""
    if not isinstance(evidence, str) or not evidence.strip() or month != txn.date.strftime('%Y-%m'):
        raise ValueError('原币往来须有该期间的逐笔确认依据')
    cash, proof = _native_source(txn, funding_account)
    record = dict(month=month, entry_id=entry_id, kind=NATIVE_PARTY,
                  funding_account=funding_account, receivable_account=receivable_account,
                  evidence=evidence, before_signature=signature(txn),
                  source_identity=source_identity(txn, funding_account), source_detail_digest=proof,
                  source_amount=str(cash.units.number), source_currency=cash.units.currency,
                  source_date=str(txn.date))
    record['after_signature'] = signature(_apply_native(txn, record))
    return record
