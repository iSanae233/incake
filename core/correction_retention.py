"""Retention following a durable correction receipt, independent of rollback."""


def finish_retention(root,cid,execution_id,*,queries,receipts,clean_archives):
    with receipts.committed_retention(root,cid,execution_id) as (draft,plan):
        execution=draft['_execution']
        result=execution['result']
        try:
            retention=(clean_archives(root,[item['month'] for item in result['archives']],
                                             queries=queries, approved_plan=(draft.get('_preview') or {}).get('retention'))
                       if not plan.get('annotation_only') else dict(pending=[],reclaimed=[],kept=[]))
            result.update(retention=retention,retention_pending=bool(retention['pending']))
        except Exception:
            result['retention_pending']=True
        execution.update(phase='completed',result=result)
        return execution
