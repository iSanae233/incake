"""Canonical Wise funding records, wire revisions and posting verification."""
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re

from core.contracts.source_errors import SourceError

META = 'wise_funding_components'


def _json(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))


def revision(value):
    return hashlib.sha256(_json(value).encode('utf-8')).hexdigest()


def number(value):
    n=None
    if isinstance(value,bool): raise SourceError('Wise','出资来源数值')
    try: n=Decimal(str(value))
    except (InvalidOperation,ValueError,TypeError): pass
    if n is None or not n.is_finite(): raise SourceError('Wise','出资来源数值')
    return n


def money(value):
    return format(number(value).normalize(),'f')


def components(rows,currencies):
    if not isinstance(rows,list) or not rows: raise SourceError('Wise','出资明细')
    out=[]
    for row in rows:
        if not isinstance(row,dict) or not re.fullmatch('[A-Z]{3}',str(row.get('currency') or '')):
            raise SourceError('Wise','出资币种')
        total,fee=number(row.get('total_debited')),number(row.get('included_fee'))
        purchase=total-fee
        if total<=0 or fee<0 or fee>total or ('purchase_component' in row and number(row['purchase_component'])!=purchase):
            raise SourceError('Wise','出资金额与内含费用')
        out.append({'currency':row['currency'],'total_debited':money(total),
                    'included_fee':money(fee),'purchase_component':money(purchase)})
    if sorted(r['currency'] for r in out)!=sorted(set(currencies)):
        raise SourceError('Wise','出资币种覆盖')
    return sorted(out,key=lambda r:r['currency'])


def record(original,funding,provenance):
    if (not isinstance(original,dict) or not isinstance(original.get('funding_currencies'),list)
            or not original['funding_currencies']
            or not all(isinstance(c,str) and re.fullmatch('[A-Z]{3}',c) for c in original['funding_currencies'])
            or len(set(original['funding_currencies']))!=len(original['funding_currencies'])
            or not all(isinstance(original.get(k),str) and original[k] for k in ('account','activity_id','resource_id','date','created_at'))
            or not isinstance(original.get('merchant_money'),dict)
            or not re.fullmatch('[A-Z]{3}',str(original['merchant_money'].get('currency') or ''))
            or number(original['merchant_money'].get('amount'))<=0):
        raise SourceError('Wise','出资原活动依据','protocol')
    return {'source_basis':original,'source_revision':revision(original),
            'funding':components(funding,original['funding_currencies']), 'provenance':provenance}


def encoded_metadata(value,account,category,fee_account):
    return {META:_json(value['funding']),'wise_merchant_money':_json(value['source_basis']['merchant_money']),
        'wise_funding_proof':_json(value),
        'wise_funding_revision':revision({'source_basis':value['source_basis'],'funding':value['funding']}),
        'wise_funding_source':str(value['provenance'].get('kind') or 'source'),
        'wise_funding_account':account,'wise_funding_purchase_account':category,
        'wise_funding_fee_account':fee_account}


def _evidence(txn):
    meta=txn.meta or {}
    if META not in meta:return {}
    try:
        raw=json.loads(meta[META]);merchant=json.loads(meta['wise_merchant_money'])
        rows=components(raw,[r['currency'] for r in raw])
        if not re.fullmatch('[A-Z]{3}', str(merchant['currency'])) or number(merchant['amount']) <= 0:
            return {}
    except (ValueError,KeyError,TypeError,SourceError):return {}
    if not all(isinstance(meta.get(k),str) and meta[k] for k in
               ('wise_funding_account','wise_funding_fee_account','wise_funding_purchase_account')):
        return {}
    # Only reclassify a purchase when every posted amount belongs to an
    # identified funding, principal or fee leg in one of its funding currencies.
    accounts = {meta['wise_funding_account'], meta['wise_funding_fee_account'],
                meta['wise_funding_purchase_account']}
    currencies = {r['currency'] for r in rows}
    if len(accounts) != 3 or not any(number(row['purchase_component']) > 0 for row in rows):
        return {}
    return {'rows': rows, 'merchant': merchant, 'accounts': accounts, 'currencies': currencies}


def purchase_evidence(txn):
    """Exact, unpriced source amounts that may be assigned a purchase purpose."""
    facts = _evidence(txn)
    if not facts:
        return {}
    meta = txn.meta
    rows, accounts, currencies = (facts[k] for k in ('rows', 'accounts', 'currencies'))
    if any(p.account not in accounts or getattr(p.units, 'currency', None) not in currencies
           or p.cost is not None or p.price is not None
           or not isinstance(p.units.number, Decimal) or not p.units.number.is_finite()
           or (p.units.number != 0 and (p.units.number < 0) != (p.account == meta['wise_funding_account']))
           for p in txn.postings):
        return {}
    cash_currencies={p.units.currency for p in txn.postings if p.account==meta['wise_funding_account']
                     and getattr(p.units,'currency',None) and p.units.number}
    if cash_currencies!={r['currency'] for r in rows}:return {}
    for row in rows:
        ccy=row['currency'];sums={}
        for posting in txn.postings:
            units=posting.units
            if units is not None and getattr(units,'currency',None)==ccy:
                sums[posting.account]=sums.get(posting.account,Decimal(0))+units.number
        if (sums.get(meta['wise_funding_account'],Decimal(0))!=-number(row['total_debited'])
                or sums.get(meta['wise_funding_fee_account'],Decimal(0))!=number(row['included_fee'])
                or sums.get(meta['wise_funding_purchase_account'],Decimal(0))!=number(row['purchase_component'])):
            return {}
    return facts


def statement_rows(txn):
    """Return the unique canonical row identifiers carried by a statement event."""
    try:
        rows = json.loads((txn.meta or {}).get("wise_statement_rows", "null"))
    except (TypeError, ValueError):
        return ()
    if (not isinstance(rows, list) or not rows
            or not all(isinstance(row, str) and re.fullmatch("[0-9a-f]{64}", row) for row in rows)
            or len(set(rows)) != len(rows)):
        return ()
    return tuple(sorted(rows))


def statement_purchase_evidence(txn):
    """Check the statement payment envelope agrees with its exact principal legs."""
    meta = txn.meta or {}
    rows = statement_rows(txn)
    if meta.get("wise_statement_event") != "purchase" or not rows:
        return {}
    facts = purchase_evidence(txn)
    if not facts:
        return {}
    try:
        proof = json.loads(meta["wise_funding_proof"])
        source, provenance = proof["source_basis"], proof["provenance"]
        if not isinstance(source, dict) or not isinstance(provenance, dict):
            return {}
        reference = meta["wise_statement_ref"]
        if (provenance["kind"] != "period_statement" or provenance["reference"] != reference
                or not reference.startswith("CARD-") or tuple(provenance["rows"]) != rows
                or source["resource_id"] != reference.removeprefix("CARD-")
                or source["date"] != str(txn.date) or source["account"] != meta["wise_funding_account"]
                or source["merchant_money"] != facts["merchant"] or proof["funding"] != facts["rows"]
                or set(source["funding_currencies"]) != facts["currencies"]
                or proof["source_revision"] != revision(source)
                or meta["wise_funding_revision"] != revision({"source_basis": source, "funding": facts["rows"]})):
            return {}
    except (KeyError, TypeError, ValueError, AttributeError):
        return {}
    return facts


def statement_refund_evidence(refund, original):
    """Identify the exact reversal of a particular statement purchase."""
    meta = refund.meta or {}
    if (meta.get("wise_statement_event") != "full_refund" or "refund" not in (refund.tags or ())
            or not statement_rows(refund) or original is None or original.date > refund.date):
        return False
    facts = statement_purchase_evidence(original)
    if not facts or (meta.get("wise_refund_of") != original.meta.get("wise_statement_ref")
                     or set(statement_rows(refund)) & set(statement_rows(original))):
        return False
    wallet = original.meta["wise_funding_account"]
    fee = original.meta["wise_funding_fee_account"]
    category = meta.get("wise_refund_category")
    if not isinstance(category, str) or not category.startswith("Expenses:") or category == fee:
        return False
    expected = {}
    for row in facts["rows"]:
        currency = row["currency"]
        for account, value in ((wallet, number(row["total_debited"])),
                               (category, -number(row["purchase_component"])),
                               (fee, -number(row["included_fee"]))):
            if value:
                expected[(account, currency)] = value
    actual = defaultdict(Decimal)
    for posting in refund.postings:
        units = posting.units
        key = (posting.account, getattr(units, "currency", None))
        if (key not in expected or posting.cost is not None or posting.price is not None
                or not isinstance(units.number, Decimal) or not units.number.is_finite()
                or (units.number > 0) != (expected[key] > 0)):
            return False
        actual[key] += units.number
    return actual == expected


def base_consideration(txn, facts, base):
    """Recover a recorded base amount only when funding allocation is determinate."""
    merchant = facts['merchant']
    if merchant['currency'] != base:
        return {}
    parts = {row['currency']: number(row['purchase_component']) for row in facts['rows']
             if number(row['purchase_component']) > 0}
    foreign = set(parts) - {base}
    if len(foreign) == 1:
        amount = number(merchant['amount']) - parts.get(base, Decimal(0))
        return {next(iter(foreign)): amount} if amount > 0 else {}
    if not foreign:
        return {}
    try:
        proof = json.loads(txn.meta['wise_funding_proof'])
        provenance = proof['provenance']
        source = proof['source_basis']
        if (provenance['kind'] != 'transaction_history_csv' or source['merchant_money'] != merchant
                or proof['source_revision'] != revision(source)
                or source['account'] != txn.meta['wise_funding_account'] or source['date'] != str(txn.date)
                or txn.meta['wise_funding_revision'] != revision({'source_basis': source, 'funding': facts['rows']})):
            return {}
        journal = [entry['row'] for entry in provenance['sources']]
        debits, funded = _verified_debits(journal, source)
        if components(funded, source['funding_currencies']) != facts['rows']:
            return {}
        consideration = defaultdict(Decimal)
        for row in debits:
            consideration[row['source_net']['currency']] += number(row['target_net']['amount'])
        if consideration[base] != parts.get(base, Decimal(0)) or any(consideration[ccy] <= 0 for ccy in foreign):
            return {}
    except (KeyError, TypeError, ValueError, SourceError):
        return {}
    return {ccy: consideration[ccy] for ccy in foreign}


def _capitalized_evidence(txn):
    facts = _evidence(txn)
    if not facts:
        return {}
    meta = txn.meta
    funding, fee, asset = (meta[k] for k in ('wise_funding_account', 'wise_funding_fee_account',
                                            'wise_funding_purchase_account'))
    base = meta.get('wise_funding_asset_currency')
    from core.domain.prepayments import ACCOUNT as PREPAYMENT, PURCHASE_TAG
    tags = txn.tags or ()
    recognized = ("durable" in tags and asset.startswith("Assets:")
                  or PURCHASE_TAG in tags and asset == PREPAYMENT)
    if (not recognized
            or not isinstance(base, str) or not re.fullmatch('[A-Z]{3}', base)):
        return {}
    principals = [p for p in txn.postings if p.account == asset]
    if (len(principals) != 1 or getattr(principals[0].units, 'currency', None) != base
            or principals[0].price is not None or principals[0].cost is not None):
        return {}
    totals = defaultdict(Decimal)
    prices = defaultdict(set)
    for posting in txn.postings:
        if posting.account == asset:
            continue
        if (posting.account not in (funding, fee) or posting.cost is not None
                or getattr(posting.units, 'currency', None) not in facts['currencies']):
            return {}
        totals[(posting.account, posting.units.currency)] += posting.units.number
        prices[posting.units.currency].add(posting.price)
    calculated = Decimal(0)
    for row in facts['rows']:
        ccy = row['currency']
        if (totals[funding, ccy] != -number(row['total_debited'])
                or totals[fee, ccy] != number(row['included_fee']) or len(prices[ccy]) != 1):
            return {}
        amount = number(row['purchase_component'])
        quote = next(iter(prices[ccy]))
        if ccy == base or amount == 0:
            if quote is not None:
                return {}
            calculated += amount
        elif quote is None or quote.currency != base or quote.number <= 0:
            return {}
        else:
            calculated += amount * quote.number
    # Documented base prices can require a repeating per-unit representation
    # on a foreign posting. The original base consideration remains exact.
    expected = (number(facts['merchant']['amount']) if facts['merchant']['currency'] == base else calculated)
    if principals[0].units.number != expected or expected <= 0:
        return {}
    return facts


def projection(txn):
    facts = purchase_evidence(txn) or _capitalized_evidence(txn)
    if not facts:
        return {}
    rows, merchant = facts['rows'], facts['merchant']
    return {'cash_components':[{'currency':r['currency'],'amount':-float(r['total_debited']),
            'fee':float(r['included_fee']),'purchase':float(r['purchase_component'])} for r in rows],
            'merchant_money':{'amount':float(number(merchant['amount'])),'currency':merchant['currency']}}

MISSING_TRUNCATED_CSV = '付款出资币种未完整显示，请补充交易历史 CSV'


def _verified_debits(rows, original):
    selected=[r for r in rows if r['resource_type']=='CARD_TRANSACTION'
              and r['resource_id']==original['resource_id'] and r['direction']=='OUT']
    if not selected:return [], []
    totals=defaultdict(lambda:{'total':0,'fee':0});merchant=0
    for row in selected:
        when=datetime.fromisoformat(row['created_at']).date()
        if abs((when-date.fromisoformat(original['date'])).days)>1:
            raise SourceError('Wise','CSV 与原活动日期不一致')
        src,fee,target,target_fee=(row[k] for k in ('source_net','source_fee','target_net','target_fee'))
        if fee['amount'] is None:
            raise SourceError('Wise','CSV 未提供完整源费用，不能按零处理')
        ccy=src['currency'];net=number(src['amount']);cost=number(fee['amount'])
        if (cost and fee['currency']!=ccy or target['currency']!=original['merchant_money']['currency']
                or (target_fee['amount'] is not None and number(target_fee['amount']))):
            raise SourceError('Wise','CSV 出资币种或目标费用尚不能核验')
        totals[ccy]['total']+=net+cost;totals[ccy]['fee']+=cost
        merchant+=number(target['amount'])
    if merchant!=number(original['merchant_money']['amount']):
        raise SourceError('Wise','CSV 与商户原币金额不一致')
    funding=[{'currency':ccy,'total_debited':str(v['total']),'included_fee':str(v['fee'])}
             for ccy,v in totals.items()]
    return selected, funding


def complete_currencies(rows, original):
    """Prove a truncated activity's full currency set from its exact CSV payment."""
    _, funding = _verified_debits(rows, original)
    if not funding:
        raise SourceError('Wise', MISSING_TRUNCATED_CSV)
    shown = set(original['funding_currencies'])
    supplied = {row['currency'] for row in funding}
    if not shown < supplied:
        raise SourceError('Wise', 'CSV 未完整覆盖活动所示出资币种')
    return sorted(supplied)


def supplemental(rows,original):
    selected, funding = _verified_debits(rows, original)
    if not selected:
        return None
    return record(original,funding,{'kind':'transaction_history_csv',
        'sources':[{'file':r['source_file'],'line':r['source_line'],
                    'row':{k:v for k,v in r.items() if k not in ('source_file','source_line')}} for r in selected]})
