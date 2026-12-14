""
from pathlib import Path
import os
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core import correction_execution as execution
from core.contracts.operation_paths import CORRECTION_ACTIVE, CORRECTION_PUBLISHING
from core.composition import correction_release as correction_publication
from core.adapters import correction_records as records, json_files
from core.adapters.correction_artifacts import refund_context
from core.contracts.errors import CorrectionError
from core.contracts.period import correction_month
from core.contracts.legacy_hash import correction_digest
from core.adapters.root_lock import locked_workspace
from core.adapters.correction_candidate import CandidateWorkspace
from core.adapters.correction_ticket import CorrectionTicket
from core.adapters.root_binding import FileRootBinding
from core.application.execution_context import bind_execution
from core.composition.execution_context import candidate_runner
from core.composition.ledger_queries import queries
from core.composition import entry_updates
from core.composition.review_writes import review_files
from core.composition.archive_retention import prepare_correction_retention
from core.composition.correction_measurements import inspect_at, policy_runtime_for


def _explicit_asset_decisions(draft, month):
    from core.domain.correction_intent import execution_draft
    from core.domain.review_decisions import acquisition_intent

    return {identity for op in execution_draft(draft)['operations']
            if op['type'] == 'queue_decisions' and op['month'] == month
            for identity, decision in op['decisions'].items() if acquisition_intent(decision)}


def _qualify_candidate_posting(root, month, *, acquisition_permit=None, only_items=None):
    from core.application import durable_pricing
    from core.application.saved_review import saved_queue
    from core.review_query import unresolved_count

    def pending_valuation(after_fetch=False):
        document = saved_queue(root, month)
        pending = []
        if unresolved_count(document, root=root, refund_files=queries.refund_files, pending_valuation=pending):
            detail = ('本月确认清单已有变化，请核对后重新预览。' if after_fetch else
                      '本月还有未确认的账单，请在本批整理确认后再预览发行。')
            raise CorrectionError(detail, code='queue_unresolved', status=409, month=month)
        return document, pending

    document, pending = pending_valuation()
    if not pending:
        return
    if acquisition_permit is not None and (only_items is None or any(item['id'] in only_items for item in pending)):
        from core.adapters.market_quotes import fetch_fiat_acquisition
        from core.application import month_inputs

        month_inputs.require_current_extraction(root, month)
        month_inputs.require_source_stage(root, month, 'apply', queries=queries)
        durable_pricing.complete(root, month, files=review_files, queries=queries,
                                 fetch=fetch_fiat_acquisition, candidate_permit=acquisition_permit,
                                 only_items=only_items)
        document, pending = pending_valuation(after_fetch=True)
    if pending:
        required = durable_pricing.pending_requests(root, month, document, queries=queries,
                                                     item_ids={item['id'] for item in pending})
        labels = {'month_end': '月末', 'transaction_date': '交易日'}
        pairs = '；'.join(f'{day} {currency}/{base} {labels[basis]}' for day, currency, base, basis in sorted(required))
        detail = (f'未取得可靠汇率（{pairs}）。购置确认已保留，可重新预览。' if pairs else
                  f'{month} 有 {len(pending)} 笔购置或预付缺少可靠历史汇率。确认已保留，可重新预览。')
        raise CorrectionError(detail, code='acquisition_quote_missing', status=409, month=month)


def _report_candidate_failure(root, error):
    path = Path(os.environ.get('LEDGER_CANDIDATE_FAILURE', ''))
    if (error.code in ('acquisition_quote_missing', 'queue_unresolved') and path.name == 'failure.json'
            and path.parent.parent == root.parent and path.parent.name.startswith('.candidate-result-')):
        json_files.atomic_json(path, dict(code=error.code, month=error.extra['month'], detail=error.detail))


def main():
    roots = FileRootBinding()
    if len(sys.argv)==4 and sys.argv[1]=='candidate':
        import re
        root=roots.fresh_root(os.environ['LEDGER_ROOT']).path
        origin=roots.fresh_root(os.environ['LEDGER_CORRECTION_ORIGIN']).path
        preview_id=sys.argv[2]
        if not re.fullmatch(r'pv-[0-9a-f]{32}',preview_id) or root!=origin/'corrections/previews'/preview_id/'candidate':
            raise CorrectionError('候选账本路径与有效预览不一致',code='invalid_execution_ticket',status=409)
        ticket=CorrectionTicket(origin,json_files.read_json(origin/CORRECTION_ACTIVE,{}).get('correction_id'),'preview',preview_id,os.environ.get('LEDGER_RUN_ID'),os.environ.get('LEDGER_WRITE_LEASE'),candidate_child=True,root_binding=roots).wait_ready()
        lease=json_files.read_json(origin/CORRECTION_ACTIVE)
        if not lease or lease.get('kind')!='preview' or lease.get('identity')!=preview_id:
            raise CorrectionError('预览任务已经失效',code='invalid_execution_ticket',status=409)
        month,stage=sys.argv[3].split(':')
        correction_month(month)
        if stage not in ('apply','close'):raise CorrectionError('候选阶段无效')
        from scripts import monthly_runtime as monthly
        from core import correction_refunds,month_state
        from core.application import market_correction
        from core.application.saved_review import saved_queue
        draft = records.load(origin, ticket.cid)
        supplemental = execution.adopted_extractions(draft)
        review_month = market_correction.requested_month(draft)
        state=refund_context(root.parent)
        docs={m:saved_queue(root,m) for m in month_state.known_months(root)}
        with queries.scopes.identity_scope(root,origin),ticket.scope(root) as permit,correction_refunds.scoped(root,state.get('live_months',[]),docs):
            if stage == 'apply':
                explicit = _explicit_asset_decisions(draft, month)
                adopt_source = month in supplemental
                expected = supplemental.get(month)
                if explicit and not adopt_source:
                    expected = execution.approved_extraction_revision(origin, month, queries=queries)
                may_price = expected and queries.correction_facts.extraction_revision(root, month) == expected
                try:
                    _qualify_candidate_posting(root, month, acquisition_permit=permit if may_price else None,
                                               only_items=None if adopt_source else explicit)
                except CorrectionError as exc:
                    _report_candidate_failure(root, exc)
                    raise
            context = bind_execution(root, Path(__file__).resolve().parents[1], month, stage,
                                     os.environ.get('LEDGER_RUN_ID'), origin, roots=roots)
            pricing_months = set(supplemental) | ({review_month} if review_month else set())
            historical_prices = stage == 'close' and pricing_months and month >= min(pricing_months)
            monthly.execute(context, offline=True, supplemental_fx_permit=permit if historical_prices else None)
        return 0
    if len(sys.argv)!=4 or sys.argv[1] not in ('preview','execute','recover'):
        raise CorrectionError('更正任务参数不完整')
    kind,cid,identity=sys.argv[1:]
    root=roots.fresh_root(os.environ['LEDGER_ROOT']).path
    run_id=os.environ.get('LEDGER_RUN_ID')
    lease=json_files.read_json(root/CORRECTION_ACTIVE)
    if not run_id or not lease or (lease['kind'],lease['identity'],lease['correction_id'])!=(kind,identity,cid):
        raise CorrectionError('此任务没有当前账本的有效执行票据',code='invalid_execution_ticket',status=409)
    ticket=CorrectionTicket(root,cid,kind,identity,run_id,os.environ.get('LEDGER_WRITE_LEASE'),root_binding=roots).wait_ready()
    print('正在计算更正影响…' if kind=='preview' else '正在发行更正结果…' if kind=='execute' else '正在恢复更正记录…',flush=True)
    try:
        if kind=='preview':
            from core.close_archive import finalize_candidate_prior_error
            from scripts.monthly_runtime import issue_policy_candidate

            run_candidate = candidate_runner(root, identity, Path(__file__).resolve().parents[1], run_id, roots=roots)
            policy_runtime = policy_runtime_for(issue_policy_candidate)
            result=execution.preview(
                root, cid, identity, candidate_workspace=CandidateWorkspace(root, cid, identity, ticket),
                run_candidate=run_candidate, queries=queries, inspect_precision=inspect_at,
                load_draft=records.load, entry_operations=entry_updates, prepare_retention=prepare_correction_retention,
                prepare_interim=correction_publication.prepare_interim, review_files=review_files,
                policy_runtime=policy_runtime, finalize_material_error=finalize_candidate_prior_error,
            )
            with locked_workspace(root):
                d=records.load(root,cid)
                if d['state']=='cancelled':return
                active=json_files.read_json(root/CORRECTION_ACTIVE,{})
                if active.get('identity')!=identity or active.get('run_id')!=run_id or d.get('_preview_identity')!=identity:
                    raise CorrectionError('这份预览已被新的任务替代，未覆盖当前草稿',code='execution_ticket_lost',status=409)
                d.update(state='previewing',error=None,updated_at=json_files.stamp(),_worker_outcome='ready')
                d['_preview']=result;records.save(root,d)
        elif kind=='execute':
            correction_publication.publish(root, cid, identity, ticket=ticket, queries=queries)
        else:
            with locked_workspace(root):
                restored = correction_publication.restore(root, cid, identity, ticket=ticket)
                d=records.load(root,cid)
                if not restored:
                    correction_publication.finish_retention(root,cid,identity,queries=queries)
                else:
                    d.update(state='failed',error=dict(code='execution_rolled_back',detail='已恢复到执行前记录，请重新预览。'),updated_at=json_files.stamp())
                    d['_execution'].update(state='failed',phase='rolled_back',committed=False,finished_at=json_files.stamp(),
                                           error=dict(code='execution_rolled_back',detail='已核实恢复到执行前记录'))
                    records.save(root,d)
                records.event(root,cid,'execution_recovered','已核实并完成中断恢复',event_id='ev-'+correction_digest([identity,'recovered'])[:32])
        print('预览已完成' if kind=='preview' else '更正处理已完成',flush=True)
    except BaseException as exc:
        with locked_workspace(root):
            d=records.load(root,cid)
            active=json_files.read_json(root/CORRECTION_ACTIVE,{})
            if active.get('identity')!=identity or active.get('run_id')!=run_id:return 1
            recovery=(root/CORRECTION_PUBLISHING).exists()
            if d['state']!='cancelled':
                committed=(d.get('_execution') or {}).get('committed',False)
                execution_state=d.get('_execution') or {}
                wal=json_files.read_json(root/'corrections/executions'/str(execution_state.get('execution_id',''))/'wal.json') if kind!='preview' else None
                recovery=recovery or bool(wal and wal.get('phase')!='rolled_back' and not committed)
                d.update(state='executing' if recovery else 'completed' if committed else 'previewing' if kind=='preview' else 'failed',updated_at=json_files.stamp(),
                         _worker_outcome='failed',
                         error=dict(code=getattr(exc,'code','correction_task_failed'),detail=str(exc),phase=kind,
                            **({'field':exc.field} if getattr(exc,'field',None) else {}),
                            **{key:value for key,value in getattr(exc,'extra',{}).items()
                               if key in ('confirmation_target','current_ref','options','month','asset_id')}))
                if kind!='preview' and not recovery and not committed:
                    execution_state.update(state='failed',phase='rolled_back' if wal else 'failed',finished_at=json_files.stamp(),error=d['error'])
                if committed and (d.get('_execution') or {}).get('result'):
                    d['_execution']['result']['retention_pending']=True
                records.save(root,d)
                records.event(root,cid,'execution_failed' if kind!='preview' else 'preview_failed',
                        '未完成：'+getattr(exc,'detail','执行被中断或遇到存储问题，请保留记录并核查。'))
                if kind=='preview':
                    from core.adapters.correction_task_records import discard_preview
                    discard_preview(root,d)
        print('[debug] '+type(exc).__name__+': '+str(exc),flush=True)
        return 1
    return 0


if __name__=='__main__':
    raise SystemExit(main())
