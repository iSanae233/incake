"""Reviewed financial-fact correction; reuse root locks, backup and exact restore.

No v1/v2 migration is invoked. Cached v3 IBKR facts are upgraded only when a
complete Flex source proves every dividend and tax event in the target month.
"""
from core.application.saved_review import decisions_by_id
from core.contracts import queue_identity
from datetime import date,timedelta
from decimal import Decimal
from pathlib import Path
import hashlib
import json
import shutil
from copy import deepcopy

import yaml
from core.journal import loader
from core.journal.core import data
from core.journal.parser import parser
from core import accounting_migration as guard, approved_restatement as ar
from core import approved_financial_facts as advances, dividend_tax, entries
from core import month_state, refund_links
from core.application import extraction_versions as extract_versions
from core.application import account_booking as booking
from core.composition.booking_files import write_account_block
from core.adapters.run_queries import active
from core.adapters.correction_artifacts import rewrite_transactions
from core.application.write_admission import current_permit
from core.contracts.period import correction_month
from core.adapters.maintenance_fingerprint import execution_runtime, source_fingerprint
from core.adapters.archive_index import validate_index_append
from core.composition.approved_maintenance import recovery as maintenance_recovery
from core.domain.market_prices import exchange_rates
from config.policy import currencies_of
from core.contracts.period import month_last_day


def _merge_rows(existing,requested,key,semantic=None):
    rows=deepcopy(existing);indexed={key(r):r for r in rows}
    for row in requested:
        old=indexed.get(key(row))
        if old is not None:
            equal=old==row or (semantic is not None and semantic(old)==semantic(row))
            if not equal:raise ValueError('该对象已有不同的确认依据，请先审核冲突，未覆盖其他审批')
        else:
            copied=deepcopy(row);rows.append(copied);indexed[key(row)]=copied
    return rows


def prepare(root,workspace,approval, *, queries):
    root,workspace=Path(root).resolve(),Path(workspace).resolve()
    if root==workspace or root in workspace.parents or workspace in root.parents or workspace.exists():
        raise ValueError('请使用账本外全新的更正预览目录')
    before=maintenance_recovery.snapshot(root);code=source_fingerprint();runtime=execution_runtime()
    es,errors,_=loader.load_file(str(root/'main.bean'))
    if errors:raise ValueError('原账本加载未通过，未准备更正')
    if (not approval.get('months') or approval['months']!=sorted(set(approval['months']))
            or not all(isinstance(m,str) and month_state.MONTH_RE.fullmatch(m) and month_state.is_closed(root,m) for m in approval['months'])):
        raise ValueError('更正月份须为按月排序的既有已结账月份')
    if 'reviewed_cashflow' in approval:
        reviewed=approval['reviewed_cashflow']
        if (not isinstance(reviewed,dict) or set(reviewed)!=set(approval['months'])
                or not all(isinstance(value,list) and value
                           and all(isinstance(row,dict) for row in value)
                           for value in reviewed.values())):
            raise ValueError('已审核现金流预览须完整包含每个更正月份')
    approval=deepcopy(approval)
    old_tax=dividend_tax.load(root)
    approval['tax_treatment']={**old_tax,**approval['tax_treatment'],'claims':_merge_rows(old_tax.get('claims',[]),
        approval['tax_treatment'].get('claims',[]),lambda r:tuple(str(r.get(k)) for k in ('source_account','currency','income_type','issuer_country','valid_from','valid_to')))}
    old_reporting=queries.report_files.presentation_facts(root);new_reporting=approval['reporting_facts']
    approval['reporting_facts']={**old_reporting,**new_reporting}
    for key in ('maturities','liquidity'):
        def identity(r):return tuple(str(r.get(k)) for k in ('account','currency','symbol','remainder','as_of','valid_from','valid_to'))
        def semantic(r):return identity(r)+(r.get('classification'),r.get('no_principal_before'),
            str(Decimal(str(r['current_principal'])).normalize()) if 'current_principal' in r else None)
        approval['reporting_facts'][key]=_merge_rows(old_reporting.get(key,[]),new_reporting.get(key,[]),identity,semantic)
    records=[]
    for row in approval['settlements']:
        hit=entries.locate(root,row['entry_id'], queries=queries);txn=hit['txn'];month=hit['month']
        if month not in approval['months'] or hit['source']!='bill':raise ValueError('代付原单不在审批范围')
        funding=[p for p in txn.postings if p.account==row['funding_account'] and p.units]
        if len(funding)!=1:raise ValueError('代付来源资金腿不唯一')
        ccy=funding[0].units.currency
        rate=exchange_rates(es,month_last_day(month)+timedelta(days=1),currencies_of(root), base="CNY").get(ccy)
        if not rate or rate<=0:raise ValueError('缺少原入账月份汇率')
        records.append(advances.build_record(txn,month,row['entry_id'],row['kind'],row['funding_account'],
            row['receivable_account'],rate,row['evidence']))
    records=_merge_rows(advances.load(root,read_approved=queries.correction_facts.approved_document),records,lambda r:(r['month'],r['entry_id']))
    plan=dict(version=1,kind='approved_financial_correction',root=str(root),expected_files=before,
        code_hashes=code,runtime=runtime,months=approval['months'],
        approval=approval,records=records)
    workspace.mkdir(parents=True);guard.save(workspace/'plan.json',plan)
    if maintenance_recovery.snapshot(root)!=before:raise ValueError('准备期间原账变化，请重新预览')
    if source_fingerprint()!=code or execution_runtime()!=runtime:raise ValueError('预览期间程序、配置或执行依赖变化，请重新预览')
    return plan


def _source_rows(proof,month):
    start=month.replace('-','')+'01';end=month_last_day(month).strftime('%Y%m%d')
    if not any(str(p.get('fromDate','')).replace('-','')<=start and str(p.get('toDate','')).replace('-','')>=end for p in proof.get('periods',[])):
        raise ValueError('原Flex未完整覆盖更正月份，不能升级旧识别依据')
    return [r for r in proof['rows'] if str(r.get('reportDate') or r.get('dateTime',''))[:8].startswith(month.replace('-',''))]


def _qualify_dividend(txn,proof):
    """Attach source jurisdiction only after an exact gross/net/tax match."""
    if not isinstance(txn,data.Transaction) or not (txn.narration or '').startswith('Dividend: '):return txn
    cash=[p for p in txn.postings if p.account==dividend_tax.CASH and p.units]
    if len(cash)!=1 or (txn.meta or {}).get('account')!=proof.get('source_account'):return txn
    paid=Decimal(txn.meta['dividend_tax_paid']) if txn.meta.get('dividend_tax_version') else sum(
        (p.units.number for p in txn.postings if p.account==dividend_tax.LEGACY and p.units),Decimal(0))
    matches=[]
    for row in proof['rows']:
        if (row['type']!='Dividends' or row['reportDate']!=txn.date.strftime('%Y%m%d')
                or row['currency']!=cash[0].units.currency or 'Dividend: '+row['description']!=txn.narration
                or Decimal(row['amount'])!=cash[0].units.number+paid):continue
        taxes=[r for r in proof['rows'] if r['type']=='Withholding Tax' and r['actionID']==row['actionID']
               and r['symbol']==row['symbol'] and r['currency']==row['currency']]
        if -sum((Decimal(r['amount']) for r in taxes),Decimal(0))==paid:matches.append((row,taxes))
    if len(matches)!=1:raise ValueError('已入账股息无法与税款原件唯一核对')
    row,taxes=matches[0]
    return txn._replace(meta={**txn.meta,'dividend_issuer_country':row.get('issuerCountryCode') or '',
        'dividend_source_same_currency':'flex','dividend_source_gross':row['amount'],
        'dividend_source_withheld':str(paid),'dividend_source_net':str(cash[0].units.number),
        'dividend_source_currency':row['currency'],
        'dividend_source_action_ids':json.dumps([row['actionID']]),
        'dividend_source_transaction_ids':json.dumps(sorted(str(r['transactionID']) for r in [row,*taxes] if r.get('transactionID')))})


def upgrade_cached(root,month,proof):
    ""
    from core import matching_rules as matching
    current_permit(root)
    month = correction_month(month)
    path=Path(root)/'ledger'/f'extracted-{month}.bean';raw=path.read_bytes()
    manifest=extract_versions.read_manifest(path)
    if not manifest:raise ValueError('旧识别缺少原版本，不能自动升级')
    current=extract_versions.current_versions();saved=manifest['versions']
    other_changes={k:dict(recorded=v,current=current.get(k)) for k,v in saved.items() if k!='ibkr' and current.get(k)!=v}
    if saved.get('ibkr') not in (1,2,3,4):raise ValueError('IBKR原识别版本不受此受控变换支持')
    from_version=saved['ibkr']
    parsed,errors,_=parser.parse_file(str(path))
    if errors:raise ValueError('旧识别产物无法解析')
    sections=matching.extracted_sources(path);txns=[e for e in parsed if isinstance(e,data.Transaction)]
    pairs=matching.with_sources(txns,sections);replacements={};observed=[]
    tax_doc=dividend_tax.load(root)
    for source,txn in pairs:
        if str(source).replace('\\','/').rsplit('/',1)[-1]!='ibkr.yaml':continue
        if not (txn.narration or '').startswith('Dividend: '):continue
        cash=[p for p in txn.postings if p.account==dividend_tax.CASH and p.units]
        legacy=[p for p in txn.postings if p.account==dividend_tax.LEGACY and p.units]
        if len(cash)!=1:raise ValueError('旧股息现金事实不唯一')
        paid=Decimal((txn.meta or {})['dividend_tax_paid']) if (txn.meta or {}).get('dividend_tax_version') else sum((p.units.number for p in legacy),Decimal(0))
        observed.append((txn.date.strftime('%Y%m%d'),(txn.meta or {}).get('account'),
                         cash[0].units.currency,cash[0].units.number+paid,paid,txn.narration))
        new=dividend_tax.normalize(_qualify_dividend(txn,proof),tax_doc)
        if new!=txn:replacements[txn.meta['lineno']]=new
    expected=[];rows=_source_rows(proof,month);used=set()
    for i,row in enumerate(rows):
        if row['type']!='Dividends':continue
        taxes=[(j,r) for j,r in enumerate(rows) if r['type']=='Withholding Tax' and r['actionID']==row['actionID']
               and r['symbol']==row['symbol'] and r['currency']==row['currency']]
        used.update(j for j,_ in taxes)
        paid=-sum((Decimal(r['amount']) for _,r in taxes),Decimal(0))
        if paid<0:raise ValueError('有旧识别可能遗漏的税退款，须正常重新识别，不升级盖戳')
        expected.append((row['reportDate'],proof['source_account'],row['currency'],Decimal(row['amount']),paid,'Dividend: '+row['description']))
    if any(r['type']=='Withholding Tax' and i not in used for i,r in enumerate(rows)) or sorted(observed)!=sorted(expected):
        raise ValueError('完整Flex与旧识别股息/扣税不一致，不能声称升级成功')
    ids=queue_identity.txn_ids(txns)
    rewrite_transactions(root,path,replacements)
    transformed=[e for e in parser.parse_file(str(path))[0] if isinstance(e,data.Transaction)]
    if ids!=queue_identity.txn_ids(transformed):raise ValueError('税款升级改变了原始交易身份')
    # All v4 differences have now actually run over proved source facts. Retain
    # every other parser version and record old/new bytes plus transformation.
    body=path.read_text(encoding='utf-8').split(month_state.EXTRACT_TRAILER_HEAD,1)[0]
    body='\n'.join(l for l in body.splitlines() if not l.startswith(extract_versions.PREFIX)).rstrip()+'\n'
    # v1/v2 also differ in trade precision and other parsing. Only the proved
    # tax transformation is upgraded there; never claim those parsers re-ran.
    if from_version>=3:manifest['versions']['ibkr']=4
    manifest['versions']['dividend_tax']=dividend_tax.VERSION
    digest=hashlib.sha256(body.encode('utf-8')).hexdigest()[:16]
    path.write_text(body+month_state.format_extract_trailer(month_state.input_snapshot(root,month),digest)+extract_versions.format_manifest(manifest),encoding='utf-8',newline='\n')
    return dict(month=month,from_version=from_version,to_version=manifest['versions']['ibkr'],tax_transform_version=dividend_tax.VERSION,
        other_versions_retained=other_changes,transformed=len(replacements),
        old_sha256=hashlib.sha256(raw).hexdigest(),new_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        source_response_sha256=proof['response_sha256'],source_events=len(rows),transaction_ids_unchanged=True)


def replay_booked(root,month,*,read_ledger,read_approved):
    """Bounded authorized correction of issued facts, not an old parser bypass.

    All other postings retain their original text and parser versions. Only
    derived balance assertions for the displaced legacy tax asset are rebuilt.
    """
    current_permit(root)
    month = correction_month(month)
    path=Path(root)/'ledger'/month[:4]/(month[5:]+'.bean')
    parsed,errors,_=parser.parse_file(str(path))
    if errors:raise ValueError('已入账月文件无法解析')
    originals=[e for e in parsed if isinstance(e,data.Transaction)]
    proof=json.loads((Path(root)/'evidence/ibkr-tax-source.json').read_text(encoding='utf-8'))
    updated=[dividend_tax.normalize(_qualify_dividend(t,proof),dividend_tax.load(root)) for t in originals]
    updated=advances.reconcile(root,month,updated,read_approved=read_approved)
    rewrite_transactions(root,path,{old.meta['lineno']:new for old,new in zip(originals,updated) if new!=old})
    loaded,_=read_ledger(root,tolerate_balance=True)
    parsed,errors,_=parser.parse_file(str(path))
    if errors:raise ValueError('更正后月文件无法解析')
    changes={}
    for row in parsed:
        if isinstance(row,data.Balance) and row.account==dividend_tax.LEGACY:
            if (row.meta or {}).get('balance_basis')!='derived-from-flows':
                raise ValueError('旧税款资产有原始对账断言，不能用推导量覆盖')
            value=sum((p.units.number for t in loaded if isinstance(t,data.Transaction) and t.date<row.date
                       for p in t.postings if p.account==row.account and p.units and p.units.currency==row.amount.currency),Decimal(0))
            changes[row.meta['lineno']]=row._replace(amount=data.Amount(value,row.amount.currency))
    rewrite_transactions(root,path,changes)
    ar._stamp(root,month)


def apply(root, plan, backup_parent, book, close, *, load_ledger, root_binding=None, queries, write_block=write_account_block):
    roots, root, parent = maintenance_recovery.bind_for_execution(root,backup_parent,root_binding=root_binding)
    token=guard.digest(plan);work=parent/token;state_path=work/'execution.json'
    with maintenance_recovery.locked_maintenance(root):
        if state_path.exists():
            state=json.loads(state_path.read_text(encoding='utf-8'))
            if state.get('status')=='complete' and maintenance_recovery.snapshot(root)==state['after']:return dict(unchanged=True,**state['result'])
            raise ValueError('该计划存在未完成或已变化的执行记录，请先核对恢复')
        if (plan.get('kind')!='approved_financial_correction' or plan.get('version')!=1 or str(root)!=plan['root']
                or maintenance_recovery.snapshot(root)!=plan['expected_files'] or source_fingerprint()!=plan['code_hashes']
                or execution_runtime()!=plan['runtime']):raise ValueError('原账、代码或依赖与已审计划不符')
        if active(root):raise ValueError('账本有其他任务运行')
        months=plan['months'];approval=plan['approval']
        if not months or months!=sorted(set(months)) or not all(isinstance(m,str) and month_state.MONTH_RE.fullmatch(m) for m in months):
            raise ValueError('审批月份格式或顺序不正确')
        refs=ar._capture_refunds(root,months)
        baseline,errors,_=loader.load_file(str(root/'main.bean'))
        if errors:raise ValueError('原账本加载未通过')
        from core.domain.cashflow import cash_accounts
        cash=cash_accounts(baseline)
        def cash_facts(rows):
            result=[]
            for t in rows:
                if not isinstance(t,data.Transaction) or not any(p.account in cash and p.units for p in t.postings):continue
                proved=(str(t.date)[:7] in months and '(Ordinary Dividend)' in (t.narration or '')
                        and _qualify_dividend(t,approval['tax_source']) is not t)
                result.append((str(t.date),t.payee or '',t.narration or '',tuple(
                    (p.account,str(p.units.number.normalize()),p.units.currency,str(p.cost),
                     '<proved native dividend>' if proved and p.account==dividend_tax.CASH else str(p.price))
                    for p in t.postings if p.account in cash and p.units)))
            return sorted(result)
        decisions={m:decisions_by_id(root,m) for m in months}
        work.mkdir(parents=True);backup=work/'before';shutil.copytree(root,backup)
        state=dict(root=str(root),backup=str(backup),status='running',before=plan['expected_files'],
                   checkpoint=plan['expected_files'])
        guard.save(state_path,state)
        try:
            with maintenance_recovery.checked_maintenance(root,plan,backup,plan['expected_files'],state_path,state,digest_plan=guard.digest,
                    code_check=lambda:source_fingerprint()==plan['code_hashes'],root_binding=roots):
                decls=approval['declarations']
                existing={e.account for e in load_ledger(root).entries if isinstance(e,data.Open)}
                new=[d for d in decls if d['account'] not in existing]
                if new and booking.save_accounts(root,new, queries=queries, write_block=write_block).get('mode')!='written':raise ValueError('新增更正科目未落盘')
                from core import accounts_registry
                accounts_registry.ensure(root)
                for rel,doc in ((dividend_tax.PATH,approval['tax_treatment']),
                                (advances.PATH,dict(version=1,records=plan['records'])),
                                ('config/reporting.yaml',approval['reporting_facts'])):
                    target=root/rel;target.parent.mkdir(parents=True,exist_ok=True)
                    target.write_text(yaml.safe_dump(doc,allow_unicode=True,sort_keys=False),encoding='utf-8')
                guard.save(root/'evidence/ibkr-tax-source.json',approval['tax_source'])
                upgrades=[]
                for month in months:
                    upgrades.append(upgrade_cached(root,month,approval['tax_source']))
                evidence=root/'evidence/approved-restatements'/f'{token}.json'
                evidence.parent.mkdir(parents=True,exist_ok=True)
                guard.save(evidence,dict(kind='approved_financial_correction',plan_digest=token,
                    records=plan['records'],source_upgrades=upgrades,tax_treatment=approval['tax_treatment'],
                    code_hashes=plan['code_hashes'],runtime=plan['runtime'],months=months))
                for month in months:
                    book(root,month)
                    state['checkpoint']=maintenance_recovery.snapshot(root);guard.save(state_path,state)
                refreshed=[]
                for month in months:
                    refreshed+=ar._refresh_refunds(root,month,refs, queries=queries);close(root,month)
                    state['checkpoint']=maintenance_recovery.snapshot(root);guard.save(state_path,state)
                after=maintenance_recovery.snapshot(root)
                indexes=validate_index_append(root,backup,plan['expected_files'],after)
                for rel,sha in plan['expected_files'].items():
                    if (rel.startswith(('archives/','imports/')) and rel not in indexes) or rel in ('opening.bean','prices.bean','config/policy.yaml','config/policy-changes.yaml','config/rules.yaml'):
                        if after.get(rel)!=sha:raise ValueError('原件/旧发行/期初/政策/价格有意外变动')
                loaded,errors,_=loader.load_file(str(root/'main.bean'))
                if errors:raise ValueError('更正后账本加载未通过')
                if approval.get('reviewed_metrics') or approval.get('reviewed_cashflow'):
                    from core import close_archive
                    reports={month:close_archive._statements(root,month,date.today()) for month in months}
                    if approval.get('reviewed_metrics'):
                        metrics={month:dict(profit=report['is']['net'],expenses=report['is']['exp_total'],
                            assets=report['bs']['a_cny'],liabilities=report['bs']['l_cny'],equity=report['bs']['eq_total'])
                            for month,report in reports.items()}
                        if metrics!=approval['reviewed_metrics']:raise ValueError('实际金额与已审核逐月更正预览不一致，已撤回')
                    if approval.get('reviewed_cashflow'):
                        cashflows={month:report['cf'] for month,report in reports.items()}
                        if cashflows!=approval['reviewed_cashflow']:
                            raise ValueError('实际现金流与已审核逐月预览不一致，已撤回')
                if cash_facts(baseline)!=cash_facts(loaded):raise ValueError('实际现金原币、来源身份或未获准的换算价格发生变化，已撤回')
                corrected_prices=[]
                old_prices={(str(t.date),t.payee,t.narration):p.price for t in baseline if isinstance(t,data.Transaction)
                            for p in t.postings if p.account==dividend_tax.CASH and (t.narration or '').startswith('Dividend: ')}
                for t in loaded:
                    if not isinstance(t,data.Transaction) or str(t.date)[:7] not in months or not (t.meta or {}).get('dividend_income_basis')=='source_currency':continue
                    funding=next(p for p in t.postings if p.account==dividend_tax.CASH)
                    if funding.price is not None:raise ValueError('已核实原币股息仍含无来源换算价格')
                    original_price=old_prices.get((str(t.date),t.payee,t.narration))
                    if original_price is not None:
                        corrected_prices.append(dict(date=str(t.date),entry_id=queue_identity.txn_id(t),
                            before=str(original_price),after=None,cash=str(funding.units)))
                def securities(rows):
                    from collections import defaultdict
                    result=defaultdict(Decimal)
                    for t in rows:
                        if isinstance(t,data.Transaction):
                            for p in t.postings:
                                if p.units and p.cost:
                                    result[(p.account,p.units.currency,p.cost.currency,p.cost.number,str(p.cost.date),p.cost.label)]+=p.units.number
                    return {k:v for k,v in result.items() if v}
                if securities(baseline)!=securities(loaded):raise ValueError('证券批次数量或原始成本发生意外变化，已撤回')
                def without_refund_revision(value):
                    if isinstance(value,dict):return {k:without_refund_revision(v) for k,v in value.items() if k!='basis_revision'}
                    if isinstance(value,list):return [without_refund_revision(v) for v in value]
                    return value
                for month in months:
                    current=decisions_by_id(root,month)
                    if without_refund_revision(current)!=without_refund_revision(decisions[month]):
                        raise ValueError('人确认的选择发生意外变化，已撤回')
                if source_fingerprint()!=plan['code_hashes'] or execution_runtime()!=plan['runtime']:
                    raise ValueError('执行期间程序、配置或依赖变化，已撤回')
                receipt=dict(plan_digest=token,backup=str(backup),months=months,upgrades=upgrades,refund_rebindings=refreshed,
                             dividend_price_corrections=corrected_prices)
                guard.save(work/'source-upgrades.json',upgrades)
                state.update(status='complete',after=after,result=receipt);guard.save(state_path,state)
                return receipt
        except BaseException as exc:
            state.update(status='rolling_back',failed_after=maintenance_recovery.snapshot(root),error=type(exc).__name__)
            failed=work/'failed-root'
            try:shutil.copytree(root,failed);state['failed_copy']=str(failed)
            except OSError:pass
            guard.save(state_path,state)
            maintenance_recovery.restore_checkpoint(root, state_path, 'failed_after')
            raise
