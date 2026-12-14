"""Finite issued-report retention, explicit pins and reclaimed-version proof."""
from core.contracts.admission import current_target_permit
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import correction_digest
from core.contracts.period import MONTH, correction_month


KEEP = 3
DEPENDENCY_BLOCKED = 'retention_dependency_blocked'


def _pending_rows(slot):
    """Old journals recorded only the month's failure reason."""
    if not slot:
        return {}
    legacy_blocked = slot.get('code') == DEPENDENCY_BLOCKED
    return {
        item['archive']: dict(item, dependency_blocked=item.get('dependency_blocked', legacy_blocked))
        for item in slot.get('remaining', [])
    }


def _queue(rows, items, *, blocked):
    """A reused name cannot authorize a different watermark over saved work."""
    admitted = {}
    for item in items:
        name = item['archive']
        previous = rows.get(name)
        if previous is not None and previous['watermark'] != item['watermark']:
            continue
        rows[name] = dict(month=item['month'], archive=name, watermark=item['watermark'],
                          dependency_blocked=blocked)
        admitted[name] = rows[name]
    return list(admitted.values())


def _set_pending(state, month, rows):
    if not rows:
        state.pop(month, None)
        return
    blocked = any(item['dependency_blocked'] for item in rows.values())
    state[month] = dict(
        remaining=list(rows.values()),
        code=DEPENDENCY_BLOCKED if blocked else 'retention_pending',
        detail='依赖依据尚未完整，相关旧版已保守保留。' if blocked else '部分旧版本回收尚未完成，可稍后重试。',
    )


def revision(root,*,files):
    months={row['month'] for row in files.archives(root)}
    months.update(files.indexed_months(root))
    return correction_digest(dict(root=files.workspace_key(root),months={m:files.versions(root,m) for m in sorted(months)},
                         pending=files.pending(root)))


def plan(root,months,*,files):
    keep=[];reclaim=[]
    for month in sorted(set(months)):
        doc=files.versions(root,month)
        available=files.archives(root,month)
        names={r['archive'] for r in available[-KEEP:]}
        names.update(a for a,v in doc['versions'].items() if v.get('pinned') and not v.get('reclaimed'))
        current=available[-1]['archive'] if available else None
        for row in available:
            target=keep if row['archive'] in names else reclaim
            item=dict(month=month,archive=row['archive'],watermark=row['watermark'])
            if target is keep:
                item['reason']='current' if row['archive']==current else 'pinned' if doc['versions'][row['archive']].get('pinned') else 'recent'
            target.append(item)
    return dict(policy=dict(keep_recent=KEEP),complete=not reclaim,keep=keep,reclaim=reclaim,dependency_actions=[])


def prepare_correction_retention(root,months,*,queries,files,preserve=None):
    """Materialize proofs and pending retention only in an admitted candidate."""
    current_target_permit(root)
    with files.lock(root) as root:
        for month, predecessor in (preserve or {}).items():
            # The edition used for comparison and the original issue must
            # survive future retention runs. Publish their pins with the new edition.
            available = {row['archive'] for row in files.archives(root, month)}
            for name in sorted({predecessor} | (available & {'v1'})):
                files.pin(root, month, name, True)
        return _prepare(root,months,queries=queries,files=files)


def _prepare(root,months,*,queries,files):
    result=plan(root,months,files=files)
    reclaim=result['reclaim']
    if reclaim:
        targets={(r['month'],r['archive']) for r in reclaim}
        actions=[]
        try:
            for parent in files.archives(root):
                if (parent['month'],parent['archive']) in targets:continue
                for prior,name in _bindings(root,parent['month'],parent['archive'],files=queries.report_files).items():
                    if (prior,name) in targets:
                        actions.append(dict(kind='comparison',owner=dict(month=parent['month'],archive=parent['archive']),
                                            source=dict(month=prior,archive=name),status='ready',detail='已冻结有限比较期与原有可用明细'))
            _ensure_contexts(root,reclaim,queries=queries,files=files)
            from core import refund_retention
            refund_retention.materialize_retention_proofs(root,reclaim,queries=queries,extend_proofs=files.extend_refund_proofs)
        except Exception:
            for action in actions:action.update(status='blocked',detail='比较期或原单依据未完整，保守保留相关旧版')
            result['keep'].extend(dict(v,reason='dependency_blocked') for v in reclaim)
            result['reclaim']=[]
        result.update(complete=True,dependency_actions=actions)
    state=files.pending(root)
    for month in months:
        rows = _pending_rows(state.get(month, {}))
        scheduled = (v for v in result['reclaim'] if v['month'] == month)
        blocked = (v for v in result['keep'] if v['month'] == month and v['reason'] == 'dependency_blocked')
        _queue(rows, scheduled, blocked=False)
        _queue(rows, blocked, blocked=True)
        _set_pending(state, month, rows)
    if state:
        files.save_pending(root,state)
    return result


def payload(root,month=None,include_reclaimed=False,*,files):
    if month:correction_month(month)
    available=files.archives(root,month)
    latest={r['month']:r['archive'] for r in available}
    indexed = files.indexed_months(root)
    months=sorted({r['month'] for r in available}|(indexed & {month} if month else indexed))
    state=files.pending(root)
    token=revision(root,files=files);pending=[];warnings=[];out=[]
    for m in months:
        doc=files.versions(root,m);actual={r['archive']:r for r in available if r['month']==m}
        blocked = {name for name, row in _pending_rows(state.get(m, {})).items() if row['dependency_blocked']}
        for name,v in sorted(doc['versions'].items(),key=lambda p:int(p[0][1:])):
            reclaimed=v.get('reclaimed',False)
            if name not in actual and not (include_reclaimed and reclaimed):continue
            current=latest.get(m)==name and not reclaimed
            pin=bool(v.get('pinned'))
            reason='reclaimed' if reclaimed else 'current' if current else 'pinned' if pin else 'dependency_blocked' if name in blocked else 'recent'
            row=dict(actual.get(name,dict(month=m,archive=name,created_at=v.get('created_at'),watermark=v.get('watermark'))),
                     pinned=pin,current=current,reclaimed=reclaimed,reclaimed_at=v.get('reclaimed_at'),
                     retention_reason=reason,allowed_actions=['view_history'] if reclaimed else ['view','unpin' if pin else 'pin','view_history'])
            out.append(row)
        item=state.get(m)
        if item and item.get('remaining'):
            pending.append(dict(month=m,revision=token,code=item.get('code','retention_pending'),
                                detail=item.get('detail','旧版本回收尚未完成'),can_retry=True))
    return dict(archives=out,revision=token,retention=dict(keep_recent=KEEP,months=months,pending=pending,warnings=warnings))


def pin(root,month,archive,body,*,files):
    if not isinstance(body,dict) or set(body)-{'revision','pinned'} or type(body.get('pinned')) is not bool:
        raise CorrectionError('请选择指定保留或取消指定','pinned')
    with files.lock(root) as root:
        if body.get('revision')!=revision(root,files=files):
            raise CorrectionError('报表版本列表已有变化，请重新读取后操作','revision','conflict',409)
        files.pin(root,month,archive,body['pinned'])
        response=payload(root,month,files=files)
        return dict(month=month,archive=archive,pinned=body['pinned'],revision=response['revision'],retention=response['retention'])


def _bindings(root,month,archive,*,files):
    from core import report_views
    name=report_views.comparison_binding(root,month,archive,files=files)
    return {report_views.previous_month(month):name} if name else {}


def _ensure_contexts(root,reclaimed,*,queries,files):
    """Materialize only one-hop comparative projection, never a vN tree copy."""
    targets={(r['month'],r['archive']) for r in reclaimed}
    for row in files.archives(root):
        if (row['month'],row['archive']) in targets:continue
        for prior,name in _bindings(root,row['month'],row['archive'],files=queries.report_files).items():
            if (prior,name) in targets:
                from core import report_archive_context
                report_archive_context.materialize_comparison_context(root,row['month'],row['archive'],prior,name,queries=queries,retirement=files)


def clean(root,months,*,queries,files,existing_only=False,approved_plan=None):
    with files.lock(root) as root:
        state=files.pending(root)
        for month in sorted(set(months)):
            correction_month(month)
            rows = _pending_rows(state.get(month, {}))
            if existing_only:
                work = list(rows.values())
            else:
                if approved_plan is not None:
                    if not approved_plan.get('complete'):
                        raise CorrectionError('回收计划尚未核查完整，未进行清理', code='retention_plan_incomplete', status=409)
                    selected = approved_plan
                else:
                    selected = plan(root, [month], files=files)
                blocked = (v for v in selected['keep'] if v['month'] == month and v['reason'] == 'dependency_blocked')
                _queue(rows, blocked, blocked=True)
                selected_rows = (v for v in selected['reclaim'] if v['month'] == month)
                work = _queue(rows, selected_rows, blocked=False)
                if rows:
                    _set_pending(state, month, rows)
                    files.save_pending(root, state)
            if not work:
                continue

            try:
                _ensure_contexts(root, work, queries=queries, files=files)
                from core import refund_retention
                refund_retention.materialize_retention_proofs(root, work, queries=queries, extend_proofs=files.extend_refund_proofs)
            except Exception:
                _queue(rows, work, blocked=True)
                _set_pending(state, month, rows)
                files.save_pending(root, state)
                continue

            for item in work:
                name = item['archive']
                try:
                    files.reclaim(root, month, name, item['watermark'])
                except (OSError, CorrectionError):
                    rows[name]['dependency_blocked'] = False
                else:
                    del rows[name]
            _set_pending(state, month, rows)
            files.save_pending(root, state)
        return payload(root,files=files)['retention']


def retry(root,body,*,queries,files):
    if not isinstance(body,dict) or set(body)-{'months','revision','idempotency_key'}:
        raise CorrectionError('请检查回收重试内容')
    months=body.get('months');idem=body.get('idempotency_key')
    if not isinstance(months,list) or not months or any(not isinstance(m,str) or not MONTH.fullmatch(m) for m in months):
        raise CorrectionError('请选择需要重试回收的月份','months')
    if not isinstance(idem,str) or not 1<=len(idem)<=200:raise CorrectionError('请重新发起回收重试','idempotency_key')
    with files.lock(root) as root:
        saved=files.retry_receipts(root)
        if idem in saved:
            if saved[idem]['request']!=correction_digest(body):raise CorrectionError('这次重试内容已经变化','idempotency_key','conflict',409)
            return saved[idem]['response']
        if body.get('revision')!=revision(root,files=files):raise CorrectionError('版本列表已有变化，请先刷新','revision','conflict',409)
        response=dict(retention=clean(root,months,queries=queries,files=files,existing_only=True))
        saved[idem]=dict(request=correction_digest(body),response=response);files.save_retries(root,saved)
        return response
