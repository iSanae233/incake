"""Stable financial identity and the revision of an approved refund original."""
from decimal import Decimal

from core.contracts.legacy_hash import correction_digest
from core.domain.source_transaction import ID_META_FIELDS


def stable_facts(txn):
    def number(value):
        text=format(value,'f')
        return text.rstrip('0').rstrip('.') if '.' in text else text
    meta={k:str(v) for k,v in (txn.meta or {}).items() if k not in (
        'filename','lineno','source_file','recorded_at','updated_at','note',
        'supersedes_manual','manual_source_link',*ID_META_FIELDS) and not k.startswith('__')}
    return dict(date=str(txn.date),payee=(txn.meta or {}).get('payee_raw',txn.payee) or '',
                narration=txn.narration or '',meta=meta,
                postings=[dict(account=p.account,number=number(p.units.number) if isinstance(getattr(p.units,'number',None),Decimal) else None,
                               currency=getattr(p.units,'currency',None),cost=str(p.cost),price=str(p.price))
                          for p in txn.postings])


def reference_for(anchor,month,identity,txn,category,original_amount,original_currency):
    # This is still a content revision: a changed amount/category/original
    # currency produces a different basis and invalidates old selections.
    def normalize(value):
        if value is None:return None
        value=str(value)
        return value.rstrip('0').rstrip('.') if '.' in value else value
    basis=correction_digest(dict(version=1,anchor=anchor,month=month,entry_id=identity,
                        source=stable_facts(txn),category=category,
                        original_amount=normalize(original_amount),original_currency=original_currency))
    return dict(month=month,entry_id=identity,basis_revision=basis)


def _leg(txn):
    from core.matching_facts import cash_leg
    return cash_leg(txn) if txn is not None else None


def _posted_ref(txn):
    meta = txn.meta or {}
    keys = ("refund_original_month", "refund_original_entry_id", "refund_original_basis_revision")
    if any(k in meta for k in keys):
        return dict(zip(("month", "entry_id", "basis_revision"), (meta.get(k) for k in keys)))
    return None
