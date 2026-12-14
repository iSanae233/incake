"""Explicit, hash-pinned correction of already-booked, approved facts.

This professional path does not run old source parsers or upgrade their version
claims. It applies only reviewed category choices and exact investment source
bindings, then calls the existing report close service. Execution/backup state
stays outside the ledger; immutable approval evidence is archived with inputs.
"""
from core.application.saved_review import decision_stamps, recorded_items, effective_decisions, saved_item
from core.domain import review_decisions
from core.adapters import review_queue_file
from core.contracts import queue_identity
from core.adapters.archive_index import validate_index_append
from core.adapters.correction_artifacts import rewrite_transactions
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
import hashlib
import json
import re
import shutil

import yaml

from core.journal import loader
from core.journal.core import data
from core.journal.parser import parser, printer

from core.contracts import operation_paths
from core import entries, investment_sources as inv
from core.application import extraction_versions as extract_versions
from core.application import account_booking as booking
from core.composition.booking_files import write_account_block
from core.composition.entry_updates import update_entry
from core import month_state, queue_api, refund_links
from core.adapters.run_queries import active
from core.contracts.errors import CorrectionError
from core.composition.approved_maintenance import recovery
from core.contracts.errors import RestatementError
from core.contracts.period import correction_month
from core.adapters.maintenance_fingerprint import source_fingerprint as code_hashes
from core.application import write_admission


snapshot = recovery.snapshot
rollback = recovery.rollback


def verify_inputs(root,plan,reward_document):
    if plan.get('version')!=1 or snapshot(root)!=plan.get('expected_files'):
        raise RestatementError('账本文件或版本已变化，与已审核基线不符，未执行更正')
    if plan.get('reward_document_digest')!=inv.digest(reward_document):
        raise RestatementError('奖励确认文件与已审核计划不符')
    if plan.get('code_hashes')!=code_hashes():
        raise RestatementError('更正程序或计量程序与已审核源码不符，请先复核执行版本')


def _save(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str),encoding='utf-8')


def _source_for(txn, records):
    source=(txn.meta or {}).get('source_file')
    if source:return source
    month=str(txn.date)[:7];method=(txn.meta or {}).get('payment_method')
    if method=='ZA Bank':return f'za-{month}.pdf'
    if method=='ZA Invest':return f'za-invest-{month}.pdf'
    return ''


def _source_overlay(root,month,*,policy_files,source_reads):
    """Record replayed auxiliary facts, retaining every original parser version."""
    from core import matching_rules as matching
    write_admission.current_permit(root)
    month = correction_month(month)
    path=Path(root)/'ledger'/f'extracted-{month}.bean'
    if not path.is_file():return None
    raw=path.read_bytes();text=raw.decode('utf-8')
    recorded=extract_versions.read_manifest(path)
    versions=(dict(recorded['versions']) if recorded else extract_versions._legacy_versions(root,month,raw))
    sources=(recorded or {}).get('sources') or {name:extract_versions._channel(name)
                 for _line,name in matching.extracted_sources(path)}
    parsed,errors,_=parser.parse_file(str(path))
    if errors:raise RestatementError('原提取事实无法核验，未执行辅助来源重放')
    original=[e for e in parsed if isinstance(e,data.Transaction)]
    # Actually replay the current auxiliary source logic; no parser is invoked.
    matching.merge_extracted(root,month,path,original,mode=policy_files.matching_mode(root),source_reads=source_reads)
    tr=month_state.read_extract_trailer(path)
    body=text.split(month_state.EXTRACT_TRAILER_HEAD,1)[0]
    body='\n'.join(line for line in body.splitlines() if not line.startswith(extract_versions.PREFIX)).rstrip()+'\n'
    fact_digest=(tr or {}).get('extract') or hashlib.sha256(body.encode('utf-8')).hexdigest()[:16]
    after=body+month_state.format_extract_trailer(month_state.input_snapshot(root,month),fact_digest)
    if versions and all(sources.values()):
        versions['investment_sources']=inv.VERSION
        after+=extract_versions.format_manifest({'sources':sources,'versions':versions})
    path.write_text(after,encoding='utf-8',newline='\n')
    return {'parser_versions_retained':{k:v for k,v in versions.items() if k!='investment_sources'},
            'auxiliary_version':inv.VERSION,'financial_facts_reparsed':False}


def _stamp(root,month):
    write_admission.current_permit(root)
    month = correction_month(month)
    path=operation_paths.month_file(root,month)
    text=path.read_text(encoding='utf-8')
    trailer=month_state.read_extract_trailer(Path(root)/'ledger'/f'extracted-{month}.bean')
    stamp=month_state.format_block_stamp((trailer or {}).get('extract'),*decision_stamps(root, month))
    pattern=re.compile(r'(^;; >>> auto-import '+re.escape(month)+r'[^\n]*)',re.M)
    text,count=pattern.subn(lambda m:month_state._STAMP_RE.sub('',m[0]).rstrip()+stamp,text,count=1)
    if not count:raise RestatementError('缺少原入账块，不能声称已应用授权更正')
    path.write_text(text,encoding='utf-8')


def _refund_facts(txn):
    facts=refund_links._txn_basis(txn)
    facts['meta'].pop('source_file',None)
    return facts


def _capture_refunds(root,months):
    records=[]
    for month in months:
        for item in recorded_items(root,month):
            ref=((item.get('decision') or {}).get('refund') or {}).get('original')
            if not ref:continue
            refund_links.resolve_original(root,month,item['id'],ref)
            context=refund_links._Context(root,month,item['id'],None,None)
            original=context.original_txns[(ref['month'],ref['entry_id'])]
            records.append({'month':month,'id':item['id'],'original':ref,'facts':_refund_facts(original)})
    return records


def _refresh_refunds(root,month,records, *, queries):
    """Same original identity and financial facts, normal merged-doc validation."""
    updates={};changes=[]
    current=[r for r in records if r['month']==month]
    if not current:return changes
    with refund_links.approved_restatement_scope((month,)):
        doc=review_queue_file.load_queue(root,month)
        for record in current:
            ref=record['original'];context=refund_links._Context(root,month,record['id'],None,doc)
            identity=(ref['month'],ref['entry_id'])
            original=context.original_txns.get(identity);candidate=context.originals.get(identity)
            if original is None or candidate is None or _refund_facts(original)!=record['facts']:
                raise RestatementError('原退款关联的身份或资金事实变化，不能自动更换原单依据')
            new=candidate['original']
            item=next(i for i in doc['items'] if i['id']==record['id'])
            refund=dict(item['decision']['refund']);refund['original']=new
            updates[record['id']]={'refund':refund}
            changes.append({'id':record['id'],'month':month,'before':ref,'after':new})
        # This is the already-authorized restatement writer, not a direct UI
        # edit. Keep its exact source/capacity checks and scoped replay intact.
        with write_admission.applying(write_admission.current_permit(root)):
            queue_api.patch_decisions(root,month,None,updates, queries=queries)
        path=operation_paths.month_file(root,month)
        replacements={}
        for changed in changes:
            hit=entries.locate(root,changed['id'], queries=queries);txn=hit['txn']
            ref=changed['after']
            replacements[txn.meta['lineno']]=txn._replace(meta={**txn.meta,
                'refund_original_month':ref['month'],'refund_original_entry_id':ref['entry_id'],
                'refund_original_basis_revision':ref['basis_revision']})
        rewrite_transactions(root, path, replacements);_stamp(root,month)
    return changes


def execute(root, plan, reward_document, backup_parent, close, *, root_binding=None, queries, write_block=write_account_block):
    """Execute one reviewed plan; return a receipt, or restore on any failure."""
    from core.contracts import operation_paths
    roots, root, parent = recovery.bind_for_execution(root,backup_parent,root_binding=root_binding)
    token=inv.digest(plan);work=parent/token;state_path=work/'execution.json'
    with recovery.locked_maintenance(root):
        if state_path.is_file():
            state=json.loads(state_path.read_text(encoding='utf-8'))
            if state.get('status')=='complete' and snapshot(root)==state.get('after'):
                return {**state['result'],'unchanged':True}
            raise RestatementError('已有同计划的未完成或已变化执行记录，请先核对或恢复，不重复执行')
        before=snapshot(root)
        verify_inputs(root,plan,reward_document)
        if active(root):raise RestatementError('账本正在运行任务，请结束后执行已审核更正')
        selected=plan.get('selected') or []
        if len({(r['ym'],r['id']) for r in selected})!=len(selected):
            raise RestatementError('审批条目包含重复身份')
        affected={(r['ym'],r['id']) for r in selected}
        if any((r['month'],r['entry_id']) in affected for r in refund_links.saved_original_references(root)):
            raise RestatementError('所选原支出关联退款，需要先纳入同一审批计划按原身份重新核对退款去向')
        hits={}
        for row in selected:
            hit=entries.locate(root,row['id'], queries=queries);txn=hit['txn']
            if hit['month']!=row['ym'] or hit['source']!='bill':raise RestatementError('审批分录身份已变化')
            facets=entries.category_facets(txn)
            first=next((p for p in txn.postings if p.units is not None),None)
            if (facets['category_ambiguous'] or facets['is_transfer']
                    or not str(facets['category'] or '').startswith('Expenses:')
                    or facets['category']!=row['category'] or first is None
                    or first.units.currency!=row['ccy'] or first.units.number!=Decimal(str(row['amt']))):
                raise RestatementError('审批中的原类别、币种或实付金额与账本不符')
            entries._check_version(row['version'],entries.content_of(txn,entries.read_override(root,hit['month'],row['id'])))
            hit['original_version']=row['version'];hits[row['id']]=hit
        months=plan.get('months') or []
        if (not months or months!=sorted(set(months))
                or not all(month_state.MONTH_RE.fullmatch(m) and month_state.is_closed(root,m) for m in months)):
            raise RestatementError('重出月份必须是已核实的既有已结账月份，按月顺序执行')
        baseline_entries,baseline_errors,_=loader.load_file(str(root/'main.bean'))
        if baseline_errors:raise RestatementError('原账本校验未通过，不能将旧错误混入本次更正')
        original_refunds=_capture_refunds(root,months)
        work.mkdir(parents=True);backup=work/'before';shutil.copytree(root,backup)
        state={'status':'applying','before':before,'root':str(root),'backup':str(backup),'plan_digest':token}
        _save(state_path,state)
        try:
            with recovery.checked_maintenance(root,plan,backup,before,state_path,state,digest_plan=inv.digest,
                    code_check=lambda:code_hashes()==plan['code_hashes'],root_binding=roots):
                target=root/inv.PATH;target.parent.mkdir(parents=True,exist_ok=True)
                target.write_text(yaml.safe_dump(reward_document,allow_unicode=True,sort_keys=False),encoding='utf-8')
                category=booking.create_user_category(root,plan['category'], queries=queries, write_block=write_block)
                if not category.get('created'):raise RestatementError('类别未写入账本，请先解决手工科目表的写入范围')
                from core import accounts_registry
                accounts_registry.ensure(root)
                for row in selected:
                    patch={'category':category['account']}
                    if row.get('user_note'):
                        old_note=entries.content_of(hits[row['id']]['txn']).get('note') or ''
                        patch['note']=(old_note+'；' if old_note else '')+'用途：'+row['user_note']
                    # Only this already-verified plan, under its root lock and
                    # complete backup, may replay an issued bill correction.
                    with write_admission.applying(write_admission.current_permit(root)):
                        update_entry(root,row['id'],patch,version=row['version'], queries=queries)
                paths={root/'opening.bean'}|{operation_paths.month_file(root,m) for m in months}
                changed=[]
                for path in sorted(paths):
                    if not path.is_file():continue
                    parsed,errors,_=parser.parse_file(str(path))
                    if errors:raise RestatementError('已入账文件无法解析，未继续更正')
                    txns=[t for t in parsed if isinstance(t,data.Transaction)]
                    grouped=defaultdict(list)
                    for txn in txns:grouped[str(txn.date)[:7]].append(txn)
                    replacements={}
                    for month,originals in grouped.items():
                        pairs=[(_source_for(t,reward_document['records']),t) for t in originals]
                        decisions=effective_decisions(root, month)
                        projected=inv.reconcile(root,month,pairs,decisions,source_reads=queries.source_reads)
                        for old,(_source,new) in zip(originals,projected):
                            tid=queue_identity.txn_id(old)
                            if tid in hits:
                                # Existing category-write semantics, narrowly replayed
                                # over already-booked facts, never an old parser rerun.
                                ov=entries.read_override(root,month,tid)
                                new=new._replace(postings=[p._replace(account=ov['account'])
                                    if p.account==ov.get('prev_account') else p for p in new.postings])
                                if ov.get('note'):new=new._replace(meta={**new.meta,entries.META_NOTE:ov['note']})
                            if new!=old:
                                replacements[old.meta['lineno']]=new
                                changed.append({'date':str(old.date),'id':tid,'path':path.relative_to(root).as_posix(),
                                                'before':printer.format_entry(old),'after':printer.format_entry(new)})
                    rewrite_transactions(root, path, replacements)
                replay = {
                    month: _source_overlay(
                        root, month,
                        policy_files=queries.report_files.policy_files,
                        source_reads=queries.source_reads,
                    )
                    for month in months
                }
                for m in months:_stamp(root,m)
                approval={'version':1,'plan_digest':token,'category':category,'selected':selected,
                          'reward_basis_digests':[r['basis_revision'] for r in reward_document['records']],
                          'changed_transactions':changed,'auxiliary_replay':replay,
                          'refund_bindings_before':original_refunds,
                          'refund_refresh_policy':'same_original_identity_and_financial_facts_only'}
                _save(root/'evidence/approved-restatements'/f'{token}.json',approval)
                _save(work/'applied-changes.json',approval)
                state['status']='reporting';state['after_apply']=snapshot(root);_save(state_path,state)
                refreshed=[]
                for m in months:
                    refreshed+=_refresh_refunds(root,m,original_refunds, queries=queries)
                    close(root,m)
                for record in original_refunds:
                    item = saved_item(root, record['month'], record['id'])
                    if item is None:
                        raise RestatementError('已审核的退款记录已变化')
                    refund_links.resolve_original(root,record['month'],record['id'],item['decision']['refund']['original'])
                after=snapshot(root)
                indexes=validate_index_append(root,backup,before,after)
                immutable=[p for p in before if (p.startswith(('archives/','imports/')) and p not in indexes) or p in ('prices.bean','config/rules.yaml')]
                if any(after.get(p)!=before[p] for p in immutable):raise RestatementError('原件、旧发行、规则或历史价格发生意外变化，已撤回')
                _loaded,errors,_=loader.load_file(str(root/'main.bean'))
                if errors:raise RestatementError('更正后账本校验未通过，已撤回')
                from core import report_model as rm
                from config import policy
                from datetime import date
                currencies=policy.currencies(policy.load(root/'config/policy.yaml'))
                cutoff=date.fromisoformat(months[0]+'-01')
                if rm.account_balances(baseline_entries,cutoff,currencies)!=rm.account_balances(_loaded,cutoff,currencies):
                    raise RestatementError('首个重述月期初发生意外变化，已撤回')
                def securities(rows):
                    result=defaultdict(lambda:[Decimal(0),Decimal(0)])
                    for t in rows:
                        if not isinstance(t,data.Transaction):continue
                        for p in t.postings:
                            if p.account.startswith('Assets:') and p.cost is not None:
                                key=(p.account,p.units.currency,p.cost.currency)
                                result[key][0]+=p.units.number;result[key][1]+=p.units.number*p.cost.number
                    return dict(result)
                if securities(baseline_entries)!=securities(_loaded):
                    raise RestatementError('证券数量或原始成本发生意外变化，已撤回')
                from core.domain.cashflow import cash_accounts
                protected_cash=cash_accounts(baseline_entries)-{r['basis']['cash_account'] for r in reward_document['records']}
                def cash_positions(rows):
                    result=defaultdict(Decimal)
                    for t in rows:
                        if isinstance(t,data.Transaction):
                            for p in t.postings:
                                if p.account in protected_cash:result[(p.account,p.units.currency)]+=p.units.number
                    return {k:v for k,v in result.items() if v}
                if cash_positions(baseline_entries)!=cash_positions(_loaded):
                    raise RestatementError('银行或其他实际资金发生意外变化，已撤回')
                result={'plan_digest':token,'category':category,'selected_count':len(selected),'reward_count':len(reward_document['records']),
                        'months':months,'changed_transactions':len(changed),'backup':str(backup),'evidence':str(work/'applied-changes.json'),
                        'refund_rebindings':refreshed}
                state.update(status='complete',after=after,result=result);_save(state_path,state)
                return result
        except BaseException as exc:
            state.update(status='rolling_back',failed_after=snapshot(root),error=type(exc).__name__)
            _save(state_path,state)
            recovery.restore_checkpoint(root, state_path, 'failed_after')
            raise
