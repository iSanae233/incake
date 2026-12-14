"""The statement source of an existing euro bank account in one physical ledger."""
from pathlib import Path
import re

from core.adapters.json_files import atomic_json, read_json
from core.contracts.errors import WalletError
from core.contracts.period import MONTH

CHANNEL = 'n26'
BINDING_FILE = 'config/n26-statement.json'


def get_binding(root):
    path = Path(root) / BINDING_FILE
    if path.resolve() != Path(root).resolve() / BINDING_FILE:
        raise WalletError('N26 账单来源配置不属于当前账本。', 'account_id', 409)
    return read_json(path)


def public_binding(binding):
    if binding is None:
        return None
    return {key: binding[key] for key in ('account_id', 'account', 'start_month', 'iban_tail')} | {
        'iban_confirmed': bool(binding['iban_digest'])}


def eligible(row):
    return (row['type'] == 'bank' and row['currency'] == 'EUR'
            and row['status'] == 'active' and row['source']['kind'] == 'manual'
            and len(row['beancount_accounts']) == 1 and not row.get('deleting'))


def attach(root, row, start_month):
    from core import community_statements
    if row.get('id') in community_statements.stored(root):
        raise WalletError('此账户已关联 CSV 结单。', 'account_id', 409)
    if not isinstance(start_month, str) or not MONTH.fullmatch(start_month):
        raise WalletError('请选择有效的开始月份。', 'start_month')
    from core.application.statement_sources import scheduled_stop
    stopped = scheduled_stop(root, row['id'])
    if stopped and start_month < stopped:
        raise WalletError('该月份已关联其他账单。', 'start_month', 409)
    current = get_binding(root)
    if not eligible(row):
        raise WalletError('请选择可用的欧元银行账户。', 'account_id')
    if current:
        if (current['account_id'], current['account'], current['start_month']) == (
                row['id'], row['beancount_accounts'][0], start_month):
            return public_binding(current)
        raise WalletError('本账本已关联 N26 月结单，请查看原账户和启用月份。', 'account_id', 409)
    binding = dict(account_id=row['id'], account=row['beancount_accounts'][0],
                   start_month=start_month, iban_digest=None, iban_tail=None)
    atomic_json(Path(root) / BINDING_FILE, binding)
    return public_binding(binding)


def confirm(root, account_id, month, digest, observation):
    binding = get_binding(root)
    if (not binding or binding['account_id'] != account_id or month < binding['start_month']
            or not observation or observation.get('account_id') != account_id
            or observation.get('account') != binding['account']
            or not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{64}', digest)
            or observation.get('iban_digest') != digest
            or not re.fullmatch(r'[A-Z0-9]{4}', str(observation.get('iban_tail') or ''))):
        raise WalletError('本期已识别账单与所选账户不一致，请更新识别并核对尾号。', 'iban', 409)
    if binding['iban_digest'] and binding['iban_digest'] != digest:
        raise WalletError('本期结单与此前确认的 N26 账户不一致。', 'iban', 409)
    if not binding['iban_digest']:
        binding.update(iban_digest=digest, iban_tail=observation['iban_tail'])
        atomic_json(Path(root) / BINDING_FILE, binding)
    return public_binding(binding)
