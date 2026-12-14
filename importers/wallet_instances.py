"""Instance-bound wallet adapters. Legacy files keep their original importers."""
from pathlib import Path
from datetime import date,timedelta
from decimal import Decimal
import os
import re

from importers.ingestion import Importer as BaseImporter
from core.journal.core import data
from config import channels
from core import account_sources as setup
from core.contracts.errors import WalletError
from core.adapters.alipayhk_history_files import prior_wallet_instance_paths as prior_wallet_paths
from core.contracts.importer_versions import IMPORTER_VERSIONS

VERSION = IMPORTER_VERSIONS["wallet_instances"]


class WalletSourceError(ValueError):
    """An actionable account/source issue, not a damaged statement."""


def source_context(account_id,rows):
    row=next((r for r in rows if r['id']==account_id and setup.is_wallet_instance(r['source'])),None)
    return dict(account_id=account_id,**({'account_name':row['name']} if row else {}))


def source_fact(entry,account,root,*,wallet=None,declared=None):
    from core.adapters.account_declaration_file import list_accounts
    from core.domain.alipayhk_matching import _fact
    declared=({r['account']:r for r in list_accounts(root)} if declared is None else declared)
    fact=_fact(entry,account)
    source_account=setup.asset_accounts(wallet)[0] if wallet else account
    if source_account in declared:
        fact['account']=source_account
        name=declared[source_account].get('cn_l2')
        if name:
            fact['account_cn']=name
    return fact


def funding_failure(context, fact, message):
    return dict(status='parse_failed', needs_confirmation=True, detail=message, **context,
                **({'wallet': fact} if fact else {}))


def instance_config(config,root,asset):
    cfg={**config,'importers':dict(config['importers'])}
    targets=setup.asset_accounts(asset)
    from core.wallet_funding import links
    linked = links(root).get(asset['account_id'])
    if linked is not None and asset['channel'] in ('wechat','alipay_cn'):
        from core.instance_config import card_accounts
        cfg['card_accounts'] = card_accounts(root, allowed={t['account'] for t in linked})
    cid=asset['channel']
    if cid=='alipay_cn':
        cfg['importers']['alipay']={**config['importers']['alipay'],
            'account':targets[0],'yuebao_account':targets[1],
            'huabei_account':targets[2],'douyin_monthly_payment_account':targets[3]}
    elif cid=='wechat':
        cfg['importers']['wechat']={**config['importers']['wechat'],
            'account':targets[0],'lingqiantong_account':targets[1]}
    else:
        try:
            funding=config['_wallet_reads'].funding_account(root,asset.get('funding_account_id'),
                                                    sub=asset.get('funding_sub_account'),historical=True)
        except WalletError:
            funding=None
        if linked is not None:
            funding = 'Assets:Unresolved:WalletFunding' if linked else None
        cfg['importers']['alipayhk']={**config['importers']['alipayhk'],
            'funding_account':funding}
    return cfg


class LegacyGuard(BaseImporter):
    def __init__(self,delegate):
        self.delegate=delegate
    def __getattr__(self,name):
        return getattr(self.delegate,name)
    def identify(self,filepath):
        return not channels.wallet_filename(Path(filepath).name) and self.delegate.identify(filepath)
    def extract(self,filepath,existing=None):
        return self.delegate.extract(filepath,existing)
    def account(self,filepath):
        return self.delegate.account(filepath)
    def date(self,filepath):
        return self.delegate.date(filepath)
    def filename(self,filepath):
        return self.delegate.filename(filepath)
    @property
    def name(self):
        return self.delegate.name


class Importer(LegacyGuard):
    def __init__(self,config,root,asset,*,month=...):
        from importers import alipay_cn,alipayhk,wechat_multi,demo_csv
        self.asset=asset
        self.month=month
        self.root=Path(root)
        self.wallet_reads=config["_wallet_reads"]
        from core.adapters.account_declaration_file import list_accounts
        primary=setup.asset_accounts(asset)[0]
        self.declaration=next((r for r in list_accounts(root) if r['account']==primary),None)
        self.instance_config=instance_config(config,root,asset)
        cid=asset['channel']
        if cid=='alipay_cn':
            delegate=alipay_cn.Importer(self.instance_config)
        elif cid=='wechat':
            delegate=wechat_multi.Importer(self.instance_config,
                'wechat-wallet-'+asset['account_id']+'-',setup.asset_accounts(asset)[0])
        else:
            parser_config={**self.instance_config,'importers':dict(self.instance_config['importers'])}
            parser_config['importers']['alipayhk']={**self.instance_config['importers']['alipayhk'],
                'funding_account':self.instance_config['importers']['alipayhk']['funding_account'] or 'Assets:Unresolved:WalletFunding'}
            delegate=alipayhk.Importer(parser_config)
        super().__init__(delegate)
        self.csv=demo_csv.Importer(self.instance_config)
        self._csv_files=set()

    def identify(self,filepath):
        parsed=channels.wallet_filename(Path(filepath).name)
        if not parsed or parsed['channel']!=self.asset['channel'] or parsed['account_id']!=self.asset['account_id']:
            return False
        if Path(filepath).suffix.lower()=='.csv' and self.csv.identify(filepath):
            self._csv_files.add(str(Path(filepath).resolve()))
            return True
        return self.delegate.identify(filepath)

    def account(self,filepath):
        return setup.asset_accounts(self.asset)[0]

    @property
    def name(self):
        return self.delegate.name+':'+self.asset['account_id']

    def date(self,filepath):
        return (self.csv if str(Path(filepath).resolve()) in self._csv_files else self.delegate).date(filepath)

    def filename(self,filepath):
        return (self.csv if str(Path(filepath).resolve()) in self._csv_files else self.delegate).filename(filepath)

    def extract(self,filepath,existing=None,*,evidence_only=False):
        parsed=channels.wallet_filename(Path(filepath).name)
        if not parsed or parsed['account_id']!=self.asset['account_id'] or parsed['channel']!=self.asset['channel']:
            raise WalletSourceError('账单与账户归属不一致，请重新选择账户')
        cid=self.asset['channel']
        if str(Path(filepath).resolve()) in self._csv_files:
            entries=self._generic_csv(filepath)
            if cid in ('alipay_cn','wechat'):
                entries=self._generic_evidence(filepath,entries)
        else:
            entries=self.delegate.extract(filepath,existing)
        if (cid=='alipayhk' and not self.instance_config['importers']['alipayhk']['funding_account']
                and any(isinstance(e,data.Transaction) for e in entries)):
            raise WalletSourceError('请先到「账户」页为这个AlipayHK账户补充出资账户，再上传对应原始资金流水核对；没有据此记账')
        result=[]
        target=os.environ.get('LEDGER_MONTH') if self.month is ... else self.month
        for entry in entries:
            if (not evidence_only and isinstance(entry,data.Transaction)
                    and (not target or entry.date.strftime('%Y-%m')==target)):
                if self.declaration is None:
                    raise WalletSourceError('账户的记账科目已删除，不能新增流水；历史记录请从原报表查看')
                if entry.date<date.fromisoformat(self.declaration['date']):
                    raise WalletSourceError('账单早于所选账户的开始记账日期，请改传起点后的账单；若空账户的起点选错，请先用正确起点添加账户，再移除误传的未入账账单和原空账户后重新导入')
                closed=self.declaration.get('closed_date')
                if closed and entry.date>=date.fromisoformat(closed):
                    raise WalletSourceError('账单包含停用日之后的交易，请核对该账户的使用期间')
            if isinstance(entry,(data.Transaction,data.Balance)):
                meta={**(entry.meta or {}),'source_account_id':self.asset['account_id'],
                      'source_instance_version':Decimal(2),'source_provider':cid}
                if cid=='alipayhk' and isinstance(entry,data.Transaction):
                    meta['wallet_funding_candidate']=True
                entry=entry._replace(meta=meta)
            result.append(entry)
        return result

    def _generic_csv(self,filepath):
        targets=setup.asset_accounts(self.asset)
        cid=self.asset['channel']
        if cid=='alipay_cn':
            aliases=dict(zip(('Assets:CN:Alipay','Assets:CN:Alipay:Yuebao',
                              'Liabilities:CN:Huabei','Liabilities:CN:DouyinMonthly'),targets))
        elif cid=='wechat':
            aliases={'Assets:CN:WeChat:Main':targets[0],'Assets:CN:WeChat:Alt':targets[0],
                     'Assets:CN:WeChat:LingQianTong':targets[1]}
        else:
            funding=self.instance_config['importers']['alipayhk']['funding_account'] or 'Assets:Unresolved:WalletFunding'
            aliases={'Assets:HK:AlipayHK':funding,targets[0]:funding}
        entries=[]
        for entry in self.csv.extract(filepath):
            if isinstance(entry,data.Transaction):
                postings=[]
                for p in entry.postings:
                    account=aliases.get(p.account,p.account)
                    if ':Wallets:' in account and account not in targets:
                        raise ValueError('这份CSV包含其他钱包账户，请核对账单归属')
                    postings.append(p._replace(account=account))
                tags=entry.tags
                if any(p.account.startswith('Expenses:') and p.units and p.units.number<0 for p in postings):
                    tags=frozenset(tags or ())|{'refund'}
                entry=entry._replace(postings=postings,tags=tags)
            elif isinstance(entry,data.Balance):
                account=(targets[0] if cid=='alipayhk' and entry.account in aliases
                         else aliases.get(entry.account,entry.account))
                if account not in targets:
                    raise ValueError('期末余额必须属于所选钱包账户')
                entry=entry._replace(account=account)
            entries.append(entry)
        return entries

    def _generic_evidence(self,filepath,entries):
        from core.adapters.account_declaration_file import list_accounts
        from dataclasses import replace
        from importers.wallet_evidence import from_transaction
        banks={r['account'] for r in list_accounts(self.root) if r['cn_l1']=='银行存款'}
        evidence=[];kept=[]
        for entry in entries:
            if isinstance(entry,data.Transaction) and entry.postings and entry.postings[0].account in banks:
                item=from_transaction(entry,Path(filepath).name,setup.asset_accounts(self.asset)[0])
                if self.asset['channel']=='alipay_cn':
                    item=replace(item,kind='alipay_bill')
                evidence.append(item)
                from importers.mirror import statement_cash
                from core.wallet_funding import links
                targets = links(self.root).get(self.asset['account_id'])
                if targets is not None and not any(t['account'] == item.account for t in targets):
                    raise WalletSourceError('这笔交易的付款账户尚未关联，请核对钱包设置')
                if statement_cash(self.instance_config, item.account):
                    continue
            kept.append(entry)
        key=(self.delegate._evidence_key(filepath) if hasattr(self.delegate,'_evidence_key')
             else str(Path(filepath).resolve()))
        self.delegate.wallet_evidence_by_file[key]=evidence
        return kept


def bind(registry,config,root,*,month=...):
    extras=config["_wallet_reads"].instances(root)
    guarded=[]
    for cid,imp,version in registry:
        if (cid in channels.MULTIPLE_WALLETS or cid=='demo_csv') and not getattr(imp,'_wallet_guarded',False):
            original=imp.identify
            def identify(filepath,original=original):
                return not channels.wallet_filename(Path(filepath).name) and original(filepath)
            imp.identify=identify
            imp._wallet_guarded=True
        guarded.append((cid,imp,version))
    versions={cid:version for cid,_imp,version in registry}
    return guarded+[(a['channel'],Importer(config,root,a,month=month),versions.get(a['channel'],VERSION)) for a in extras]


def reconcile_new_funding(groups,config,month,root,*,allow_missing_funding=False):
    """New HK wallet amounts are evidence; only real bank legs reach the ledger."""
    from core.domain import alipayhk_matching as recon
    from core import wallet_funding
    legacy = config.get('legacy_owners', {}).get(('alipayhk', None))
    if legacy:


        def as_evidence(e):
            if not isinstance(e, data.Transaction) or (e.meta or {}).get('wallet_funding_candidate'):
                return e
            return e._replace(meta={**(e.meta or {}), 'source_account_id': legacy,
                                   'wallet_funding_candidate': True})
        groups = [(cid, [as_evidence(e) for e in entries] if cid == 'alipayhk' else entries)
                  for cid, entries in groups]
    current=[(gi,ei,e) for gi,(_,entries) in enumerate(groups) for ei,e in enumerate(entries)
             if isinstance(e,data.Transaction) and (e.meta or {}).get('wallet_funding_candidate')]
    if root is None:
        if current:
            raise ValueError('无法核实AlipayHK账单所属账本，请从账户上传入口重试')
        return groups,None
    wallet_reads=config['_wallet_reads']
    assets={a['account_id']:a for a in wallet_reads.instances(root)}
    from core.adapters.account_declaration_file import list_accounts
    declared={r['account']:r for r in list_accounts(root)}
    rows=wallet_reads.registry_rows(root)
    allowed_currencies=set(wallet_reads.currencies(root))
    saved = wallet_funding.links(root)
    if legacy:
        assets[legacy] = {'account_id':legacy, 'channel':'alipayhk'}
        if legacy not in saved:
            saved[legacy] = [dict(account_id=r['id'], account=a) for r in rows
                             if r['status'] == 'active' and (channels.by_id(r['source'].get('channel')) or {}).get('bank_funding')
                             for a in r['beancount_accounts'] if declared.get(a, {}).get('cn_l1') == '银行存款']
    if not current and not any(a['channel']=='alipayhk' for a in assets.values()):
        if month and prior_wallet_paths(root,month):
            raise ValueError('前月AlipayHK账户来源资料缺失，请恢复原账户记录后核对')
        return groups,None
    if not month:
        if current:
            raise ValueError('请按月识别AlipayHK账单，才能核对银行到账日期')
        return groups,None
    from importers import month_window
    start,end=month_window.window(month)
    history=[]
    for path in prior_wallet_paths(root,month):
        parsed=channels.wallet_filename(path.name)
        asset=assets.get(parsed['account_id']) if parsed else None
        def history_error(message):
            error=WalletSourceError(message)
            context=source_context(parsed['account_id'],rows) if parsed else {}
            error.items=[dict(status='parse_failed',needs_confirmation=True,detail=message,**context)]
            return error
        if not asset:
            raise history_error('前月AlipayHK账单的账户归属无法核实，请恢复账户来源资料')
        importer=Importer(config,root,asset)
        if not importer.identify(str(path)):
            raise history_error('前月AlipayHK账单无法读取，请核对原始文件')
        try:
            previous=importer.extract(str(path),evidence_only=True)
        except Exception as e:
            message=str(e) if isinstance(e,WalletSourceError) else '前月AlipayHK原始流水无法完整读取，请恢复原件后重新识别'
            raise history_error(message) from None
        history.extend(e for e in previous if isinstance(e,data.Transaction)
                       and recon._refund(e) and start-timedelta(days=recon.MAX_LAG_DAYS)<=e.date<start)
    if legacy and month:
        from core.adapters.alipayhk_history_files import prior_legacy_wallet_paths
        from importers.alipayhk import Importer as LegacyHK
        for path in prior_legacy_wallet_paths(root, month):
            importer = LegacyHK(config)
            if not importer.identify(str(path)):
                raise WalletSourceError('前月钱包原件无法读取，请重新核对')
            history.extend(as_evidence(e) for e in importer.extract(str(path))
                           if isinstance(e, data.Transaction) and recon._refund(e)
                           and start-timedelta(days=recon.MAX_LAG_DAYS)<=e.date<start)
    all_wallets=current+[(None,None,e) for e in history]
    if not all_wallets:
        return groups,None
    statements = wallet_funding.statement_index(root, groups, month, rows, declared)
    from core.wallet_catalogue import community_accounts
    linked_owners = set()
    for _, _, item in all_wallets:
        wallet_id = item.meta.get('source_account_id')
        if wallet_id in saved:
            linked_owners.update(target['account_id'] for target in saved[wallet_id])
        else:
            linked_owners.add(assets.get(wallet_id, {}).get('funding_account_id'))
    community = {key: b for key, b in community_accounts(root, month).items() if key in linked_owners}
    partial_cards, require_confirmation = set(), set()
    if community:
        statements.update(wallet_funding.community_settlements(root, month, groups, community, declared,
                                                               manual_only=partial_cards))
    banks = [(gi, ei, groups[gi][1][ei]) for gi, ei in statements
             if isinstance(groups[gi][1][ei], data.Transaction)]
    output=[(cid,list(entries)) for cid,entries in groups]
    report=dict(version=VERSION,month=month,mode='wallet_bank_cash',blocking=False,code='ok',
                counts={},items=[],dependencies={},notice='')
    options = []
    wallet_facts = []
    bank_facts = {}
    failures = {}
    coverage = {}
    balances = {}
    for wi, (gi, _, wallet) in enumerate(all_wallets):
        wid = wallet.meta.get('source_account_id')
        asset = assets.get(wid)
        provider = groups[gi][0] if gi is not None else 'alipayhk'
        if (not asset or asset['channel'] != 'alipayhk' or provider != 'alipayhk'
                or (gi is not None and not start <= wallet.date < end)
                or not wallet_funding.statement_provider(provider, wallet, wallet.date.strftime('%Y-%m'), wid, wallet=True)):
            failures[wi] = '无法核实AlipayHK账单所属账户、来源或月份'
            wallet_facts.append({})
            options.append(([], set()))
            continue
        original = wallet.postings[0].account
        value = recon._cash(wallet, original)
        targets = saved.get(wid, [dict(account_id=asset.get('funding_account_id'),
                                        account=asset.get('funding_sub_account'))])
        wallet_facts.append({**source_fact(wallet,original,root,wallet=asset,declared=declared),
                             'wallet_id': wid, 'serial': str(wallet.meta.get('serial', '')),
                             'time': str(wallet.meta.get('time', ''))} if value is not None else {})
        if not targets or value is None or not all(t['account_id'] for t in targets):
            failures[wi] = '请先选择付款账户'
            options.append(([], set()))
            continue
        exact, named, accounts = [], [], set()
        resolved = []
        for target in targets:
            owner = target['account_id']
            key = owner, target['account']
            if key not in balances:
                try:
                    balances[key] = wallet_reads.funding_account(
                        root, owner, sub=target['account'], historical=True, rows=rows, month=month)
                except WalletError as exc:
                    failures[wi] = str(exc)
                    break
            account = balances[key]
            resolved.append(dict(account_id=owner, account=account))
            accounts.add(account)
            for bi,bj,bank in banks:
                if statements[bi,bj] != (owner,account):
                    continue
                cash=recon._cash(bank,account)
                lag=(bank.date-wallet.date).days
                if cash is None or cash.number*value.number<=0 or abs(lag)>recon.MAX_LAG_DAYS:
                    continue
                if 'transfer' in (bank.tags or ()):
                    continue
                if cash.currency not in allowed_currencies:
                    continue
                bank_account=declared[account].get('cn_l1')=='银行存款'
                if not (recon.is_alipay(bank.narration) or recon.is_alipay(bank.payee)):
                    continue
                if not bank_account:
                    if not re.search(r'\balipay\s*hk\b|支付宝香港|支付寶香港',
                                     (bank.payee or '')+' '+(bank.narration or ''),re.I):
                        continue
                    merchant=recon.merchant_key(bank.payee or bank.narration,bank=True)
                    if not merchant or merchant!=recon.merchant_key(wallet.payee):
                        continue
                if recon._refund(wallet) and lag<0:
                    continue
                if bank_account and recon.merchant_conflict(wallet,bank):
                    continue
                if cash.currency==value.currency and cash.number==value.number:
                    exact.append((bi,bj,bank,account))
                elif (community.get(owner) or {}).get('product') != 'credit_card':
                    wm=recon.merchant_key(wallet.payee)
                    bm=recon.merchant_key(bank.narration,bank=True) if bank_account else merchant
                    if wm and wm==bm:
                        named.append((bi,bj,bank,account))
        linked_csv = any(t['account_id'] in community for t in targets)
        if any(t['account_id'] in partial_cards for t in targets):
            require_confirmation.add(wi)
        if wid not in coverage:
            coverage[wid] = not wallet_funding.missing_statements(
                root, wid, groups, resolved, month=month, statements=statements, require_all=linked_csv)
        candidates = exact or named
        if (candidates or linked_csv) and not coverage[wid]:
            failures.setdefault(wi, '请补齐关联账户的账单，或在账户页核对付款账户。')
        if wi in failures:
            candidates = []
        options.append((candidates, accounts))
        for bi,bj,bank,account in candidates:
            bank_facts[bi,bj] = source_fact(bank,account,root,declared=declared)
    indices = {key:i for i,key in enumerate(bank_facts)}
    edges = [(wi,indices[bi,bj]) for wi,(candidates,_) in enumerate(options)
             for bi,bj,_,_ in candidates]
    bank_keys = [wallet_funding.evidence_key(fact, groups[gi][1][ei], groups[gi][0], statements[gi,ei][0])
                 for (gi,ei),fact in bank_facts.items()]
    wallet_keys = [wallet_funding.evidence_key(fact, wallet, 'alipayhk')
                   for fact, (_, _, wallet) in zip(wallet_facts, all_wallets)]
    selected, tokens = wallet_funding.resolve_edges(root,month,'alipayhk',wallet_keys,bank_keys,edges,
                                                    require_confirmation=require_confirmation)
    reserved = set(selected.values())
    remaining = [[item for item in candidates
                  if (indices[item[:2]] == selected[wi] if wi in selected else indices[item[:2]] not in reserved)]
                 for wi,(candidates,_) in enumerate(options)]
    from collections import Counter
    used = Counter(item[:2] for candidates in remaining for item in candidates)
    errors = []
    for wi,(gi,_,wallet) in enumerate(all_wallets):
        candidates = remaining[wi]
        possible, accounts = options[wi]
        context = source_context(wallet.meta.get('source_account_id'), rows)
        if wi in failures:
            errors.append(funding_failure(context, wallet_facts[wi], failures[wi]))
            continue
        if len(candidates)!=1 or used[candidates[0][:2]]!=1 or (wi in require_confirmation and wi not in selected):
            if possible and not candidates:
                # All receipts were explicitly assigned elsewhere. Keep the
                # losing claim visible, but never post a second cash leg.
                report['items'].append(dict(status='funding_pending', needs_confirmation=True,
                    code='funding_evidence_missing', detail='候选流水已确认给其他交易，请补充这笔交易的资金凭据。',
                    **context, wallet=wallet_facts[wi]))
                continue
            if allow_missing_funding and not candidates and not any(recon._cash(bank,a) for _,_,bank in banks for a in accounts):
                report['items'].append(dict(status='funding_pending', **context, wallet=wallet_facts[wi]))
                continue
            if not candidates and recon._refund(wallet) and (gi is None or wallet.date>=end-timedelta(days=recon.MAX_LAG_DAYS)):
                report['items'].append(dict(status='refund_pending', **context,
                    wallet=wallet_facts[wi]))
                continue
            if candidates:
                errors.append(dict(status='ambiguous', needs_confirmation=True, **context,
                    detail='请选择对应的付款流水', wallet=wallet_facts[wi],
                    evidence={'candidates': [
                        dict(side='bank', fact=bank_facts[bi,bj], differences=[],
                             choice=tokens.get((wi,indices[bi,bj]))) for bi,bj,_,_ in candidates]}))
                continue
            errors.append(funding_failure(context, wallet_facts[wi],
                'AlipayHK交易缺少唯一资金凭据，请核对具体出资余额、币种和原始流水中的工具及商户信息；没有按钱包金额记账'))
            continue
        bi,bj,bank,account=candidates[0]
        # The temporary evidence leg never enters the output.
        wallet = wallet._replace(postings=[wallet.postings[0]._replace(account=account), *wallet.postings[1:]])
        cash=recon._cash(bank,account);wallet_cash=recon._cash(wallet,account)
        status='matched' if cash==wallet_cash else 'amount_conflict'
        attached=recon._attach(bank,wallet,account,status)
        meta={**attached.meta,'wallet_source_account_id':wallet.meta['source_account_id']}
        output[bi][1][bj]=attached._replace(meta=meta)
        report['items'].append(dict(status=status,needs_confirmation=status=='amount_conflict',
            **context, bank=bank_facts[bi,bj],
            wallet=wallet_facts[wi]))
    if errors:
        error = WalletSourceError('；'.join(sorted({item['detail'] for item in errors})))
        error.items = errors + [item for item in report['items'] if item.get('needs_confirmation')]
        raise error
    for gi in {gi for gi, _, _ in current}:
        output[gi]=(output[gi][0],[e for e in output[gi][1]
                                if not (getattr(e,'meta',None) or {}).get('wallet_funding_candidate')])
    report['counts']=dict(Counter(i['status'] for i in report['items']))
    report['notice']=(f"AlipayHK多账户核对：已关联 {report['counts'].get('matched',0)} 笔，"
                      f"退款待银行到账 {report['counts'].get('refund_pending',0)} 笔，"
                      f"金额或币种不同 {report['counts'].get('amount_conflict',0)} 笔；按实际出资账户的资金凭据记载入账")
    return output,report


def make_hook(config,registry,root):
    cid_of={id(imp):cid for cid,imp,_ in registry}
    def hook(extracted,existing_entries):
        from importers.source_target import target_month
        paths=[fn for fn,_entries,_account,_imp in extracted]
        groups=[(cid_of.get(id(imp)),entries) for _fn,entries,_account,imp in extracted]
        result,_report=reconcile_new_funding(groups,config,target_month(paths),root)
        return [(fn,result[i][1],account,imp) for i,(fn,_entries,account,imp) in enumerate(extracted)]
    return hook
