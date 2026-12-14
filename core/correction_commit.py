"""Finish a checked correction receipt and record its financial events."""
import copy

from core.contracts.legacy_hash import correction_digest as digest


def complete_committed(root,cid,execution_id,receipts):
    with receipts.checked_commit(root,cid,execution_id) as log:
        committed,draft,plan = log.committed,log.draft,log.plan
        execution = draft['_execution']
        execution.update(state='completed',phase='committed',committed=True,finished_at=committed['at'],
                         result=committed['result'],error=None)
        if committed.get('accounting_effect') is not None:execution['accounting_effect']=committed['accounting_effect']
        draft.update(state='completed',error=None)
        log.save(execution)
        for item in plan['preview']['operations']:
            log.event('correction_applied','已保存本批备注' if plan.get('annotation_only') else '已确认更正并发行',**item,months=plan['months'],archives=plan['archives'],
                    event_id='ev-'+digest([execution_id,item['operation_id']])[:32])
        latest={}
        for change in plan.get('ref_changes',[]):
            key=(change['month'],change['entry_id'])
            if key not in latest:latest[key]=copy.deepcopy(change)
            else:latest[key]['after']=change['after']
        for (month,identity),change in latest.items():
            log.event('refund_reference_rebound',
                    f'已重新核对{month}该笔退款的原单依据，未改变其原始资金收付事实。',
                    before=dict(refund_entry_id=identity,original=change['before']),
                    after=dict(refund_entry_id=identity,original=change['after']),months=[month,change['after']['month']],
                    event_id='ev-'+digest([execution_id,month,identity,'refund_reference'])[:32])
        for row in (draft.get('_legacy') or {}).get('changes',[]):
            log.event('legacy_changes_adopted','已整理本月原有待发行改动，未重复新增原有分录。',
                    months=[row['month']],before=dict(changes=[{k:v for k,v in change.items() if k.startswith('before') or k in ('type','entry_id','field')} for change in row['changes']]),
                    after=dict(changes=[{k:v for k,v in change.items() if k.startswith('after') or k in ('type','entry_id','field')} for change in row['changes']]),
                    event_id='ev-'+digest([execution_id,row['month'],'legacy_pending'])[:32])
        return execution
