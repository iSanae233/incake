"""Latest approved effective-ledger watermark; never a report or input backup.

Only correction preview prepares a candidate watermark, and the existing WAL
publishes it after explicit execution confirmation. Reads never certify live
data. A real formal issue supersedes and removes the single current watermark.
"""
from core.contracts import archive_paths
from core.contracts.legacy_hash import correction_digest as digest, transaction_content
from datetime import date, timedelta
from pathlib import Path
from core.journal.core import data
from core.domain.voucher_transaction import AUTO_TXN_RANK


def capture(root,month,*,queries):
    from core import entry_records
    from core.source_effective import fingerprint
    root=Path(root);loaded=queries.load(root).entries;identities=entry_records.classify(root,loaded, entry_files=queries.entry_files)
    records={};unmanaged=[];opening=[]
    opening_path=(root/'opening.bean').resolve()
    for txn in loaded:
        if not isinstance(txn,data.Transaction):continue
        revision=digest(transaction_content(txn));meta=txn.meta or {}
        if Path(meta.get('filename') or '.').resolve()==opening_path:opening.append(revision)
        if str(txn.date)[:7]!=month or AUTO_TXN_RANK.keys() & (txn.tags or ()):continue
        info=identities.get(id(txn),{});identity=info.get('id')
        if meta.get('adjustment_id'):identity=meta['adjustment_id']
        if identity:records[str(identity)]=revision
        else:unmanaged.append(revision)
    from core.application.saved_review import review_basis
    review = review_basis(root, month)
    facts=queries.correction_facts
    policy_digest,estimates_digest=facts.issued_digests(root,month)
    first=date.fromisoformat(month+'-01')
    prior=(first-timedelta(days=1)).isoformat()[:7]
    return dict(records=records,unmanaged=sorted(unmanaged),opening=digest(sorted(opening)),
        policy=policy_digest,estimates=estimates_digest,historical_prices=queries.month_reads.prices_digest(root,prior),
        period_prices=queries.month_reads.prices_digest(root,month),
        source_corrections=fingerprint(root,month,source_files=facts),
        review={field: digest(value) for field, value in review.items()},
        extraction=facts.extraction_revision(root,month))


def pending(root,month, *, queries):
    """Return None without a valid watermark, otherwise only unapproved deltas."""
    facts=queries.correction_facts
    stored=facts.confirmed_interim(root,month)
    if not stored or queries.month_reads.formal_archive(root,month):return None
    current=capture(root,month, queries=queries);previous=stored['facts'];changes=[];blockers=[]



    if any(k not in previous for k in ('policy','estimates','historical_prices','period_prices')):
        archive=queries.report_files.latest_archive(root,month)
        if archive:
            frozen=archive_paths.inputs_root(root,month,archive)
            pd,ed=facts.issued_digests(frozen,month)
            prior=(date.fromisoformat(month+'-01')-timedelta(days=1)).isoformat()[:7]
            previous={**dict(policy=pd,estimates=ed,historical_prices=queries.month_reads.prices_digest(frozen,prior),
                period_prices=queries.month_reads.prices_digest(frozen,month)),**previous}
    protected=[('policy','policy'),('estimates','estimate'),('historical_prices','valuation')]
    if queries.month_reads.calendar_period(month)['phase'] == 'ended':protected.append(('period_prices','valuation'))
    for field,kind in protected:
        if field not in previous or current[field]!=previous[field]:
            changes.append(dict(type=kind,field=field,before_sha256=previous.get(field),after_sha256=current[field]))
            blockers.append(dict(code='legacy_change_requires_policy',detail='相关政策、估计或历史行情已变化，请先核对该项口径；不能随普通更正认证。'))
    if 'source_corrections' in previous and current['source_corrections']!=previous['source_corrections']:
        changes.append(dict(type='untracked_source_correction',field='source_corrections'))
        blockers.append(dict(code='untracked_source_correction',detail='来源更正依据出现批准通道之外的修改，请先核查。'))
    for field in ('records','unmanaged','opening'):
        if current[field]!=previous[field]:
            changes.append(dict(type='untracked_ledger',field=field,before_sha256=digest(previous[field]),after_sha256=digest(current[field])))
            blockers.append(dict(code='untracked_ledger_change',detail='有效账存在批准通道之外的修改，请先核对原记录，不能自动认证当前账。'))
    for field in current['review']:
        if current['review'][field]!=previous['review'].get(field):
            changes.append(dict(type='review',field=field,pending_reapply=True,before_sha256=previous['review'].get(field),after_sha256=current['review'][field]))
    if current['extraction']!=previous['extraction']:
        from core.application import extraction_versions as extract_versions
        from core.source_input_changes import input_changes
        version=extract_versions.check(root,month,for_write=True);stale=input_changes(root,month,is_closed=queries.month_reads.is_closed,source_reads=queries.source_reads)
        ready=not version['flag'] and not any(stale.get(k) for k in ('added','removed','replaced','dependencies_changed','version_changes'))
        changes.append(dict(type='source',field='extraction',pending_reapply=True,source_ready=ready,
            before_sha256=previous['extraction'],after_sha256=current['extraction']))
        if not ready:blockers.append(dict(code='extraction_stale',detail='来源依据尚未重新识别完整，请先识别。'))
    return dict(month=month,changes=changes,can_adopt=not blockers,blockers=blockers) if changes else {}


def prepare(candidate,origin,months,draft,*,queries,store):
    facts=queries.correction_facts
    for month in months:
        if queries.month_reads.formal_archive(candidate,month):
            store.clear_candidate(candidate,month);continue
        if not queries.month_reads.has_issued(origin,month) and not facts.confirmed_interim(origin,month):continue
        old=facts.confirmed_interim(origin,month) or {}
        early=list(old.get('early_archives') or [])
        for row in queries.report_files.archives(origin,month):
            if row['archive'] not in early:early.append(row['archive'])
        value=dict(version=1,month=month,correction_id=draft['id'],approved_at=draft['updated_at'],
                   early_archives=early,facts=capture(candidate,month,queries=queries))
        store.candidate_write(candidate,month,value)

