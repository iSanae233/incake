"""Orchestrate admission, publication and recovery for a verified correction worker."""
from core import correction_basis
from core.contracts.errors import CorrectionError
from core.correction_commit import complete_committed
from core.correction_retention import finish_retention


def publish(root, cid, execution_id, *, ticket, queries, storage, receipts, clean_archives, publication_scope):
    """Publish through the exact live execution ticket under the root lock."""
    storage.verify_worker(ticket, root, cid, 'execute', execution_id)
    draft,plan=storage.plan_inputs(root,cid)
    if correction_basis.read_basis(root,draft,queries=queries)!=plan['basis']:
        raise CorrectionError('账本或程序已有变化，请重新预览',code='preview_stale',status=409)
    with storage.lock_workspace(root):
        storage.verify_worker(ticket, root, cid, 'execute', execution_id)
        draft,plan=storage.plan_inputs(root,cid)
        execution=draft.get('_execution') or {}
        if (draft['state']!='executing' or execution.get('committed')
                or execution.get('run_id') not in (None, ticket.run_id)
                or storage.publication_started(root,cid,execution_id)):
            raise CorrectionError('当前更正已进入其他阶段，请重新查看任务结果。',code='execution_ticket_lost',status=409)
        pv=draft['_preview']
        if not pv.get('can_execute') or pv.get('blockers'):
            first=(pv.get('blockers') or [{}])[0]
            raise CorrectionError(first.get('detail','请先解决预览中的阻塞再执行'),
                                  first.get('field'),first.get('code','preview_blocked'),409)
        if not plan.get('annotation_only') and (not draft['reason']['confirmed'] or draft['reason']['code'] is None):
            raise CorrectionError('请先确认本次更正原因','reason')
        if not storage.candidate_matches(root,draft,plan):
            raise CorrectionError('预览产物已有变化，未执行更正',code='preview_stale',status=409)
        with publication_scope(root):
            if correction_basis.read_basis(root,draft,queries=queries)!=plan['basis']:
                raise CorrectionError('账本已有变化，请重新预览',code='preview_stale',status=409)
            storage.install(root,cid,execution_id,draft,plan,ticket=ticket)
            complete_committed(root,cid,execution_id,receipts)
    return finish_retention(root,cid,execution_id,queries=queries,receipts=receipts,clean_archives=clean_archives)


def restore(root, cid, execution_id, *, ticket, storage, receipts, publication_scope):
    """Explicit recovery restores the owned WAL or finishes its durable receipt."""
    with storage.lock_workspace(root):
        with publication_scope(root):
            restored = storage.restore(root,cid,execution_id,ticket=ticket)
            if not restored:
                complete_committed(root, cid, execution_id, receipts)
    return restored
