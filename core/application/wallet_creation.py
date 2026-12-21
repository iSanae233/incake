"""Formal wallet creation using an explicitly bound root lock and transaction."""
from datetime import date
import hashlib
import json

from core import accounts_registry as registry
from core.account_identity import clean_note
from core.application import account_setup as setup
from core.application import account_booking as booking
from core.contracts.errors import WalletError
from core.wallet_catalogue import funding_account


def _fingerprint(body):
    # Retry conditions and keys are not business identity. Omitted date must
    # stay omitted so a midnight retry replays the first successful date.
    payload={k:v for k,v in body.items() if k not in ('revision','idempotency_key')}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def create(files, body, *, lock, active_run, supported_channels, channel_name, queries, write_block, read_setup, write_setup, secret_configured):
    root = files.root
    allowed={'channel','label','note','opened_on','revision','idempotency_key','funding_account_id','funding_sub_account'}
    if not isinstance(body,dict) or set(body)-allowed:
        raise WalletError('添加账户的信息不完整或格式不正确', 'channel')
    try:
        note = clean_note(body.get('note', ''))
    except registry.RegistryError as e:
        raise WalletError(str(e), e.field) from None
    key=body.get('idempotency_key')
    if not isinstance(key,str) or not 1<=len(key)<=200:
        raise WalletError('请重新发起添加账户', 'idempotency_key')
    fingerprint=_fingerprint(body)
    with lock(root):
        files.recover()
        outcomes=files.outcomes()
        if key in outcomes:
            previous=outcomes[key]
            if previous.get('root_scope')!=str(root.resolve()):
                raise WalletError('这次添加不属于当前账本，请刷新后重试', 'revision',409)
            if previous['fingerprint']!=fingerprint:
                raise WalletError('这次添加的信息已改变，请重新发起', 'idempotency_key',409)
            return previous['response'],False
        if body.get('revision')!=files.revision(root):
            raise WalletError('账户列表已有变化，请刷新后重试', 'revision',409)
        expected_revision=body['revision']
        active=active_run(root)
        if active and active.get('stage') in ('apply','all','close','book'):
            raise WalletError('正在入账或出报表，请等任务结束后再添加账户', 'channel',409)
        cid=body.get('channel')
        if cid not in supported_channels:
            raise WalletError('这个来源暂不支持添加独立账户', 'channel')
        if setup._legacy_secret_pairs(setup.valid_raw_assets(root, read_setup=read_setup)):
            raise WalletError('请先在账户补充信息中安全保存原有密码，再添加账户；本次没有复制或更改旧密码', 'channel')
        opened=body.get('opened_on') or date.today().isoformat()
        try:
            when=date.fromisoformat(opened)
            if when.isoformat()!=opened or when>date.today():
                raise ValueError()
        except (ValueError,TypeError):
            raise WalletError('请选择有效的账户启用日期', 'opened_on') from None
        label=body.get('label')
        if label is not None and not isinstance(label,str):
            raise WalletError('请填写有效的账户名称', 'label')
        if label and label.strip():
            try:
                label=registry._clean_name(label)
            except registry.RegistryError as e:
                raise WalletError(str(e),'label') from None
        if cid!='alipayhk' and (body.get('funding_account_id') or body.get('funding_sub_account')):
            raise WalletError('这个来源不需要指定出资账户', 'funding_account_id')
        funding_account(root,body.get('funding_account_id'),sub=body.get('funding_sub_account'),
                        currencies=queries.report_files.policy_files.currencies)
        if not booking.can_write(root,'accounts'):
            raise WalletError('科目表由手工维护，不能安全自动添加账户；请先整理登记方式', 'channel')
        doc=registry.generate_doc(root)
        minter=registry._Minter(doc['accounts'],doc['next_id'])
        rid=minter.mint()
        ordinal=1+sum(r['source'].get('channel')==cid for r in doc['accounts'])
        raw=dict(channel=cid,account_id=rid,instance_version=2,
                 label=(label or '').strip() or channel_name(cid)+' '+str(ordinal))
        if cid=='alipayhk':
            raw['funding_account_id']=body.get('funding_account_id') or None
            raw['funding_sub_account']=body.get('funding_sub_account') or None
        asset=setup._validate(raw)
        decls=setup.account_decls_for([asset],opened)
        plan=booking.plan_template_accounts(root,decls)
        if plan['skipped']:
            raise WalletError('账户身份与已有科目冲突，请刷新后重试', 'account_id',409)
        with files.stage() as stage:
            staged_assets=[*setup.valid_raw_assets(root, read_setup=read_setup),asset]
            write_setup(stage,{'version':1,'assets':staged_assets})
            accounts=booking.ensure_template_accounts(stage,None,plan=plan, queries=queries, write_block=write_block)
            if accounts['mode']=='snippet':
                raise WalletError('科目表不能安全自动写入，本次没有添加账户', 'channel')
            seeded=doc['accounts']+[dict(id=rid,name=asset['label'],type='cash',currency='HKD' if cid=='alipayhk' else 'CNY',
                status='active',beancount_accounts=setup.asset_accounts(asset),
                source=dict(kind='channel',**{k:asset[k] for k in ('channel','account_id','instance_version')},slot=None,tail=None),renamed=False)]
            if note:
                seeded[-1]['note'] = note
            generated=registry.generate_doc(stage,rows=seeded,next_id=minter.n)
            registry.save(stage,generated['accounts'],generated['next_id'])
            targets=files.collect(stage)
            accounts['path']='accounts.bean'
            response=dict(asset={**setup.instance_view(asset,root,secret_configured=secret_configured),'display_name':asset['label']},
                          accounts=accounts,revision=files.revision(stage),created=True)
        files.commit(expected_revision, key, fingerprint, outcomes, targets, response)
        return response,True
