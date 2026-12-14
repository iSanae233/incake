"""Existing financial changes and first-issue compatibility, separate from creating a preview."""
from datetime import date, timedelta
from core.contracts import archive_paths
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import correction_digest as digest, transaction_content
from core.source_input_changes import adopted_inputs_changed, input_changes


def legacy_pending(root,months=None, *, queries):
    facts=queries.correction_facts
    archives=queries.report_files
    result=[]
    for month in months or queries.month_reads.known_months(root):
        if not queries.month_reads.has_issued(root,month):continue
        from core import interim_state
        approved=interim_state.pending(root,month, queries=queries)
        if approved is not None:
            if approved:result.append(approved)
            continue
        archive=archives.latest_archive(root,month)
        if not archive:continue
        frozen=archive_paths.inputs_root(root,month,archive)
        changes=[]
        old=facts.manual_transactions(frozen,month)
        new=facts.manual_transactions(root,month)
        for mid in sorted(set(old)|set(new)):
            before=transaction_content(old[mid]) if mid in old else None
            after=transaction_content(new[mid]) if mid in new else None
            if before!=after:changes.append(dict(type='manual',entry_id=mid,before=before,after=after,already_in_live=True))
        from core.application.saved_review import review_basis
        oldq = review_basis(frozen, month)
        newq = review_basis(root, month)
        for field in ('overrides','items','balances'):
            if oldq.get(field)!=newq.get(field):
                changes.append(dict(type='review',field=field,pending_reapply=True,
                                    before_sha256=digest(oldq.get(field)),after_sha256=digest(newq.get(field))))
        extraction=facts.changed_extraction(frozen,root,month)
        if extraction is not None:
            from core.application import extraction_versions as extract_versions
            version=extract_versions.check(root,month,for_write=True)
            from core import source_status
            sources = source_status.read_snapshot(root, month, queries=queries)
            stale = input_changes(root, month, is_closed=queries.month_reads.is_closed,
                                  source_reads=queries.source_reads, source_context=(sources.index, sources.changed_dependencies))
            changes.append(dict(type='source',field='extraction',pending_reapply=True,
                                before_sha256=extraction[0],after_sha256=extraction[1],
                                source_ready=not version['flag'] and not adopted_inputs_changed(stale, sources.rows)))
        manifest=archives.manifest(root,month,archive)
        pol,estimate=facts.issued_digests(root,month)
        if manifest.get('policy_digest') and manifest['policy_digest']!=pol:
            changes.append(dict(type='policy',field='policy',before_sha256=manifest['policy_digest'],after_sha256=pol))
        if (manifest.get('estimates_digest') and manifest['estimates_digest'] != estimate
                and archives.estimates_digest(frozen, month) != estimate):
            changes.append(dict(type='estimate',field='durables',before_sha256=manifest['estimates_digest'],after_sha256=estimate))
        oldprices=queries.month_reads.prices_digest(frozen,month);newprices=queries.month_reads.prices_digest(root,month)
        prior=(date.fromisoformat(month+'-01')-timedelta(days=1)).isoformat()[:7]
        old_history=queries.month_reads.prices_digest(frozen,prior);new_history=queries.month_reads.prices_digest(root,prior)
        if old_history!=new_history:changes.append(dict(type='valuation',field='historical_prices',before_sha256=old_history,after_sha256=new_history))
        if queries.month_reads.calendar_period(month)['phase'] == 'ended' and oldprices!=newprices:changes.append(dict(type='valuation',field='prices',before_sha256=oldprices,after_sha256=newprices))
        opening=facts.changed_opening(frozen,root)
        if opening is not None:
            before,after=opening
            changes.append(dict(type='opening',field='opening',before_sha256=digest(before),after_sha256=digest(after)))
        if changes:
            blockers=[dict(code='extraction_stale',detail='来源尚未重新识别完整，请先在本月流程完成识别。')
                      for change in changes if change['type']=='source' and not change['source_ready']]
            blockers.extend(dict(code='legacy_change_requires_policy',detail='口径或期初另有未发行变化，请先完成对应来源核对，不能混入日常更正。')
                            for change in changes if change['type'] in ('policy','estimate','opening','valuation'))
            result.append(dict(month=month,changes=changes,can_adopt=not blockers,blockers=blockers))
    return result



def only_first_formal_quotes(root,month,pending=None, *, queries):
    """The existing explicit first formal close may adopt its own period quotes.

    This never certifies an ordinary correction or clears its watermark; prior
    period quotes, effective policy, estimates and unmanaged GL remain blocked.
    """
    if queries.month_reads.calendar_period(month)['phase'] != 'ended' or queries.month_reads.is_closed(root,month) or not queries.month_reads.has_issued(root,month):return False
    rows=legacy_pending(root,[month], queries=queries) if pending is None else pending
    return bool(rows and all(row['changes'] and all(change['type']=='valuation' and change.get('field') in ('period_prices','prices')
        for change in row['changes']) for row in rows))



def source_update(row):
    """A verified source refresh and its associated review, with no other pending changes."""
    changes = row.get('changes', [])
    return (row.get('can_adopt') and any(c['type'] == 'source' and c.get('source_ready') for c in changes)
            and all(c['type'] in ('source','review') for c in changes))


def adopt_legacy(root,request, *, queries):
    if not isinstance(request,dict) or set(request)!={'months'} or not isinstance(request['months'],list) or not request['months']:
        raise CorrectionError('请选择要整理的已结账月份','adopt_legacy')
    rows=legacy_pending(root,request['months'], queries=queries)
    if {v['month'] for v in rows}!=set(request['months']):
        raise CorrectionError('原有待处理改动已变化，请重新读取','adopt_legacy','conflict',409)
    if any(not row['can_adopt'] for row in rows):
        raise CorrectionError('来源依据尚未完整，请先完成识别再整理本批更正','adopt_legacy','extraction_stale',409)
    return [],dict(months=request['months'],changes=rows,
                    pending_reapply=[r['month'] for r in rows if any(x.get('pending_reapply') for x in r['changes'])],
                    basis={r['month']:digest(r) for r in rows})

