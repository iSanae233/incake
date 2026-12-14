"""Correction lease matching and final draft-state rules without I/O."""


def matches_draft(lease, draft):
    kind = lease.get('kind')
    request_key = {'preview':'_preview_request', 'execute':'_execute_request',
                   'recover':'_recover_request'}.get(kind)
    if request_key is None:
        return False
    intended = (draft.get('_preview_identity') if kind == 'preview' else
                (draft.get('_execution') or {}).get('execution_id'))
    run_id = (draft.get(request_key) or {}).get('run_id')
    return lease.get('identity') == intended and (not run_id or run_id == lease.get('run_id'))


def settled(draft, lease, *, recovery_required, cancelled, updated_at):
    updated = {**draft, '_task_pending': False}
    if recovery_required:
        updated.update(state='recovery_required', error={
            'code':'correction_recovery_required', 'detail':'发行被中断，请先完成恢复。',
        })
        return updated

    if updated['state'] != 'cancelled':
        if lease['kind'] == 'preview':
            revision = lease.get('draft_revision')
            if not revision or revision == updated['revision']:
                ready = updated.get('_worker_outcome') == 'ready' and updated.get('_preview')
                updated['state'] = 'draft' if cancelled else 'ready' if ready else 'failed'
        else:
            updated['state'] = 'completed' if (updated.get('_execution') or {}).get('committed') else 'failed'
    updated['updated_at'] = updated_at
    if updated['state'] == 'failed' and not updated.get('error'):
        updated['error'] = {'code':'correction_task_failed', 'detail':'任务未完成，正式账务未发生改变。'}
    return updated
