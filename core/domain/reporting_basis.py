"""Financial presentation evidence in effect at a reporting date."""
from calendar import monthrange
from datetime import date
from decimal import Decimal
import json


def _day(value):
    text=str(value or '')
    parsed=date.fromisoformat(text)
    if parsed.isoformat()!=text:raise ValueError('列报依据日期须为YYYY-MM-DD')
    return parsed


def twelve_month_end(day):
    if day.year == date.max.year:
        return date.max
    last = monthrange(day.year + 1, day.month)[1]
    anniversary = last if day.day == monthrange(day.year, day.month)[1] else min(day.day, last)
    return date(day.year + 1, day.month, anniversary)


def principal_free_window(as_of, before):
    """The rolling twelve-month window must end before the first possible due day."""
    return twelve_month_end(_day(as_of)) < _day(before)


def validated(doc):
    doc = doc or {}
    if not isinstance(doc, dict) or doc.get('version', 1) != 1:
        raise ValueError('列报依据文件格式不正确')
    for key in ('maturities', 'liquidity'):
        rows = doc.get(key, [])
        if not isinstance(rows, list):
            raise ValueError('列报依据必须逐项登记')
        seen = set()
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get('account'), str):
                raise ValueError('列报依据缺少明确科目')
            exact=row.get('as_of');start=row.get('valid_from');end=row.get('valid_to')
            principal_free = key == 'maturities' and 'no_principal_before' in row
            if exact is not None or (key == 'maturities' and not principal_free):
                _day(exact)
                if start or end:raise ValueError('精确时点依据不能同时设置有效期间')
            else:
                _day(start)
                if end:
                    _day(end)
                    if str(end)<=str(start):raise ValueError('列报依据的终止日必须晚于起始日')
            identity = (row['account'], str(exact), str(start), *scope(row)[1:])
            if identity in seen:
                raise ValueError('同一科目与时点的列报依据重复')
            seen.add(identity)
            if key == 'maturities':
                if principal_free:
                    if exact is not None or 'current_principal' in row or not row.get('currency'):
                        raise ValueError('免还本金依据须指定有效起始日、币种及最早可能到期日')
                    if _day(row['no_principal_before']) <= _day(start):
                        raise ValueError('最早可能到期日必须晚于依据生效日')
                    continue
                amount = Decimal(str(row.get('current_principal')))
                if not amount.is_finite() or amount < 0 or not row.get('currency'):
                    raise ValueError('未来十二个月本金必须是明确币种的非负金额')
            elif row.get('classification') not in ('current', 'noncurrent', 'unknown'):
                raise ValueError('流动性分类依据取值不正确')
            elif row.get('symbol') and row.get('currency'):
                raise ValueError('同一分项依据不能同时混用标的和币种范围')
            elif 'remainder' in row and (row['remainder'] is not True or row.get('symbol') or row.get('currency')):
                raise ValueError('剩余部分列报依据不能同时指定标的或币种')
            if key=='liquidity' and any(k in row for k in ('amount','cny','market_value','value')):
                raise ValueError('持有用途依据不登记固定金额，金额须按每期原账推导')
    return doc


def scope(row):
    return row['account'], row.get('currency'), row.get('symbol'), bool(row.get('remainder'))


def applicable(facts,key,as_of):
    """Exact observations override that object's effective-dated timeline.

    Periods are [valid_from,valid_to). A later effective fact supersedes the
    earlier fact; an expired latest fact does not resurrect an older period.
    """
    stamp=str(as_of);point={};timeline={}
    for row in facts.get(key,[]):
        key_for_scope = scope(row)
        if row.get('as_of') is not None:
            if str(row['as_of']) == stamp:
                point[key_for_scope] = row
        elif str(row.get('valid_from','9999-12-31'))<=stamp:
            old = timeline.get(key_for_scope)
            if old is None or str(row['valid_from']) > str(old['valid_from']):
                timeline[key_for_scope] = row
    selected=[]
    for key_for_scope in dict.fromkeys([*timeline,*point]):
        row=point.get(key_for_scope) or timeline.get(key_for_scope)
        if row.get('as_of') is None and row.get('valid_to') and stamp>=str(row['valid_to']):continue
        if key == 'maturities' and 'no_principal_before' in row:
            if not principal_free_window(stamp, row['no_principal_before']):
                continue
            row = {**row, 'current_principal': '0'}
        selected.append(row)
    if key=='liquidity':
        groups={}
        for row in selected:groups.setdefault(row['account'],[]).append(row)
        for group in groups.values():
            whole = any(scope(row)[1:] == (None, None, False) for row in group)
            if len(group)>1 and (whole or (any(r.get('symbol') for r in group) and any(r.get('currency') for r in group))):
                raise ValueError('同一账户时点的整户与分项列报依据存在重叠，请先核对')
    return selected


def digest_basis(facts, as_of):
    fields = ('account', 'currency', 'symbol', 'remainder', 'classification', 'current_principal')
    matching = {
        name: [{k: row[k] for k in fields if k in row} for row in applicable(facts, name, as_of)]
        for name in ('maturities', 'liquidity')
    }
    if not any(matching.values()):
        return b''
    return json.dumps(matching, ensure_ascii=False, sort_keys=True, default=str).encode('utf-8')
