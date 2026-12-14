"""Validate the ordinary initialization draft against the supplied source schema."""
from copy import deepcopy
import re

from core.contracts.errors import InitializationError
from core.domain.policy_catalog import INITIALIZATION_FIELDS


ID=re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z')


def valid_statement_format(value):
    return (
        isinstance(value, dict) and set(value) == {'provider', 'revision', 'mapping_sha256'}
        and isinstance(value['provider'], str)
        and re.fullmatch(r'csv_[a-z][a-z0-9_]{0,63}', value['provider']) is not None
        and type(value['revision']) is int and 0 < value['revision'] < 2**31
        and isinstance(value['mapping_sha256'], str)
        and re.fullmatch(r'[a-f0-9]{64}', value['mapping_sha256']) is not None
    )


def structure(value, *, source_parameters):
    fields={'ledger_name','start_month','accounts','policy','opening_balances'}
    if not isinstance(value,dict) or set(value)-{'managed_accounts','functional_currency'}!=fields:
        raise InitializationError('请提交完整的建账草稿结构。','draft')
    if 'functional_currency' in value and not isinstance(value['functional_currency'], str):
        raise InitializationError('请选择本位币。', 'functional_currency')
    if not isinstance(value['ledger_name'],str) or not isinstance(value['start_month'],str):
        raise InitializationError('账本名称和月份应为文字。','draft')
    if not isinstance(value['accounts'],list) or len(value['accounts'])>100:
        raise InitializationError('请分批补充账户，本次最多100个。','accounts')
    if not isinstance(value['opening_balances'],list) or len(value['opening_balances'])>500:
        raise InitializationError('期初余额条目格式不正确或超过本次范围。','opening_balances')
    if not isinstance(value['policy'],dict) or value['policy'].keys()!=INITIALIZATION_FIELDS.keys() or any(not isinstance(v,str) for v in value['policy'].values()):
        raise InitializationError('请提交三项已支持的初始设置。','policy')
    ids=set()
    managed = value.get('managed_accounts', [])
    if not isinstance(managed, list) or len(managed) + len(value['accounts']) > 100:
        raise InitializationError('本次最多添加 100 个账户。', 'managed_accounts')
    for index, account in enumerate(managed):
        stem = f'managed_accounts.{index}'
        required = {'draft_id', 'product', 'name', 'currency', 'start_date'}
        optional = {'opened_on', 'opening_balance'}
        if (not isinstance(account, dict) or not required <= account.keys() <= required | optional | {'statement_format'}
                or any(not isinstance(account[k], str) for k in required)
                or any(account.get(k) is not None and not isinstance(account[k], str) for k in optional)):
            raise InitializationError('请核对账户及期初余额的格式。', stem)
        if account.get('statement_format') is not None and not valid_statement_format(account['statement_format']):
            raise InitializationError('请选择有效的账单格式。', stem + '.statement_format')
        if not ID.fullmatch(account['draft_id']) or account['draft_id'] in ids:
            raise InitializationError('账户草稿身份有误或重复。', stem + '.draft_id')
        ids.add(account['draft_id'])
    for index,account in enumerate(value['accounts']):
        allowed={'draft_id','channel','label','params','funding_ref','opened_on'}
        if not isinstance(account,dict) or set(account)-allowed or not {'draft_id','channel','label','params'}<=account.keys():
            raise InitializationError('账户资料结构不完整。',f'accounts.{index}')
        if any(not isinstance(account[k],str) for k in ('draft_id','channel','label')) or not isinstance(account['params'],dict):
            raise InitializationError('账户资料格式不正确。',f'accounts.{index}')
        if not ID.fullmatch(account['draft_id']) or account['draft_id'] in ids:
            raise InitializationError('账户草稿身份有误或重复。',f'accounts.{index}.draft_id')
        ids.add(account['draft_id'])
        for key in ('funding_ref','opened_on'):
            if account.get(key) is not None and not isinstance(account[key],str):
                raise InitializationError('请使用文字或留空。',f'accounts.{index}.{key}')
        allowed_params=source_parameters(account['channel'])
        for key,param in account['params'].items():
            if key not in allowed_params or not isinstance(param,str):
                raise InitializationError('请只填写该来源已支持的非密码资料；凭据通过专用表单保存。',f'accounts.{index}.params.{key}')
    for index,row in enumerate(value['opening_balances']):
        if not isinstance(row,dict) or set(row)!={'draft_id','target_key','currency','amount'} or any(not isinstance(v,str) for v in row.values()):
            raise InitializationError('请使用指定账户、币种和文字金额填写余额。',f'opening_balances.{index}')
    return deepcopy(value)


