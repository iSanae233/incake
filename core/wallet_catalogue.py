"""Read wallet source instances and applicability from account declarations."""
from datetime import date
from pathlib import Path

from core.application.channel_catalogue import by_id
from core.contracts.channel_schema import MULTIPLE_WALLETS, filename_month, target_name
from core.contracts.source_formats import wallet_filename
from core import account_identity
from core.application import account_source_selection as account_sources
from core.contracts.errors import WalletError
from core.account_dates import declaration_in_month
from core.account_declarations import list_accounts
from core.adapters.wallet_creation_state import assert_ready
from core.contracts.account_record_paths import WALLET_CREATE_JOURNAL as JOURNAL


def instances(root):
    if root is None:
        return []
    assets=list(account_sources.valid_assets(root))
    known={a.get('account_id') for a in assets if account_sources.is_wallet_instance(a)}
    for row in account_identity.generate(root):
        source=row['source']
        if account_sources.is_wallet_instance(source) and row['id'] not in known:
            assets.append({**source,'label':row['name']})
    return [a for a in assets if account_sources.is_wallet_instance(a)]


def applies_to_month(root,asset,month,*,declared=None):
    if not account_sources.is_wallet_instance(asset):
        return True
    declared = ({row["account"]: row for row in list_accounts(root)} if declared is None else declared)
    primary = declared.get(account_sources.asset_accounts(asset)[0])
    return declaration_in_month(primary, month)


def supports_funding(channel):
    return bool((by_id(channel) or {}).get('provides_cash'))


def _funding_source_supported(row,assets):
    source=row['source']
    cid=source.get('channel')
    if source.get('kind')!='channel' or not supports_funding(cid):
        return False
    if account_sources.instance_key(source) not in {account_sources.instance_key(a) for a in assets}:
        return False
    return True


def community_accounts(root, month=None):
    """Verified account statements usable for wallet settlement, including card liabilities."""
    from core.community_statements import BINDING_FILE, bindings
    if root is None or not (Path(root) / BINDING_FILE).is_file():
        return {}
    selected = bindings(root, month or date.today().strftime('%Y-%m'))
    return {item['account_id']: item for item in selected
            if supports_funding(item['provider']) or item.get('product') == 'credit_card'}


def _funding_balance(row, account, binding, declared):
    """A card can settle a wallet payment without becoming a cash asset."""
    if not binding:
        from core.report_model import BS_CASH_L1
        return declared.get(account, {}).get("cn_l1") in BS_CASH_L1
    from core.domain.statement_accounts import resolve
    return (binding['account'] == account and resolve(row, declared, binding.get('product', 'deposit'),
            binding['currency']) == (account, binding['currency']))


def funding_account(root, account_id, *, sub=None,rows=None,historical=False,currencies,month=None):
    if not account_id:
        if sub:
            raise WalletError('请先选择出资账户，再选择该账户的余额', 'funding_account_id')
        return None
    rows = account_identity.generate(root) if rows is None else rows
    row = next((r for r in rows if r['id'] == account_id), None)
    if not row or (not historical and row['status'] != 'active'):
        raise WalletError('资金账户已停用或不存在，请重新选择', 'funding_account_id')
    binding = (community_accounts(root, month).get(account_id)
               if row['source'].get('kind') == 'manual' else None)
    if not binding and (row['source'].get('kind')!='channel' or not supports_funding(row['source'].get('channel'))):
        raise WalletError('这个账户还没有可用于核对的独立资金流水通道，请选择支持的资金来源', 'funding_account_id')
    if not binding and not historical and not _funding_source_supported(row,account_sources.valid_assets(root)):
        raise WalletError('当前来源配置还不能唯一核实这个资金账户，请核对配置或将出资信息留待补充', 'funding_account_id')
    declared = {r['account']:r for r in list_accounts(root)}
    fiat=set(currencies(root))
    candidates = [a for a in row['beancount_accounts']
                  if _funding_balance(row, a, binding, declared)
                  and (historical or not declared[a]['closed'])
                  and fiat.intersection([binding['currency']] if binding else declared[a]['currencies'] or fiat)
                  and sum(a in r['beancount_accounts'] for r in rows)==1]
    choices=[dict(account=a,name=declared[a].get('cn_l2') or declared[a].get('cn_l1') or '未命名余额')
             for a in candidates]
    if sub:
        if sub not in candidates:
            raise WalletError('所选余额不属于这个账户或已停用，请重新选择', 'funding_sub_account',options=choices)
        return sub
    if len(candidates)>1:
        raise WalletError('这个账户有多个余额，请明确选择本次出资的余额', 'funding_sub_account',
                          options=choices)
    if not candidates:
        raise WalletError('请选择一个能够明确出资的银行卡或钱包余额账户', 'funding_account_id')
    return candidates[0]


def funding_choices(root, *, currencies):
    """The same supported, active settlement targets accepted by funding_account."""
    fiat=list(currencies(root))
    declared={r['account']:r for r in list_accounts(root)}
    rows=account_identity.generate(root)
    from collections import Counter
    owners=Counter(a for r in rows for a in r['beancount_accounts'])
    assets=account_sources.valid_assets(root)
    choices=[]
    community = community_accounts(root)
    for row in rows:
        source=row['source']
        binding = community.get(row['id'])
        if row['status']!='active' or (not binding and not _funding_source_supported(row,assets)):
            continue
        subs=[]
        for account in row['beancount_accounts']:
            dec=declared.get(account)
            if not dec or dec['closed'] or not _funding_balance(row, account, binding, declared):
                continue
            if owners[account]!=1:
                continue
            allowed=[binding['currency']] if binding else dec['currencies'] or fiat
            currencies=[c for c in fiat if c in allowed]
            if currencies:
                subs.append(dict(account=account,name=dec.get('cn_l2') or dec['cn_l1'],currencies=currencies))
        if subs:
            provider = binding['provider'] if binding else source['channel']
            choices.append(dict(account_id=row['id'],name=row['name'],channel=provider,sub_accounts=subs))
    return choices


def resolve(root, account_id=None, channel=None, slot=None, *, active=True):
    """Account id is authoritative; legacy selection must have one candidate."""
    assert_ready(root)
    rows = account_identity.generate(root)
    idx = account_identity.index_by_instance(rows)
    pairs = [(a, idx.get(account_sources.instance_key(a))) for a in account_sources.valid_assets(root)]
    if account_id:
        selected = [(a,r) for a,r in pairs if r and r['id']==account_id]
        if not selected:
            raise WalletError('找不到所选账户，请刷新后重试', 'account_id')
        a, row = selected[0]
        if (channel and a['channel']!=channel) or (slot is not None and a.get('slot')!=slot):
            raise WalletError('账户与账单来源不一致，请重新选择', 'account_id')
    else:
        selected = [(a,r) for a,r in pairs
                    if a['channel']==channel and (slot is None or a.get('slot')==slot)
                    and r and (not active or r['status']=='active')]
        if len(selected)!=1:
            options=[dict(account_id=r['id'],channel=a['channel'],label=r['name']) for a,r in selected]
            raise WalletError('请选择这份账单属于哪个账户', 'account_id', options=options)
        a, row = selected[0]
    if active and row['status']!='active':
        raise WalletError('这个账户已停用，不能接收新账单', 'account_id')
    return a, row


def file_account(root,name,*,assets=None,rows=None):
    """Resolve only declared stable names; legacy main/alt aliases stay intact."""
    assets=list(account_sources.valid_assets(root) if assets is None else assets)
    rows=account_identity.generate(root) if rows is None else rows
    known={account_sources.instance_key(a) for a in assets}
    assets.extend({**r['source'],'label':r['name']} for r in rows
                  if r['source'].get('channel') in MULTIPLE_WALLETS
                  and account_sources.instance_key(r['source']) not in known)
    idx=account_identity.index_by_instance(rows)
    parsed=wallet_filename(name)
    if parsed:
        a=next((a for a in assets if account_sources.is_wallet_instance(a)
                and a['account_id']==parsed['account_id'] and a['channel']==parsed['channel']),None)
        known=any(r['id']==parsed['account_id'] and account_sources.is_wallet_instance(r['source'])
                  and r['source']['channel']==parsed['channel'] for r in rows)
        return parsed['account_id'] if a or known else None
    month=filename_month(name)
    if not month:
        return None
    matches=[]
    for asset in assets:
        if asset.get('channel') not in MULTIPLE_WALLETS or account_sources.is_wallet_instance(asset):
            continue
        c=by_id(asset['channel'])
        target=target_name(c,month,asset.get('slot'))
        if name.lower() in (target.lower(),target.rsplit('.',1)[0].lower()+'.csv'):
            row=idx.get(account_sources.instance_key(asset))
            if row:
                matches.append(row['id'])
    return matches[0] if len(matches)==1 else None
