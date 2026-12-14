"""Correction draft, durable completion and history record I/O."""
from pathlib import Path
import uuid

from core.adapters import run_records
from core.adapters.correction_draft_file import ID, _draft_path, draft_revision, read_draft
from core.adapters.json_files import atomic_json, read_json, stamp
from core.adapters.legacy_read_identity import root_key
from core.contracts.errors import CorrectionError
from core.domain.correction_status import allowed_actions, public, summary
from core.contracts.operation_paths import CORRECTION_ACTIVE as ACTIVE, CORRECTION_PUBLISHING as PUBLISHING



def load(root,cid):
    value=read_draft(root,cid)
    execution=value.get('_execution')
    lease=read_json(Path(root)/ACTIVE)
    lease_for_this=lease if lease and lease.get('correction_id')==cid else None
    starting=bool(value.get('_task_pending') and value.get('_starting_owner') and run_records.identity_alive(value['_starting_owner']))
    if execution:
        if (not execution.get('run_id') and lease_for_this and lease_for_this.get('kind')=='execute'
                and lease_for_this.get('identity')==execution['execution_id'] and lease_for_this.get('run_id')):
            execution['run_id']=lease_for_this['run_id']
        commit=read_json(Path(root)/'corrections/executions'/execution['execution_id']/'commit.json')
        marker=read_json(Path(root)/PUBLISHING)
        owned=bool(marker and marker.get('correction_id')==cid and marker.get('execution_id')==execution['execution_id'])
        if commit:
            execution.update(committed=True,result=execution.get('result') or commit['result'],finished_at=execution.get('finished_at') or commit['at'])
            if commit.get('accounting_effect') is not None:execution['accounting_effect']=commit['accounting_effect']
            if owned:execution['phase']='publishing'
            else:
                value['state']='completed';execution['state']='completed'
        if owned:
            alive=lease_alive(root,lease_for_this)
            value['state']='executing' if alive else 'recovery_required'
            execution['state']=value['state']
            if not alive:value['_task_pending']=False
        elif not commit and value['state']=='executing' and not starting and not lease_alive(root,lease_for_this):
            wal=read_json(Path(root)/'corrections/executions'/execution['execution_id']/'wal.json')
            value['state']='recovery_required' if wal and wal.get('phase')!='rolled_back' else 'failed'
            execution['state']=value['state'];value['_task_pending']=False
            value['error']=value.get('error') or dict(code='execution_interrupted',detail='上次执行未完成，请核对状态后恢复或重新预览。')
    if value['state']=='previewing' and not starting and (not lease_for_this or not lease_alive(root,lease_for_this)):
        if value.get('_worker_outcome')=='ready' and (value.get('_preview') or {}).get('preview_id')==value.get('_preview_identity'):
            value['state']='ready'
        else:
            value['state']='draft' if value.get('_worker_cancelled') else 'failed'
            value['error']=value.get('error') or dict(code='preview_interrupted',detail='上次预览已结束但未完成，请重新预览。')
        value['_task_pending']=False
    if not lease_for_this and not starting:value['_task_pending']=False
    return value



def owned_marker(root,cid,execution_id):
    marker=read_json(Path(root)/PUBLISHING)
    return bool(marker and marker.get('correction_id')==cid and marker.get('execution_id')==execution_id)



def lease_alive(root,lease):
    if not lease:return False
    if lease.get('worker_pid'):return run_records.identity_alive(lease)
    if lease.get('owner_pid'):
        return run_records.identity_alive(dict(worker_pid=lease['owner_pid'],worker_started=lease.get('owner_started')))
    return bool(run_records.live_record(root)) if lease.get('run_id') else True



def save(root, draft):
    # Revision is a draft content lock, not the financial root watermark.
    draft['revision']=draft_revision(draft)
    atomic_json(_draft_path(root,draft['id']),draft)
    return draft



def _all(root):
    values=[]
    for p in sorted((Path(root)/'corrections/drafts').glob('cor-*.json')):
        d=read_json(p)
        if d and d.get('_root')==root_key(root):values.append(d)
    return sorted(values,key=lambda d:d['created_at'],reverse=True)



def list_payload(root, cursor=None, limit=30):
    try:limit=max(1,min(100,int(limit)))
    except (TypeError,ValueError):raise CorrectionError('请选择有效的列表数量','limit') from None
    rows=_all(root);offset=0
    if cursor:
        indices=[i+1 for i,d in enumerate(rows) if d['id']==cursor]
        if not indices:raise CorrectionError('列表位置已变化，请重新读取','cursor','conflict',409)
        offset=indices[0]
    selected=rows[offset:offset+limit]
    return dict(items=[summary(d) for d in selected],next_cursor=selected[-1]['id'] if offset+limit<len(rows) else None)



def history(root,cid):
    return read_json(Path(root)/'corrections/history'/(cid+'.json'),[])



def event(root,cid,kind,detail,*,event_id=None,**extra):
    events=history(root,cid)
    if event_id:
        previous=next((e for e in events if e['event_id']==event_id),None)
        if previous:return previous
    item=dict(event_id=event_id or 'ev-'+uuid.uuid4().hex,at=stamp(),kind=kind,detail=detail,**extra)
    events.append(item);atomic_json(Path(root)/'corrections/history'/(cid+'.json'),events)
    return item



def detail(root,cid):
    draft=load(root,cid)
    return dict(correction=public(draft),preview=draft.get('_preview'),execution=draft.get('_execution'),
                history=history(root,cid),allowed_actions=allowed_actions(draft))

