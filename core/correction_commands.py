"""Draft task admission and owned preview/execute/recovery transitions."""
from datetime import date
import uuid

from core.domain.correction_status import allowed_actions, public
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import correction_digest as digest


REASONS = {'omitted': '补记遗漏', 'wrong_category': '更正类别', 'wrong_manual_value': '更正手工记录',
           'duplicate': '处理重复记账', 'adjustment': '调整分录', 'other': '其他原因', 'material_prior_error': '重大前期差错'}


def _check_request(body,allowed):
    if not isinstance(body,dict) or set(body)-allowed:
        raise CorrectionError('请检查更正操作内容')
    key=body.get('idempotency_key')
    if not isinstance(key,str) or not 1<=len(key)<=200:
        raise CorrectionError('请重新发起这次操作','idempotency_key')
    return key



def _start(root,draft,kind,identity,*,run_actions,records,start_worker,protection):
    protection.require(root,write=True)
    if records.running(root):raise CorrectionError('已有账务任务正在运行，请等它结束','state','busy',409)
    month=min(draft['months'] or (draft.get('_legacy') or {}).get('months') or [str(date.today())[:7]])
    return start_worker(root,draft,kind,identity,month,run_actions=run_actions,publication_scope=protection.owner)


def start_preview(root,cid,body,*,run_actions,records,start_worker,protection):
    key=_check_request(body,{'revision','idempotency_key'})
    with records.lock(root) as root:
        d=records.load(root,cid)
        if d.get('_preview_request',{}).get('key')==key:
            old=d['_preview_request']
            if old['body']!=digest(body):raise CorrectionError('这次预览内容已经改变','idempotency_key','conflict',409)
            return dict(correction_id=cid,state=d['state'],run=records.read_run(root,old['run_id']))
        protection.require(root, write=True)
        d=records.load(root,cid)
        if body.get('revision')!=d['revision']:
            raise CorrectionError('草稿已有变化，请重新读取','revision','conflict',409,current=public(d))
        if 'preview' not in allowed_actions(d):raise CorrectionError('当前批次不能预览','state','busy',409)
        preview_id='pv-'+uuid.uuid4().hex
        records.discard_preview(root,d)
        d.update(state='previewing',error=None,updated_at=records.timestamp(),_task_pending=True)
        records.mark_starting(d)
        d.pop('_worker_outcome',None)
        d['_preview_identity']=preview_id
        records.save(root,d)
        try:run=_start(root,d,'preview',preview_id,run_actions=run_actions,records=records,start_worker=start_worker,protection=protection)
        except BaseException:
            d.update(state='draft',_task_pending=False);d.pop('_starting_owner',None);records.save(root,d);raise
        d['_preview_request']=dict(key=key,body=digest(body),run_id=run['run_id'])
        d.pop('_starting_owner',None)
        records.save(root,d)
        return dict(correction_id=cid,state=d['state'],run=run)



def start_execute(root, cid, body, *, read_basis, run_actions, records, start_worker, protection):
    ""

    key=_check_request(body,{'revision','preview_id','preview_token','confirmed','idempotency_key'})
    with records.lock(root) as root:
        d=records.load(root,cid)
        if d.get('_execute_request',{}).get('key')==key:
            old=d['_execute_request']
            if old['body']!=digest(body):raise CorrectionError('这次执行内容已经改变','idempotency_key','conflict',409)
            execution=d.get('_execution')
            if execution and execution['committed']:
                return dict(correction_id=cid,execution_id=execution['execution_id'],state=d['state'],execution=execution),200
            run=records.started_execution(root,cid,execution['execution_id'],old.get('run_id') or execution.get('run_id'))
            if run is None:raise CorrectionError('上次启动尚未成立，请重新读取状态并重新预览。',code='execution_interrupted',status=409,current=public(d))
            return dict(correction_id=cid,execution_id=execution['execution_id'],state=d['state'],run=run),202
        protection.require(root, write=True)
        d=records.load(root,cid)
        if body.get('revision')!=d['revision'] or d['state']!='ready':
            raise CorrectionError('请重新读取草稿及预览结果','revision','preview_stale',409,current=public(d))
        pv=d.get('_preview') or {}
        if body.get('confirmed') is not True:
            raise CorrectionError('请确认更正原因和预览结果','reason')
        if not pv.get('can_execute') or pv.get('blockers'):
            first=(pv.get('blockers') or [{}])[0]
            raise CorrectionError(first.get('detail','请先解决预览中的阻塞再执行'),first.get('field'),first.get('code','preview_blocked'),409)
        if body.get('preview_id')!=pv.get('preview_id') or body.get('preview_token')!=pv.get('preview_token'):
            raise CorrectionError('请重新预览后再确认执行','preview_token','preview_stale',409)
        plan=records.validated_plan(root,d)
        if not plan.get('annotation_only') and (not d['reason']['confirmed'] or d['reason']['code'] is None):
            raise CorrectionError('请确认更正原因和预览结果','reason')
        if read_basis(root,d)!=plan['basis']:
            raise CorrectionError('账本或程序已有变化，请重新预览','preview_token','preview_stale',409)
        effect = 'metadata' if plan.get('annotation_only') else 'financial'
        execution_id='ce-'+uuid.uuid4().hex
        d.update(state='executing',error=None,updated_at=records.timestamp(),_task_pending=True)
        records.mark_starting(d)
        d['_execution']=dict(execution_id=execution_id,run_id=None,state='executing',phase='validating',
                             committed=False,started_at=records.timestamp(),finished_at=None,result=None,error=None,
                             accounting_effect=dict(reapply_months=[],reissue_months=[],notice=None,financial_changed=False))
        # Durable request identity precedes launch. A later draft-file reader
        # must not turn an accepted job into an unknown, non-idempotent 500.
        d['_execute_request']=dict(key=key,body=digest(body),run_id=None,effect=effect)
        records.save(root,d)
        try:run=_start(root,d,'execute',execution_id,run_actions=run_actions,records=records,start_worker=start_worker,protection=protection)
        except Exception:
            run=records.started_execution(root,cid,execution_id)
            if run is None:
                d.update(state='ready',_task_pending=False);d.pop('_starting_owner',None);d.pop('_execute_request',None);records.save(root,d)
                raise
        d['_execution']['run_id']=run['run_id']
        d['_execute_request']=dict(key=key,body=digest(body),run_id=run['run_id'],effect=effect)
        d.pop('_starting_owner',None)
        try:
            records.save(root,d)
            message=('已确认保存本批备注' if plan.get('annotation_only') else
                '已确认预览并开始更正：'+REASONS[d['reason']['code']]+('；'+d['reason']['text'] if d['reason']['text'] else ''))
            records.append_event(root,cid,'execution_started',message,months=d['months'])
        except OSError:


            pass
        return dict(correction_id=cid,execution_id=execution_id,state='executing',run=run),202



def start_recover(root,cid,body,*,run_actions,records,start_worker,protection):
    key=_check_request(body,{'execution_id','idempotency_key'})
    with records.lock(root) as root:
        d=records.load(root,cid);ex=d.get('_execution')
        if not ex or body.get('execution_id')!=ex['execution_id']:
            raise CorrectionError('恢复记录与当前批次不一致','execution_id','conflict',409)
        if d.get('_recover_request',{}).get('key')==key:
            old=d['_recover_request']
            if old['body']!=digest(body):raise CorrectionError('这次恢复信息已变化','idempotency_key','conflict',409)
            return dict(correction_id=cid,execution_id=ex['execution_id'],state=d['state'],run=records.read_run(root,old['run_id']))
        if d['state']!='recovery_required':raise CorrectionError('当前批次没有需要恢复的执行','state','conflict',409)
        records.prepare_recovery(root,cid)
        if records.running(root):raise CorrectionError('任务仍在运行，请等待结束','state','busy',409)
        d['_task_pending']=True
        with protection.owner(root):
            records.clear_recovery_lease(root)
            run=_start(root,d,'recover',ex['execution_id'],run_actions=run_actions,records=records,start_worker=start_worker,protection=protection)
        d['_recover_request']=dict(key=key,body=digest(body),run_id=run['run_id'])
        records.save(root,d)
        return dict(correction_id=cid,execution_id=ex['execution_id'],state=d['state'],run=run)



def cancel(root,cid,body,*,run_actions,records,protection):
    if not isinstance(body,dict) or set(body)!={'revision'}:
        raise CorrectionError('请重新读取更正草稿后再取消','revision')
    with records.lock(root) as root:
        d=records.load(root,cid)
        if body['revision']!=d['revision']:raise CorrectionError('草稿已有变化','revision','conflict',409)
        if 'cancel' not in allowed_actions(d):raise CorrectionError('执行中或已完成的批次不能取消','state','conflict',409)
        if d['state']=='previewing':
            rid=(d.get('_preview_request') or {}).get('run_id')
            if rid and (records.read_run(root,rid) or {}).get('running'):run_actions.cancel(root,rid)
        records.discard_preview(root,d)
        d.update(state='cancelled',updated_at=records.timestamp());records.save(root,d)
        records.append_event(root,cid,'draft_cancelled','已放弃更正草稿，未修改正式账本')
        return dict(correction=public(d))

