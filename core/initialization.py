""



from copy import deepcopy
from datetime import date,timedelta
from decimal import Decimal,InvalidOperation
from pathlib import Path
import base64
import hashlib
import json
import os
import re
import shutil
import uuid

import yaml
from core.journal import loader
from config import channels,policy
from core import account_dates, account_identity, accounts_registry, blocks, wallet_catalogue, workspaces
from core.domain import merchant_rules, policy_catalog
from core.domain.workspace_names import clean_name as clean_workspace_name
from core.policy_disclosures import policy_value_text
from core.application import account_setup as setup
from core.application import account_booking as booking
from core.application import managed_accounts
from core.composition.policy_commands import freeze_genesis, publication as policy_publication

STATE='onboarding/state.json'
AMOUNT=re.compile(r'-?(?:0|[1-9][0-9]{0,14})(?:\.[0-9]{1,8})?\Z')
EXEC_ID=re.compile(r'init-[0-9a-f]{32}\Z')


from core.contracts.errors import InitializationError, WalletError
from core.adapters.setup_document import load as read_setup, write as write_setup
from core.adapters.root_lock import locked_workspace
from core.composition.booking_files import write_account_block
from core.adapters.wallet_create_transaction import revision as wallet_revision
from core.adapters import json_files, measurement_files
from core.adapters.initialization_state import ACTIVE, COMPLETE, first_month, owner, read_record as _read, record_path as _path, require, workspace_key
from core.application.initialization_draft import ID, structure as structure_draft
from core.contracts.legacy_hash import correction_digest
from core.contracts.month_files import MEASUREMENT_OUTPUTS


def _hash(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _files(root):
    root=Path(root)
    if not (root/'main.bean').is_file():return {}
    return {p.relative_to(root).as_posix():_hash(p) for p in root.rglob('*') if p.is_file()
            and p.relative_to(root).parts[0] not in ('onboarding','runs','corrections')
            and '__pycache__' not in p.parts and not p.name.endswith('.part')}


def _workspace(root,wid='main',demo=False):
    if demo:return dict(id=wid,name='演示账本')
    resolved=Path(root).resolve()
    row=next((row for row in workspaces.ledgers() if Path(row['root']).resolve()==resolved),None)
    return dict(id=wid,name=(row or {}).get('name') or '我的账本')


def _has_content(root):
    root=Path(root)
    # Raw legacy selections can contain old string entries. They are existing
    # user material, even when modern instance expansion cannot interpret them.
    # Keep such roots read-only/legacy rather than offering destructive setup.
    if setup.assets(root) or booking.list_accounts(root):return True
    try:
        if booking.genesis_state(root,policy_files=policy_publication.policy_files).get('frozen'):return True
    except (ValueError,OSError):return True
    for path in (root/'ledger').glob('**/*.bean'):
        text=path.read_text(encoding='utf-8')
        if any(line and line[0].isdigit() for line in text.splitlines()):return True
    path=root/'opening.bean'
    return path.exists() and any(line and line[0].isdigit() for line in path.read_text(encoding='utf-8').splitlines())


def _continuation(root):
    """Only generated source-only roots can continue without re-minting identities."""
    root=Path(root);assets=setup.valid_raw_assets(root, read_setup=read_setup)
    if not assets or len(assets)!=len(setup.raw_assets(root, read_setup=read_setup)) or _read(root,COMPLETE):return None
    try:
        changes=policy.load_changes(root/'config/policy-changes.yaml')
        if changes.get('genesis') or changes.get('amendments'):return None
        if not booking.can_write(root,'accounts') or not booking.can_write(root,'opening'):return None
        if setup._legacy_secret_pairs(assets):return None
        if (root/'imports').is_dir() and any(path.is_file() for path in (root/'imports').rglob('*')):return None
        from core.journal.parser import parser
        from core.journal.core import data
        for path in (root/'ledger').glob('**/*.bean'):
            parsed,parse_errors,_=parser.parse_file(str(path))
            if parse_errors or any(isinstance(e,(data.Transaction,data.Balance,data.Pad)) for e in parsed):return None
        if (root/'reports').is_dir() and any(path.is_file() for path in (root/'reports').rglob('*')):return None
        if (root/'archives').is_dir() and any(path.is_file() for path in (root/'archives').rglob('*')):return None
        from core.journal.core import data
        es,errors,_=loader.load_file(str(root/'main.bean'))
        if errors or any(isinstance(e,(data.Transaction,data.Balance,data.Pad)) for e in es):return None
        declared=booking.list_accounts(root)
        expected={account for asset in assets for account in setup.asset_accounts(asset)}
        if {row['account'] for row in declared}!=expected or any(row['closed'] for row in declared):return None
        if any(e.account not in booking.block_accounts(root) for e in es if isinstance(e,data.Open)):return None
        permitted_meta={'filename','lineno','cn_l1','cn_l2','technical_open'}
        if any(set((e.meta or {}).keys())-permitted_meta for e in es if isinstance(e,data.Open)):return None
        reg=account_identity.generate(root);index=account_identity.index_by_instance(reg)
        rows=[];mapping={};sources={}
        existing_funding={ref:value for ref,value in _existing_fundings(root)[1].items()}
        by_account={row['account']:row for row in declared}
        for asset in assets:
            identity=index.get(setup.instance_key(asset))
            if not identity or identity['status']!='active':return None
            draft_id='old-'+correction_digest([workspace_key(root),identity['id']])[:24]
            provider=channels.by_id(asset['channel'])
            keys={need['key'] for need in provider.get('needs',[]) if not need.get('secret')}
            if channels.slots(provider):keys.add('slot')
            params={key:str(asset[key]) for key in keys if asset.get(key) is not None}
            primary=by_account.get(setup.asset_accounts(asset)[0]);opened=primary['date'] if primary and not primary.get('technical_open') else None
            funding=None
            if asset.get('funding_account_id'):
                sub=wallet_catalogue.funding_account(root,asset['funding_account_id'],sub=asset.get('funding_sub_account'),
                                                     currencies=policy_publication.policy_files.currencies)
                funding=next((ref for ref,value in existing_funding.items() if value['account_id']==asset['funding_account_id'] and value['sub_account']==sub),None)
                if not funding:return None
            rows.append(dict(draft_id=draft_id,channel=asset['channel'],label=identity['name'],params=params,opened_on=opened,funding_ref=funding))
            mapping[draft_id]=identity['id'];sources[draft_id]=deepcopy(asset)
        return dict(accounts=rows,mapping=mapping,assets=sources)
    except (ValueError,OSError,KeyError,accounts_registry.RegistryError,WalletError):return None


def _policy_source(root):
    path = Path(root) / 'config/policy.yaml'
    return path if path.exists() else workspaces.POLICY_TEMPLATE


def _defaults(root, workspace, pol):
    base = policy.functional_currency(pol)
    threshold = policy.capitalize_min(pol).get(base)
    settings = {
        field: policy_catalog.value_at(key, pol)
        for field, key in policy_catalog.INITIALIZATION_FIELDS.items()
        if field != 'capitalize_min'
    }
    settings['capitalize_min'] = format(threshold, 'f') if threshold is not None else ''
    continuation = _continuation(root)
    return dict(ledger_name=workspace['name'], functional_currency=base, start_month=date.today().isoformat()[:7],
                accounts=deepcopy(continuation['accounts']) if continuation else [],
                policy=settings, opening_balances=[], managed_accounts=[])


def _limits(root, pol, controls):
    editable = not _continuation(root) and not _read(root, COMPLETE)
    return dict(functional_currency=policy.functional_currency(pol), currencies=policy.currencies(pol),
                functional_currency_editable=editable,
                capitalize_min={c: format(v, 'f') for c,v in policy.capitalize_min(pol).items()},
                managed_products=list(managed_accounts.PRODUCTS), institutions=managed_accounts.institutions(),
                supported_policy_keys=list(policy_catalog.INITIALIZATION_FIELDS),
                policy_options={row['field']: [option['value'] for option in row['options']]
                                for row in controls if 'options' in row},
                amount_integer_digits=15, amount_fraction_digits=8,
                accounts_editable=editable)


def _policy_overview(pol, controls):
    ordinary_settings = ('fixed_assets.method', 'fixed_assets.life_months',
                         'fixed_assets.residual_rate', 'fair_value.cost_method')
    return dict(
        editable=controls,
        carried_settings=[
            dict(key=key, label=policy_catalog.SETTINGS[key].label,
                 display_value=policy_value_text(key, policy_catalog.value_at(key, pol)))
            for key in ordinary_settings
        ],
        other_capitalize_min=[
            dict(currency=currency, amount=format(amount, 'f'))
            for currency, amount in policy.capitalize_min(pol).items()
            if currency != policy.functional_currency(pol)
        ],
    )


def _source_parameters(channel):
    provider=channels.by_id(channel)
    allowed={need['key'] for need in (provider or {}).get('needs',[]) if not need.get('secret')}
    if provider and channels.slots(provider):
        allowed.add('slot')
    return allowed


def _structure(value):
    return structure_draft(value, source_parameters=_source_parameters)


def _asset(account,index,root=None):
    continuation=_continuation(root) if root is not None else None
    if continuation and account['draft_id'] in continuation['assets']:
        return deepcopy(continuation['assets'][account['draft_id']])
    raw=dict(channel=account['channel'],label=account['label'],**account['params'])
    if account['channel'] in channels.MULTIPLE_WALLETS:
        raw.update(instance_version=2,account_id='acct-'+str(index+1).zfill(4))
    return setup._validate(raw)


def _options(root,draft,*,existing=True):
    from core.report_model import BS_CASH_L1
    options=[];targets={};virtual_assets={}
    for index,account in enumerate(draft['accounts']):
        rows=[]
        try:
            asset=_asset(account,index,root)
            virtual_assets[account['draft_id']]=asset
            for ordinal,(tpl,fmt) in enumerate(setup._tpl_rows(asset)):
                if tpl.get('cn_l1') not in BS_CASH_L1:continue
                key='bt-'+correction_digest([account['draft_id'],account['channel'],account['params'],ordinal])[:20]
                label=tpl['cn_l2'].format(**fmt)
                ccys=list(tpl.get('ccys') or [tpl['ccy']])
                rows.append(dict(key=key,label=label,currencies=ccys))
                targets[(account['draft_id'],key)]=dict(index=index,ordinal=ordinal,currencies=ccys)
        except (setup.SetupError,KeyError,ValueError):pass
        options.append(dict(draft_id=account['draft_id'],label=account['label'] or account['channel'],balance_targets=rows))
    funding={};choices=[]
    for option,account in zip(options,draft['accounts']):
        if not wallet_catalogue.supports_funding(account['channel']):continue
        asset=virtual_assets.get(account['draft_id'])
        if not asset or not wallet_catalogue._funding_source_supported(dict(source=dict(kind='channel',**asset)),list(virtual_assets.values())):continue
        for target in option['balance_targets']:
            ref='fr-'+correction_digest([workspace_key(root),'draft',account['draft_id'],target['key']])[:24]
            funding[ref]=dict(scope='draft',draft_id=account['draft_id'],target_key=target['key'])
            choices.append(dict(ref=ref,label=target['label'],scope='draft',channel=account['channel']))
    prior_choices,prior_map=_existing_fundings(root) if existing else ([],{})
    choices.extend(prior_choices);funding.update(prior_map)
    for option,account in zip(options,draft['accounts']):
        option.update(funding_required=False,funding_targets=deepcopy(choices) if account['channel']=='alipayhk' else [])
    return options,targets,funding


def _existing_fundings(root):
    choices=[];funding={}
    for source in wallet_catalogue.funding_choices(root,currencies=policy_publication.policy_files.currencies):
        for sub in source['sub_accounts']:
            ref='fr-'+correction_digest([workspace_key(root),'existing',source['account_id'],sub['account']])[:24]
            funding[ref]=dict(scope='existing',account_id=source['account_id'],sub_account=sub['account'])
            name, sub_name = source['name'], sub['name']
            label = sub_name if sub_name == name or sub_name.startswith(name + ' ') else f'{name}（分户 {sub_name}）'
            choices.append(dict(ref=ref,label=label,scope='existing',channel=source['channel']))
    return choices,funding


CONTINUATION_ACCOUNTS_READONLY = '已有账户在本次接续中只读，请重新读取并核对现有账户。'


def _same_continuation_accounts(draft, continuation):
    def normalized(rows):
        return [{**row, 'opened_on': row.get('opened_on'), 'funding_ref': row.get('funding_ref')} for row in rows]

    return normalized(draft['accounts']) == normalized(continuation['accounts'])


def _issues(root,draft,limits,*,existing=True):
    issues=[]
    def issue(field,detail,code='incomplete'):issues.append(dict(field=field,code=code,detail=detail))
    try:clean_workspace_name(draft['ledger_name'])
    except workspaces.WorkspaceError as error:issue('ledger_name',str(error))
    try:
        first=date.fromisoformat(draft['start_month']+'-01')
        if first.isoformat()[:7]!=draft['start_month'] or first.isoformat()[:7]>date.today().isoformat()[:7]:raise ValueError()
        first-timedelta(days=1)
    except (ValueError,TypeError,OverflowError):issue('start_month','请选择有效且不晚于当前月份的开始月份。')
    continuation = _continuation(root)
    if continuation and not _same_continuation_accounts(draft, continuation):
        issue('accounts', CONTINUATION_ACCOUNTS_READONLY, 'existing_accounts_readonly')
    for index, account in enumerate(draft.get('managed_accounts', ())):
        if continuation:
            issue('managed_accounts', CONTINUATION_ACCOUNTS_READONLY, 'existing_accounts_readonly')
            break
        try:
            managed_accounts.validate(account, booking._settlement_units(limits['currencies']), draft['start_month'])
        except WalletError as error:
            issue(f'managed_accounts.{index}.{error.field}', str(error), 'invalid')
    known={};seen=set()
    for index,account in enumerate(draft['accounts']):
        stem=f'accounts.{index}'
        if not ID.fullmatch(account['draft_id']) or account['draft_id'] in known:issue(stem+'.draft_id','账户草稿身份有误或重复。','invalid')
        known[account['draft_id']]=account
        try:accounts_registry._clean_name(account['label'])
        except accounts_registry.RegistryError as error:issue(stem+'.label',str(error))
        try:
            asset=_asset(account,index,root)
            if not continuation and account['channel'] in channels.MULTIPLE_WALLETS and account['params'].get('slot'):
                issue(stem+'.params.slot','独立钱包不使用旧主号、小号身份。','invalid')
            if account['channel'] not in channels.MULTIPLE_WALLETS:
                key=setup.selection_key(asset)
                if key in seen:
                    detail = ('这个来源在这本账中只能添加一个账户。' if key[1:] == (None, None)
                              else '这个账户已添加，请核对尾号或移除重复的账户。')
                    issue(stem+'.channel', detail, 'duplicate')
                seen.add(key)
        except setup.SetupError as error:issue(stem+'.'+('params.'+error.field if error.field not in ('channel','label') else error.field),str(error),'invalid')
        opened=account.get('opened_on')
        if opened:
            try:
                when=date.fromisoformat(opened)
                if when.isoformat()!=opened or when>date.today() or opened==account_dates.TECHNICAL_OPEN:raise ValueError()
            except (ValueError,TypeError):issue(stem+'.opened_on','请填写真实有效的启用日期，未知则留空。','invalid')
    options,targets,funding=_options(root,draft,existing=existing)
    for index,account in enumerate(draft['accounts']):
        ref=account.get('funding_ref')
        if ref:
            if account['channel']!='alipayhk':issue(f'accounts.{index}.funding_ref','这个来源不需要指定出资账户。','invalid')
            elif ref not in {choice['ref'] for choice in options[index]['funding_targets']}:
                issue(f'accounts.{index}.funding_ref','原资金账户已不可用，请重新选择，或清空后稍后设置。','stale')
    settings=draft['policy']
    for key, choices in limits['policy_options'].items():
        if settings[key] not in choices:issue('policy.'+key,'请选择已经支持的设置。','invalid')
    base = draft.get('functional_currency', limits['functional_currency'])
    if base not in limits['currencies'] or not limits['functional_currency_editable'] and base != limits['functional_currency']:
        issue('functional_currency', '请选择可用的记账本位币。', 'invalid')
    if (settings['fixed_assets_treatment'] != 'expense' or settings['capitalize_min']) and not policy_catalog.valid_threshold_amount(settings['capitalize_min']):
        issue('policy.capitalize_min', '请填写非负金额。', 'invalid')
    used=set()
    for index,row in enumerate(draft['opening_balances']):
        stem=f'opening_balances.{index}';target=targets.get((row['draft_id'],row['target_key']))
        if target is None:issue(stem+'.target_key','账户或余额项目已变化，请重新选择。','stale')
        elif row['currency'] not in target['currencies'] or row['currency'] not in limits['currencies']:issue(stem+'.currency','请选择该项目允许的法币。','invalid')
        identity=(row['draft_id'],row['target_key'],row['currency'])
        if identity in used:issue(stem+'.target_key','同一币种余额重复填写。','duplicate')
        used.add(identity)
        if not AMOUNT.fullmatch(row['amount']):issue(stem+'.amount','请输入数字金额，例如 120.50。暂时不知道余额可以留空。','invalid')
        else:
            from core.number_codec import num
            number=Decimal(row['amount']);expected=round(number,2)
            if Decimal(str(num(number)))!=expected or len(expected.normalize().as_tuple().digits)>15:
                issue(stem+'.amount','当前报表不能准确保留这笔金额的分位，原输入已保留。','report_precision_unsupported')
        if target and draft['start_month'] and known.get(row['draft_id'],{}).get('opened_on'):
            try:
                if date.fromisoformat(known[row['draft_id']]['opened_on'])>date.fromisoformat(draft['start_month']+'-01')-timedelta(days=1):
                    issue(stem+'.draft_id','期初余额日期早于该账户已提供的实际启用日，请核对资料。','account_not_open')
            except ValueError:pass
    return issues



def snapshot(root,wid='main',demo=False,*,ignore_active=False, for_accounts=False, queries):
    root=Path(root)
    state=_read(root,STATE,{}) if not demo else {}
    active=_read(root,ACTIVE) if not demo and not ignore_active else None
    complete=_read(root,COMPLETE) if not demo else None
    draft=state.get('draft')
    mode='demo' if demo else 'own';status='not_started';actions=['save'];required=True
    execution=None;next_action=dict(kind='resume_setup')
    if demo:status='ready';required=False;actions=[];next_action=dict(kind='settings')
    elif active:
        status='recovery_required';actions=['recover'];execution=dict(id=active['id'],state=active.get('phase','publishing'));next_action=dict(kind='recover')
    elif complete:
        status='ready';required=False;actions=[];execution=dict(id=complete['execution_id'],state='completed')
    elif _has_content(root) and not _continuation(root):
        mode='legacy';status='ready';required=False;actions=[]
    elif draft:
        status='draft'
    if for_accounts and not required:
        return dict(mode=mode,status=status,required=False,next_action=None)
    if status == 'ready' and not demo:
        from core.application import month_status as month_state
        month=month_state.current_month(root, queries=queries)
        if complete:
            month=month or complete['start_month']
        next_action=dict(kind='month',month=month) if month else dict(kind='settings')
    workspace = _workspace(root, wid, demo)
    pol = policy.load(_policy_source(root))
    controls = policy_catalog.initialization_controls(pol)
    defaults = _defaults(root, workspace, pol)
    limits = _limits(root, pol, controls)
    issues = _issues(root, draft, limits) if draft and not active and not complete else []
    if status == 'draft' and not issues:
        actions.append('confirm')
    revision=correction_digest(dict(root=workspace_key(root),draft=draft,active=active,complete=complete,
        files=_files(root) if mode=='own' and not complete and not active else None,workspace=workspace))
    display_draft=draft or defaults
    options,_,_=_options(root,display_draft) if not active and not complete else (state.get('account_options',[]),{},{})
    view = dict(mode=mode,status=status,required=required,revision=revision,draft=deepcopy(draft),defaults=defaults,limits=limits,
        account_options=options,issues=issues,allowed_actions=actions,execution=execution,next_action=next_action)
    if required:
        view['policy_overview'] = _policy_overview(pol, controls)
        if not active:
            from config import rules
            view['starter_rules'] = merchant_rules.starter_overview(
                rules.load_rules(path=rules.rules_path(root), fresh=True))
    return view


def save(root,body,wid='main',demo=False,*,queries,lock=locked_workspace):
    if not isinstance(body,dict) or set(body)!={'revision','draft'}:raise InitializationError('请提交草稿与当前版本。','draft')
    draft=_structure(body['draft'])
    with lock(root):
        from core.composition.publication import guard
        require = guard.require
        require(root,write=True)
        current=snapshot(root,wid,demo, queries=queries)
        if current['mode']=='demo':raise InitializationError('演示账本不进行真实建账。',code='demo_readonly',status=403)
        if not (Path(root)/'main.bean').is_file():raise InitializationError('请先从桌面或账本管理创建空账本。',code='workspace_missing',status=409)
        if body['revision']!=current['revision']:raise InitializationError('建账资料已有变化，请重新读取。','revision','conflict',409,current=current)
        if 'save' not in current['allowed_actions']:raise InitializationError('这本账已有资料或尚待恢复，不能覆盖初始化。',code='already_initialized',status=409)
        locked=_continuation(root)
        if locked and not _same_continuation_accounts(draft, locked):
            raise InitializationError(CONTINUATION_ACCOUNTS_READONLY, 'accounts', 'existing_accounts_readonly', 409)
        previous = {row['draft_id']: row.get('statement_format')
                    for row in (current.get('draft') or {}).get('managed_accounts', ())}
        for index, row in enumerate(draft.get('managed_accounts', ())):
            choice = row.get('statement_format')
            if choice is None or choice == previous.get(row['draft_id']):
                continue
            try:
                managed_accounts.verify_selection(choice, row['product'])
            except WalletError as exc:
                raise InitializationError(str(exc), f'managed_accounts.{index}.statement_format',
                                          'invalid', exc.status) from None
        options,_,_=_options(root,draft)
        json_files.atomic_json(Path(root)/STATE,dict(version=1,root=workspace_key(root),draft=draft,account_options=options,updated_at=json_files.stamp()))
        return dict(initialization=snapshot(root,wid,demo, queries=queries))


def active_recovery_setup(root, wid, demo, *, queries):
    if not _read(root, ACTIVE):
        return None
    return recovery_setup(root, snapshot(root, wid, demo, queries=queries))


def recovery_setup(root,state):
    active=_read(root,ACTIVE,{})
    previous=active.get('before_setup') or {}
    return dict(revision=previous.get('revision','unavailable'),assets=previous.get('assets',[]),funding_accounts=previous.get('funding_accounts',[]),accounts=previous.get('accounts',[]),configured=False,
                credentials=previous.get('credentials',{}),genesis=previous.get('genesis',dict(frozen=False)),initialization=state)


def _row(root):
    return next((deepcopy(row) for row in workspaces.ledgers() if Path(row['root']).resolve()==Path(root).resolve()),None)


def _mapping(stage,draft,origin,*,create_wallet, queries, write_block):
    continuation=_continuation(origin)
    if continuation:
        account_identity.ensure(stage)
        return continuation['mapping'],continuation['assets']
    result={};assets={};sources=[]
    normal=[(i,a) for i,a in enumerate(draft['accounts']) if a['channel'] not in channels.MULTIPLE_WALLETS]
    for i,a in normal:sources.append(setup._validate(dict(channel=a['channel'],label=a['label'],**a['params'])))
    if sources:
        from core.composition.credential_operations import add_need_secrets
        setup.save(stage,sources, read_setup=read_setup, write_setup=write_setup, add_secrets=add_need_secrets,
                   currencies=policy_publication.policy_files.currencies)
        for (i,a),source in zip(normal,sources):
            booking.ensure_template_accounts(stage,setup.account_decls_for([source],a.get('opened_on') or account_dates.TECHNICAL_OPEN), queries=queries, write_block=write_block)
            assets[a['draft_id']]=source
    idx=account_identity.index_by_instance(account_identity.ensure(stage))
    for i,a in normal:result[a['draft_id']]=idx[setup.instance_key(assets[a['draft_id']])]['id']
    _,_,funding=_options(origin,draft,existing=False)
    wallets=sorted((a for a in draft['accounts'] if a['channel'] in channels.MULTIPLE_WALLETS),key=lambda a:a['channel']=='alipayhk')
    for a in wallets:
        request=dict(channel=a['channel'],label=a['label'],opened_on=a.get('opened_on') or account_dates.TECHNICAL_OPEN,
                     revision=wallet_revision(stage),idempotency_key='initial-'+a['draft_id'])
        if a.get('funding_ref'):
            target=funding.get(a['funding_ref'])
            if target is None:raise InitializationError('出资项目已变化，请重新选择。','accounts.funding_ref','conflict',409)
            if target['scope']=='draft':
                _,balance_targets,_=_options(origin,draft,existing=False)
                definition=balance_targets[(target['draft_id'],target['target_key'])]
                source=assets[target['draft_id']]
                tpl,fmt=setup._tpl_rows(source)[definition['ordinal']]
                request.update(funding_account_id=result[target['draft_id']],funding_sub_account=tpl['path'].format(**fmt))
            else:request.update(funding_account_id=target['account_id'],funding_sub_account=target['sub_account'])
        response,_=create_wallet(stage,request)
        rid=response['asset']['account_id'];result[a['draft_id']]=rid
        assets[a['draft_id']]=next(asset for asset in setup.valid_assets(stage) if asset.get('account_id')==rid)
    return result,assets


def _build(root,stage,draft,execution_id,*,create_wallet, queries, write_block):
    from config import account_defaults
    from core import accounting_version
    workspaces.scaffold(stage,draft['ledger_name'],policy_template=_policy_source(root),seed_rules=False)
    for rel in ('main.bean','accounts.bean','opening.bean','prices.bean','config/setup.yaml','config/accounts-registry.yaml','config/rules.yaml','config/durables.yaml','config/accounting-engine.yaml'):
        source=Path(root)/rel
        if source.is_file():
            target=stage/rel;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)
    pol=policy_publication.policy_files.optional_projection(stage)
    base = draft.get('functional_currency', policy.functional_currency(pol))
    pol['functional_currency'] = base
    first = date.fromisoformat(draft["start_month"] + "-01")
    pol = policy.initial_policy(pol, draft["start_month"], draft["policy"])
    policy.validate(pol)
    (stage/'config/policy.yaml').write_text(yaml.safe_dump(pol,allow_unicode=True,sort_keys=False),encoding='utf-8')
    main=(stage/'main.bean').read_text(encoding='utf-8')
    if links := measurement_files.initialize_outputs(root, stage):
        main += ('\n' if not main.endswith('\n') else '') + links
    main=re.sub(r'^option "title".*$',lambda _:'option "title" '+json.dumps('incake · '+draft['ledger_name'],ensure_ascii=False),main,flags=re.M)
    main = re.sub(r'^option "operating_currency".*\n', '', main, flags=re.M)
    main = f'option "operating_currency" "{base}"\n' + main
    (stage/'main.bean').write_text(main,encoding='utf-8')
    booking.save_accounts(stage,account_defaults.declarations(policy.currencies(pol)), queries=queries, write_block=write_block)
    mapping,assets=_mapping(stage,draft,root,create_wallet=create_wallet, queries=queries, write_block=write_block)
    managed_ids, managed_amounts = managed_accounts.install(stage, draft, pol)
    mapping.update(managed_ids)
    _,targets,_=_options(root,draft,existing=False)
    opening={};amounts=managed_amounts
    for i,value in enumerate(draft['opening_balances']):
        definition=targets[(value['draft_id'],value['target_key'])]
        tpl,fmt=setup._tpl_rows(assets[value['draft_id']])[definition['ordinal']]
        account=tpl['path'].format(**fmt)
        opening.setdefault(account,[]).append(value)
        amounts.append(dict(account=account,currency=value['currency'],amount=value['amount']))
    from core.journal.core import data,amount as amounts_module
    from core.journal.parser import printer
    # Balance asserts the opening at the beginning of its own day. Using the
    # prior day lets later-recorded prior-day activity change the agreed opening.
    effective=first;padding=first-timedelta(days=1)
    lines=[]
    for account,values in opening.items():
        if any(Decimal(row['amount']) for row in values):
            lines.append(f'{padding.isoformat()} pad {account} {booking.equity_account(pol)}')
        for value in values:
            balance=data.Balance(data.new_metadata('<initialization>',0),effective,account,
                amounts_module.Amount(Decimal(value['amount']),value['currency']),None,None)
            lines.append(printer.format_entry(balance).rstrip())
    blocks.write_marked_block(stage/'opening.bean',booking.MARK_OPENING_IN,booking.MARK_OPENING_OUT,
                              lines,what='初始化期初余额')
    freeze_genesis(stage, draft["start_month"], pol=pol)
    complete=dict(version=1,execution_id=execution_id,start_month=draft['start_month'],ledger_name=draft['ledger_name'],
                  created_at=json_files.stamp(),accounts=mapping,opening_balances=amounts)
    json_files.atomic_json(stage/COMPLETE,complete)
    es,errors,_=loader.load_file(str(stage/'main.bean'))
    if errors:raise InitializationError('生成的初始账本未通过校验，正式账本未更改。',code='initialization_candidate_invalid',status=409)
    return complete


def _targets(stage):
    names=('main.bean','accounts.bean','opening.bean','prices.bean','config/setup.yaml','config/policy.yaml',
           'config/policy-changes.yaml','config/rules.yaml','config/durables.yaml','config/accounts-registry.yaml',
           'config/accounting-engine.yaml',*MEASUREMENT_OUTPUTS,COMPLETE)
    return {name:_hash(stage/name) for name in names if (stage/name).is_file()}


def _write_name(root,name,wal):
    old=wal['workspace_before']
    if old:workspaces.rename(old['id'],name)
    else:workspaces.register_main(root,name=name)
    wal['workspace_after']=_row(root)


def _check_recovery(root,wal,*,committed=False):
    if wal.get('root')!=workspace_key(root):raise InitializationError('执行记录不属于当前账本。',code='workspace_mismatch',status=409)
    expected=wal['after'];before=wal['before']
    for rel,wanted in expected.items():
        path=_path(root,rel);actual=_hash(path) if path.exists() else None
        old=before[rel];prior=old['sha256'] if old else None
        allowed=(wanted,) if committed else (prior,wanted)
        if actual not in allowed:raise InitializationError('发现建账之外的新改动，恢复已暂停以保护现有资料。',code='initialization_recovery_conflict',status=409)
    current=_files(root);all_before=wal['basis']
    if {k:v for k,v in current.items() if k not in expected}!={k:v for k,v in all_before.items() if k not in expected}:
        raise InitializationError('账本存在执行之外的新增或变更，未覆盖。',code='initialization_recovery_conflict',status=409)
    row=_row(root)
    allowed_rows=(wal.get('workspace_after'),) if committed else (wal['workspace_before'],wal.get('workspace_after'))
    if row not in allowed_rows:
        raise InitializationError('账本名称或登记已有后续变更，未覆盖。',code='initialization_recovery_conflict',status=409)


def _rollback(root,wal):
    _check_recovery(root,wal)
    for rel,old in wal['before'].items():
        path=_path(root,rel)
        if old:
            json_files.atomic_bytes(path,base64.b64decode(old['content']));os.utime(path,ns=(old['mtime'],old['mtime']))
        else:path.unlink(missing_ok=True)
    row=_row(root);old=wal['workspace_before']
    if old:
        doc=workspaces.load_registry();doc['ledgers']=[deepcopy(old) if entry['id']==old['id'] else entry for entry in doc['ledgers']]
        workspaces.save_registry(doc)
    elif row:
        doc=workspaces.load_registry();doc['ledgers']=[entry for entry in doc['ledgers'] if entry['id']!=row['id']]
        doc['main']=wal.get('registry_main_before');workspaces.save_registry(doc)
    if _files(root)!=wal['basis']:raise InitializationError('恢复核对未通过，请保留执行记录。',code='initialization_recovery_conflict',status=409)
    from core.contracts.operation_paths import PUBLICATION_EPOCH
    json_files.atomic_json(Path(root)/PUBLICATION_EPOCH,dict(epoch=uuid.uuid4().hex,phase='initialization_rolled_back'))
    Path(root,ACTIVE).unlink(missing_ok=True)
    state=_read(root,STATE,{})
    state['last_execution']=dict(id=wal['id'],state='rolled_back');json_files.atomic_json(Path(root)/STATE,state)



def _finish(root,wal,wid, *, queries):
    _check_recovery(root,wal,committed=True)
    state=_read(root,STATE,{})
    state.update(last_execution=dict(id=wal['id'],state='completed'))
    json_files.atomic_json(Path(root)/STATE,state)
    with owner(root):
        initial=snapshot(root,wid,ignore_active=True, queries=queries)
    response=dict(created=True,initialization=initial,workspace=_workspace(root,wid),next_action=initial['next_action'])
    state.setdefault('outcomes',{})[wal['key']]=dict(fingerprint=wal['fingerprint'],response=response)
    json_files.atomic_json(Path(root)/STATE,state)
    from core.contracts.operation_paths import PUBLICATION_EPOCH
    json_files.atomic_json(Path(root)/PUBLICATION_EPOCH,dict(epoch=uuid.uuid4().hex,phase='initialized'))
    Path(root,ACTIVE).unlink(missing_ok=True)

    _clean_work(root,wal['id'])
    return response


def _clean_work(root,execution_id):
    if not EXEC_ID.fullmatch(execution_id):return
    path=_path(root,'onboarding/work/'+execution_id)
    base=(Path(root)/'onboarding/work').resolve()
    if path.exists() and not path.is_symlink() and path.resolve().is_relative_to(base):shutil.rmtree(path)


def confirm(root,body,wid='main',demo=False,*,queries,create_wallet,lock=locked_workspace,write_block=write_account_block):
    allowed={'revision','idempotency_key','confirmed'}
    if not isinstance(body,dict) or set(body)!=allowed or body['confirmed'] is not True:
        raise InitializationError('请核对草稿后明确确认建账。','confirmed')
    key=body.get('idempotency_key')
    if not isinstance(key,str) or not 1<=len(key)<=200:raise InitializationError('请重新发起这次确认。','idempotency_key')
    with lock(root),workspaces.registry_lock():
        state=_read(root,STATE,{})
        fingerprint=correction_digest(dict(root=workspace_key(root),request=body))
        outcome=state.get('outcomes',{}).get(key)
        if outcome:
            if outcome['fingerprint']!=fingerprint:raise InitializationError('同一次确认的内容已改变。','idempotency_key','conflict',409)
            response=deepcopy(outcome['response']);response['created']=False;return response,200
        from core.composition.publication import guard
        root_require = guard.require
        root_require(root,write=True)
        current=snapshot(root,wid,demo, queries=queries)
        if demo:raise InitializationError('演示不能初始化真实账本。',code='demo_readonly',status=403)
        if body['revision']!=current['revision']:raise InitializationError('建账草稿已有变化，请重新读取。','revision','conflict',409,current=current)
        if current['mode']!='own' or current['status']!='draft':raise InitializationError('已有账务或已完成建账，不能重新初始化。',code='already_initialized',status=409)
        if current['issues']:raise InitializationError('请先补齐建账资料。',current['issues'][0]['field'],'draft_incomplete',400,current=current)
        if not (Path(root)/'main.bean').is_file():raise InitializationError('当前没有可初始化的空账本，请从桌面或账本管理创建。',code='workspace_missing',status=409)
        from core import credentials
        from core.adapters.run_queries import active
        if active(root):raise InitializationError('账本已有任务运行，请稍后再建账。',code='ledger_busy',status=409)
        previous=state.get('last_preparation')
        if previous and not _read(root,ACTIVE):_clean_work(root,previous)
        execution_id='init-'+uuid.uuid4().hex;work=_path(root,'onboarding/work/'+execution_id);stage=work/'candidate'
        work.mkdir(parents=True);basis=_files(root)
        state['last_preparation']=execution_id;json_files.atomic_json(Path(root)/STATE,state)
        try:
            draft=deepcopy(current['draft']);draft['ledger_name']=clean_workspace_name(draft['ledger_name'])
            complete=_build(root,stage,draft,execution_id,
                            create_wallet=create_wallet, queries=queries, write_block=write_block)
            targets=_targets(stage)
            if _files(root)!=basis:raise InitializationError('准备期间账本已有变化，请重新核对。',code='initialization_conflict',status=409)
            before={}
            for rel in targets:
                path=_path(root,rel)
                before[rel]=dict(content=base64.b64encode(path.read_bytes()).decode(),sha256=_hash(path),mtime=path.stat().st_mtime_ns) if path.exists() else None
            old_row=_row(root);new_row=deepcopy(old_row) if old_row else dict(id='main',name='',root=str(Path(root)),created=date.today().isoformat())
            new_row['name']=draft['ledger_name']
            wal=dict(version=1,id=execution_id,root=workspace_key(root),phase='publishing',key=key,fingerprint=fingerprint,
                before=before,after=targets,basis=basis,workspace_before=old_row,workspace_after=new_row,
                registry_main_before=workspaces.load_registry().get('main'),
                before_setup=dict(revision=wallet_revision(root),genesis=booking.genesis_state(root,policy_files=policy_publication.policy_files),credentials=credentials.status(root),
                                  assets=[
                                      setup.instance_view(asset, root, secret_configured=credentials.need_secret_configured)
                                      for asset in setup.valid_assets(root)
                                  ],
                                  accounts=accounts_registry.with_capabilities(root,account_identity.generate(root),
                                                                                                       policy_files=policy_publication.policy_files),
                                  funding_accounts=wallet_catalogue.funding_choices(root,currencies=policy_publication.policy_files.currencies)))
            json_files.atomic_json(Path(root)/ACTIVE,wal)
            from core.contracts.operation_paths import PUBLICATION_EPOCH
            json_files.atomic_json(Path(root)/PUBLICATION_EPOCH,dict(epoch=uuid.uuid4().hex,phase='initializing'))
            with owner(root):
                for rel in targets:
                    if rel!=COMPLETE:json_files.atomic_bytes(_path(root,rel),(stage/rel).read_bytes())
                _write_name(root,draft['ledger_name'],wal)
                json_files.atomic_bytes(_path(root,COMPLETE),(stage/COMPLETE).read_bytes())
                _check_recovery(root,wal,committed=True)
                json_files.atomic_json(work/'commit.json',dict(id=execution_id,at=json_files.stamp()))
                response=_finish(root,wal,wid, queries=queries)
            return response,201
        except BaseException as error:
            active=_read(root,ACTIVE)
            if active:
                if not (work/'commit.json').exists():
                    try:_rollback(root,active);_clean_work(root,execution_id)
                    except BaseException:raise InitializationError('建账尚待恢复，请先查看实际状态。',code='initialization_recovery_required',status=409) from None
                else:raise InitializationError('账本已写入，完成回执尚待恢复，请勿重复新建。',code='initialization_recovery_required',status=409) from None
            else:_clean_work(root,execution_id)
            if isinstance(error,InitializationError):raise
            raise InitializationError('本次建账未完成，已保留草稿并恢复原资料；请重试或核查填写内容。',code='initialization_failed',status=409) from error


def recover(root,body,wid='main',demo=False,*,queries,lock=locked_workspace):
    allowed={'revision','execution_id','idempotency_key','confirmed'}
    if not isinstance(body,dict) or set(body)!=allowed or body['confirmed'] is not True:
        raise InitializationError('请明确确认恢复当前建账记录。','confirmed')
    key=body['idempotency_key'];identity=body['execution_id']
    if not isinstance(key,str) or not 1<=len(key)<=200 or not isinstance(identity,str) or not EXEC_ID.fullmatch(identity):
        raise InitializationError('恢复身份不正确。','execution_id')
    with lock(root),workspaces.registry_lock():
        state=_read(root,STATE,{})
        previous=state.get('recoveries',{}).get(key);fingerprint=correction_digest(dict(root=workspace_key(root),request=body))
        if previous:
            if previous['fingerprint']!=fingerprint:raise InitializationError('同一次恢复内容已有变化。','idempotency_key','conflict',409)
            return deepcopy(previous['response'])
        if demo:raise InitializationError('演示不处理真实建账恢复。',code='demo_readonly',status=403)
        current=snapshot(root,wid,demo, queries=queries);wal=_read(root,ACTIVE)
        if current['revision']!=body['revision'] or not wal or wal.get('id')!=identity:
            raise InitializationError('恢复记录已有变化，请重新读取。','revision','conflict',409,current=current)
        with owner(root):
            if (Path(root)/'onboarding/work'/identity/'commit.json').exists():response=_finish(root,wal,wid, queries=queries)
            else:
                _rollback(root,wal);_clean_work(root,identity)
                initial=snapshot(root,wid, queries=queries);response=dict(initialization=initial,workspace=_workspace(root,wid),next_action=initial['next_action'])
        response.pop('created',None)
        state=_read(root,STATE,{})
        state.setdefault('recoveries',{})[key]=dict(fingerprint=fingerprint,response=response)
        json_files.atomic_json(Path(root)/STATE,state)
        return response
