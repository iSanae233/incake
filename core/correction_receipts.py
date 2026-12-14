""

from core.contracts import write_receipt as wire

COMMAND = 'correction.execute'


def scope(workspace_key, correction_id):
    return wire.scope(workspace_key, 'correction', correction_id)


def rejected_before_launch(root, correction_id, intent, error, *, records, identify_workspace):
    # Called under the same root lock as the attempted start. Once this
    # intent has a durable request, an exception is not proof of rejection.
    if error.status not in (400, 409):
        return None
    draft = records.load(root, correction_id)
    if (draft.get('_execute_request') or {}).get('key') == intent:
        return None
    return wire.receipt(scope(identify_workspace(root), correction_id), intent, COMMAND,
                        outcome='rejected', effect='none',
                        error=dict(code=error.code, detail=error.detail, field=error.field))


def read(root, correction_id, intent, *, records, identify_workspace):
    binding = scope(identify_workspace(root), correction_id)
    empty = dict(receipt_scope=binding, receipt=None, observation=None)
    if not intent:
        return empty
    draft = records.load(root, correction_id)
    request = draft.get('_execute_request') or {}
    execution = draft.get('_execution') or {}
    execution_id = execution.get('execution_id')
    if request.get('key') != intent or not execution_id:
        return empty
    if (draft.get('state') == 'completed' and execution.get('state') == 'completed'
            and execution.get('committed') is True and isinstance(execution.get('result'), dict)):
        revision = 'execution:' + execution_id
        metadata = (execution.get('accounting_effect') or {}).get('financial_changed') is False
        tags = (['corrections', 'vouchers'] if metadata else ['all'])
        result = wire.receipt(binding, intent, COMMAND, outcome='committed',
                              effect='metadata' if metadata else 'financial',
                              execution_id=execution_id, revision=revision,
                              invalidations=[wire.invalidation(tag, binding['ledger'], revision) for tag in tags])
        return dict(receipt_scope=binding, receipt=result, observation=wire.observation(binding, revision))
    error = execution.get('error')
    # Only the worker's sealed terminal failure or completed rollback proves
    # non-commit. A lost worker/lease or pending publication does not.
    if (draft.get('state') == 'failed' and execution.get('state') == 'failed'
            and execution.get('committed') is False and execution.get('finished_at')
            and execution.get('phase') in ('failed', 'rolled_back') and isinstance(error, dict)
            and error.get('code') and error.get('detail')):
        return {**empty, 'receipt': wire.receipt(binding, intent, COMMAND, outcome='rejected',
            effect='none', execution_id=execution_id,
            error=dict(code=error['code'], detail=error['detail'], field=error.get('field')))}


    run = records.started_execution(root, correction_id, execution_id,
                                   request.get('run_id') or execution.get('run_id'))
    if run is None:
        return empty
    effect = request.get('effect') if request.get('effect') in ('metadata', 'financial') else 'financial'
    return {**empty, 'receipt': wire.receipt(binding, intent, COMMAND, outcome='accepted',
                                             effect=effect, execution_id=execution_id)}
