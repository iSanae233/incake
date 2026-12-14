"""Validation of posted investment reward facts over explicit entries."""
from decimal import Decimal
import hashlib
import json


REWARD = 'noncash_reward'
ADOPTED_PURCHASE = 'adopted_purchase'


class InvestmentSourceError(ValueError):
    pass


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,
        separators=(',',':')).encode('utf-8')).hexdigest()


def money(n):
    return format(Decimal(str(n)).normalize(),'f')


def purchase_reward_records(records, month):
    return [record for record in records
            if isinstance(record, dict) and record.get("kind", REWARD) == REWARD
            and record.get("opening") is not True and record.get("confirmed") is True
            and isinstance(record.get("basis"), dict)
            and str(record["basis"].get("date", ""))[:7] == month]


def funding_posting_revision(records, month):
    """The exact per-trade decisions consumed when applying adopted purchases."""
    rows = purchase_reward_records(records, month)
    return digest(sorted(rows, key=digest))[:16] if rows else None


def cost_number(posting):
    return getattr(posting.cost,'number',getattr(posting.cost,'number_per',None))


def external_reward_amount(entry):
    """Verified reward credit, in native money; not investment price return."""
    meta=entry.meta or {}
    if meta.get('investment_contribution')!=REWARD:return None
    try:
        amount=Decimal(meta['investment_reward_amount']);ccy=meta['investment_reward_currency']
        income=meta['investment_reward_income'];proof=json.loads(meta['investment_reward_proof'])
        if (not amount.is_finite() or amount<=0 or digest(proof['basis'])!=meta['investment_reward_basis']
                or proof['basis_revision']!=meta['investment_reward_basis'] or proof['income_account']!=income
                or proof.get('confirmed') is not True or proof['basis']['date']!=str(entry.date)
                or proof['basis']['amount']!=money(amount) or proof['basis']['currency']!=ccy):raise ValueError
        basis=proof['basis']
        stock=[p for p in entry.postings if p.account==basis['account'] and p.units is not None
               and p.units.currency==basis['symbol'] and p.units.number==Decimal(basis['quantity'])
               and p.cost is not None and p.cost.currency==ccy and cost_number(p)==Decimal(basis['unit_cost'])]
        if len(stock)!=1 or any(p.price is not None for p in entry.postings):raise ValueError
        if any(p is not stock[0] and p.account!=income and not p.account.startswith('Expenses:') for p in entry.postings):raise ValueError
        credited=sum((p.units.number for p in entry.postings if p.account==income and p.units is not None and p.units.currency==ccy),Decimal(0))
        if credited!=-amount:raise ValueError
    except (KeyError,ValueError,TypeError,ArithmeticError):
        raise InvestmentSourceError('非现金奖励的来源或金额与已入账事实不一致') from None
    return amount,ccy
