"""Explicit confirmation of user-entered period-end observations, never mtime."""
from core.contracts import archive_paths

from decimal import Decimal,InvalidOperation
from pathlib import Path
from core.journal.core import data
from core.journal.parser import parser


def amounts(value):
    rows=value if isinstance(value,list) else [value]
    result={}
    for row in rows:
        if not row:continue
        try:
            number,currency=str(row).strip().split();number=Decimal(number)
            if not number.is_finite() or currency in result:raise ValueError()
        except (ValueError,InvalidOperation):raise ValueError('请按币种分别填写有效余额，同一币种不要重复。') from None
        text=format(number,'f')
        if '.' in text:text=text.rstrip('0').rstrip('.')
        result[currency]=text if number else '0'
    return result


def _value_hash(month,account,currency,value):
    from core.contracts.legacy_hash import correction_digest as digest
    return digest(dict(month=month,account=account,currency=currency,value=value))


def _legacy(root,month,account,values,*,find_archive,wanted):
    if root is None:return False
    name=find_archive(root,month)
    if not name:return False
    from core.application.saved_review import saved_balance
    frozen = archive_paths.inputs_root(root, month, name)
    try:old=amounts(saved_balance(frozen, month, account))
    except ValueError:return False
    if any(old.get(ccy)!=value for ccy,value in values.items()):return False
    path=frozen/'ledger'/month[:4]/(month[5:]+'.bean')
    if not path.is_file():return False
    entries,errors,_=parser.parse_file(str(path))
    if errors:return False
    observed={entry.amount.currency:entry.amount.number for entry in entries
        if isinstance(entry,data.Balance) and entry.account==account and str(entry.date)==wanted}
    return all(ccy in observed and observed[ccy]==Decimal(value) for ccy,value in values.items())


def verification(root,month,document,account,*,find_archive,phase):
    raw=(document.get('balances') or {}).get(account)
    try:values=amounts(raw)
    except ValueError:values={'invalid':'invalid'}
    if not values:return dict(status='missing',as_of=None,confirmed_on=None,basis=None,reason='未提供人工核对值，不代表余额为零或已经对账。')
    if phase['phase']!='ended':
        return dict(status='interim_unconfirmed',as_of=None,confirmed_on=None,basis=None,reason='本期尚未结束，已输入金额仅作未核资料保留。')
    proofs=(document.get('balance_confirmations') or {}).get(account) or {}
    expected_end=phase['as_of'];dates=[]; legacy_values={}
    for ccy,value in values.items():
        proof=proofs.get(ccy) or {}
        stamp=proof.get('confirmed_on')
        if (proof.get('value')!=value or proof.get('as_of')!=expected_end or not isinstance(stamp,str)
            or proof.get('value_hash')!=_value_hash(month,account,ccy,value)
            or stamp<phase['earliest_close_on'] or stamp>phase['today']):
            legacy_values[ccy] = value
        else:
            dates.append(stamp)
    withdrawn=any(row.get('account')==account and set(row.get('currencies') or ()).intersection(legacy_values)
                  for row in document.get('balance_withdrawals') or ())
    if not legacy_values or not withdrawn and _legacy(root,month,account,legacy_values,
                                                      find_archive=find_archive,wanted=phase['earliest_close_on']):
        return dict(status='period_end_confirmed',as_of=expected_end,confirmed_on=max(dates, default=None),
                    basis='user_confirmation' if dates else 'legacy_formal',
                    reason='沿用正式发行版的同币种同值余额依据。' if legacy_values else None)
    return dict(status='needs_confirmation',as_of=None,confirmed_on=None,basis=None,reason='该金额尚无明确期末确认，请核对后保存原值或正确余额。')


def confirm(month,document,submitted_amounts,previous,*,phase,snapshot_currencies=None):
    proofs=document.setdefault('balance_confirmations',{})
    for account,current in submitted_amounts.items():
        before=amounts(previous.get(account))
        scoped = (snapshot_currencies or {}).get(account)
        if phase['phase']=='ended' and current:
            confirmed = {ccy:dict(value=number,value_hash=_value_hash(month,account,ccy,number),
                                 as_of=phase['as_of'],confirmed_on=phase['today'])
                         for ccy,number in current.items() if scoped is None or ccy == scoped}
            proofs[account] = {**(proofs.get(account) or {}), **confirmed} if scoped else confirmed
        else:proofs.pop(account,None)
        withdrawn=set(before)-set(current)
        if withdrawn:
            document.setdefault('balance_withdrawals',[]).append(dict(account=account,currencies=sorted(withdrawn),values={ccy:before[ccy] for ccy in withdrawn},recorded_on=phase['today']))
        if before!=current:
            document.setdefault('balance_changes',[]).append(dict(account=account,before=before,after=current,recorded_on=phase['today']))


def unconfirmed(root,month,document,*,find_archive,phase):
    if phase['phase'] != 'ended':return []
    return [account for account in document.get('balances') or {}
            if verification(root,month,document,account,find_archive=find_archive,phase=phase)['status']=='needs_confirmation']


def require_confirmed(root,month,document,*,find_archive,phase):
    accounts=unconfirmed(root,month,document,find_archive=find_archive,phase=phase)
    if accounts:
        from core.contracts.errors import CorrectionError
        raise CorrectionError('人工余额仍是未核资料，请先明确确认期末余额；无值部分仍按既有缺口披露。',
            field='balances',code='period_balances_unconfirmed',status=409,accounts=accounts)
