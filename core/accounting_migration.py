""
from datetime import date
from pathlib import Path
import hashlib
import json
import shutil

import yaml
from core.journal import loader
from core import accounting_version as av, approved_restatement as ar
from core import close_archive
from core.adapters.run_queries import active
from core.composition.measurement import exchange
from core.adapters.maintenance_fingerprint import code_hashes, runtime_fingerprint
from core.adapters.archive_index import validate_index_append
from core.composition.approved_maintenance import recovery as maintenance_recovery
from core.composition.ledger_queries import queries as bound_queries


def save(path,value):
    path=Path(path);staged=path.with_name(path.name+'.part')
    staged.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str)+'\n',encoding='utf-8')
    staged.replace(path)


def digest(plan):return hashlib.sha256(json.dumps(plan,ensure_ascii=False,sort_keys=True).encode('utf-8')).hexdigest()


def _metrics(root,months):
    result={}
    for m in months:
        p=close_archive._statements(root,m,date.today())
        result[m]=dict(profit=p['is']['net'],fx=next((g['cny'] for g in p['is']['inc'] if g['group']=='汇兑损益'),0),
            cumulative_profit=p['bs']['pnl_cny'],equity=p['bs']['eq_total'],assets=p['bs']['a_cny'],liabilities=p['bs']['l_cny'],check=p['bs']['check'])
    return result


def prepare(root,workspace,reporting_facts=None,*,queries=bound_queries):
    root=Path(root).resolve();workspace=Path(workspace).resolve()
    if root==workspace or root in workspace.parents or workspace in root.parents:
        raise ValueError('预览目录必须在账本外且互不包含')
    if workspace.exists():raise ValueError('预览目录已存在，请使用新的目录保留此前证据')
    if av.of_root(root)!=1:raise ValueError('当前账本已使用固定损益版本，不需重复迁移')
    if active(root):raise ValueError('账本有任务运行，请结束后再生成更正预览')
    source_code=code_hashes();runtime=runtime_fingerprint()
    before=maintenance_recovery.snapshot(root)
    months=[m for m in queries.month_reads.known_months(root) if queries.month_reads.is_closed(root,m)]
    if not months:raise ValueError('没有需要更正的已结月份；首次结账将直接使用新版本')
    workspace.mkdir(parents=True);copy=workspace/'preview-root';shutil.copytree(root,copy)
    old=_metrics(copy,months)
    facts=yaml.safe_load(Path(reporting_facts).read_text(encoding='utf-8')) if reporting_facts else None
    if facts is not None:(copy/'config/reporting.yaml').write_text(yaml.safe_dump(facts,allow_unicode=True,sort_keys=False),encoding='utf-8')
    from core import reporting_facts as fact_service
    checked=queries.report_files.presentation_facts(copy)
    from core.contracts.period import month_last_day
    for month in months:
        for key in ('maturities','liquidity'):fact_service.applicable(checked,key,month_last_day(month))
    av.install(copy)
    exchange(copy, months[-1])
    after=_metrics(copy,months)
    for m in months:
        if old[m]['assets']!=after[m]['assets'] or old[m]['liabilities']!=after[m]['liabilities']:
            raise ValueError('更正预览意外改变了资产或负债，不能继续')
        if abs(after[m]['check'])>.011:raise ValueError('更正后的资产负债核对未通过')
    plan=dict(version=1,kind='historical_pnl_fixed_v2',root=str(root),expected_files=before,
        code_hashes=source_code,runtime=runtime,months=months,before=old,after=after,reporting_facts=facts)
    if maintenance_recovery.snapshot(root)!=before:raise ValueError('预览期间原账本发生变化，预览已作废')
    if code_hashes()!=source_code or runtime_fingerprint()!=runtime:raise ValueError('预览期间源码或运行依赖变化，预览已作废')
    save(workspace/'plan.json',plan)
    return plan


def rollback(root, state_path, *, root_binding=None):
    return maintenance_recovery.rollback(root, state_path, root_binding=root_binding, allow_running=True)


def apply(root, plan, backup_parent, close, *, root_binding=None, queries):
    roots, root, parent = maintenance_recovery.bind_for_execution(root,backup_parent,root_binding=root_binding)
    token=digest(plan)
    work=parent/token;state_path=work/'execution.json'
    with maintenance_recovery.locked_maintenance(root):
        if state_path.exists():
            state=json.loads(state_path.read_text(encoding='utf-8'))
            if state.get('status')=='complete' and maintenance_recovery.snapshot(root)==state['after']:
                return dict(unchanged=True,**state['result'])
            raise ValueError('存在未完成或已漂移的更正记录，请先核查恢复记录')
        if plan.get('version')!=1 or plan.get('kind')!='historical_pnl_fixed_v2' or roots.fresh_root(plan['root']).path!=root:
            raise ValueError('更正计划的账本或版本不匹配')
        if maintenance_recovery.snapshot(root)!=plan['expected_files'] or code_hashes()!=plan['code_hashes'] or runtime_fingerprint()!=plan.get('runtime'):
            raise ValueError('账本、更正源码或运行依赖与已审核预览不符，未执行')
        if active(root):raise ValueError('账本有任务运行，不能执行更正')
        work.mkdir(parents=True);backup=work/'before';shutil.copytree(root,backup)
        state=dict(status='running',root=str(root),backup=str(backup),before=plan['expected_files'],checkpoint=plan['expected_files'],completed_months=[])
        save(state_path,state)
        try:
            with maintenance_recovery.checked_maintenance(root,plan,backup,plan['expected_files'],state_path,state,digest_plan=digest,
                    code_check=lambda:code_hashes()==plan['code_hashes'],root_binding=roots):
                months=plan['months'];refunds=ar._capture_refunds(root,months)
                if plan.get('reporting_facts') is not None:
                    (root/'config/reporting.yaml').write_text(yaml.safe_dump(plan['reporting_facts'],allow_unicode=True,sort_keys=False),encoding='utf-8')
                av.install(root)
                exchange(root, months[-1])
                if _metrics(root,months)!=plan['after']:raise ValueError('实际更正与已审核逐月预览不符')
                state['checkpoint']=maintenance_recovery.snapshot(root);save(state_path,state)
                refreshed=[]
                for m in months:
                    refreshed+=ar._refresh_refunds(root,m,refunds, queries=queries)
                    close(root,m)
                    state['completed_months'].append(m);state['checkpoint']=maintenance_recovery.snapshot(root);save(state_path,state)
                after=maintenance_recovery.snapshot(root)
                indexes=validate_index_append(root,backup,state['before'],after)
                protected=[p for p in state['before'] if (p.startswith(('archives/','imports/')) and p not in indexes)
                    or p in ('prices.bean','accounts.bean','opening.bean','config/policy.yaml','config/policy-changes.yaml',
                             'config/rules.yaml','config/durables.yaml','ledger/fairvalue.bean','ledger/depreciation.bean')]
                if any(after.get(p)!=state['before'][p] for p in protected):raise ValueError('历史原件、政策或非本次计量内容发生变化，已撤回')
                es,errors,_=loader.load_file(str(root/'main.bean'))
                if errors:raise ValueError('更正后账本加载校验未通过')
                if _metrics(root,months)!=plan['after']:raise ValueError('重出报表后金额与预览不符')
                result=dict(version=2,months=months,backup=str(backup),plan_digest=token,
                            refund_rebindings=refreshed,metrics=plan['after'])
                state.update(status='complete',after=after,result=result);save(state_path,state)
                return result
        except BaseException as exc:
            state.update(status='rolling_back',error=type(exc).__name__,failed_after=maintenance_recovery.snapshot(root));save(state_path,state)
            try:
                failed=work/'failed-root';shutil.copytree(root,failed)
                state['failed_copy']=str(failed)
            except OSError as capture_error:
                state['failure_capture_error']=type(capture_error).__name__
            save(state_path,state)
            maintenance_recovery.restore_checkpoint(root, state_path, 'failed_after')
            raise
