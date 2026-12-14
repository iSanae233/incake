"""Validated correction candidate calculations and preparation of the publish plan."""
import copy
from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path
import uuid

from core.journal import loader

from core import capitalization_restatement, correction_basis, material_prior_error, policy_reissue
from core.source_input_snapshot import input_snapshot
from core.application import entry_commands as entries
from core.application import market_correction, month_review_issues
from core.contracts import archive_paths
from core.contracts import operation_paths
from core.application import review_commands
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import correction_digest as digest
from core.domain.adjustments import adjustment_transaction
from core.correction_legacy import legacy_pending
from core.domain.correction_intent import execution_draft
from core.entry_records import valid_date
from core.voucher_query import _override, voucher
from core.voucher_resolution import refs_for_month, resolve_ref
from core.voucher_snapshot import snapshot



def _apply_operations(root,draft,*,queries,entry_operations,review_files,candidate_workspace):
    events=[];apply_months=set();queue_ops={};source_months=set();source_choices={};business_prepared=False
    from core import voucher_annotations
    annotation_jobs=[]
    for op in draft.get('_stored_operations',[]):
        if op['type']=='voucher_update' and 'note' in op['changes']:
            ref,txn=resolve_ref(root,op['target'], queries=queries)
            annotation_jobs.append((op,ref,txn,_override(root,ref,entry_files=queries.entry_files)))
    # Capture every linked original before any earlier operation can move or
    # retire it. Only one exact voucher is retained, never its whole vN tree.
    from core import correction_vouchers
    operations=sorted(draft['operations'],key=lambda op:op['type']=='source_link')
    for op in operations:
        holder=op.get('voucher') if op['type'] in ('adjustment_create','adjustment_update') else op
        if holder and holder.get('related_original'):
            holder['related_original']=correction_vouchers.save_proof(root,holder['related_original'],
                digest([draft['id'],op['operation_id'],'related_original']), queries=queries, remember_voucher=candidate_workspace.remember_voucher)
    for op in operations:
        if op['type'] in ('queue_decisions','queue_balances'):
            group=queue_ops.setdefault(op['month'],dict(revision=op['queue_revision'],decisions={},balances={},snapshot_currencies={}))
            if group['revision']!=op['queue_revision']:
                raise CorrectionError('同月的确认与余额必须来自同一版清单','queue_revision','conflict',409)
            field='decisions' if op['type']=='queue_decisions' else 'balances'
            group[field].update(op[field])
            if field == 'balances' and 'snapshot_currency' in op:
                group['snapshot_currencies'].update({account: op['snapshot_currency'] for account in op[field]})
    for month,group in queue_ops.items():
        if queries.correction_facts.review_revision(root,month)!=group['revision']:
            raise CorrectionError('确认清单已变化，请重新整理更正草稿','queue_revision','conflict',409)
    def finish_business():
        nonlocal business_prepared
        if business_prepared:return
        from core import source_corrections
        for month in sorted(source_months):
            source_corrections.refresh_business_facts(root,month,candidate=candidate_workspace.source_corrections(),
                                                 mode_of=queries.report_files.policy_files.matching_mode,source_files=queries.correction_facts)
        for month in sorted(set(queue_ops)|set(source_choices)):
            group=queue_ops.get(month) or {};choices=source_choices.get(month) or {}
            overlap=set(choices)&set(group.get('decisions') or {})
            if any(choices[k]!=group['decisions'][k] for k in overlap):raise CorrectionError('同一来源业务在本批有不同确认。','decisions')
            decisions={**choices,**(group.get('decisions') or {})}
            revision=queries.correction_facts.review_revision(root,month)
            if decisions:
                review_commands.patch_decisions(root,month,revision,decisions,files=review_files,queries=queries)
                revision=queries.correction_facts.review_revision(root,month)
            if group.get('balances'):
                review_commands.put_balances(root, month, revision, group['balances'], files=review_files, queries=queries,
                                              snapshot_currencies=group['snapshot_currencies'])
        business_prepared=True
    for op in operations:
        typ=op['type'];before=None;after=None;target=op.get('target')
        if target:
            ref,txn=resolve_ref(root,target, queries=queries);before=snapshot(root,ref,txn, queries=queries)
        if typ=='manual_create':
            from core.application.manual_prepayment import local_quote
            from core.domain.manual_double import KIND as DOUBLE_KIND
            with queries.scopes.account_date(root,valid_date(op['entry']['date'])):
                if op['entry']['kind'] == DOUBLE_KIND:
                    from core.application.manual_double import prepare
                    payload = prepare(root, op['entry'], queries=queries, frozen=op.get('_manual_settlement'))
                else:
                    payload=entries.normalize(root,op['entry'],policy_files=queries.report_files.policy_files,
                                              quote_lookup=lambda selected, request: local_quote(selected, request, queries=queries))
            if op.get('_bound_accounts')!=[payload['account'],payload['to_account']]:
                raise CorrectionError('资金账户身份已有变化，请重新选择后预览','account_id','account_changed',409)
            # IDs and recorded_at belong to the saved preview, not execution time.
            mid=op.get('_manual_id') or entries._mint_id(root,entry_files=queries.entry_files)
            if mid in queries.entry_files.manual_index(root):raise CorrectionError('补记计划编号已被其他记录占用，未覆盖原记录。',code='voucher_stale',status=409)
            op['_manual_id']=mid
            txn=entries.build_txn(payload,mid,op.get('_manual_recorded_at') or draft['created_at'])
            if op.get('related_original'):
                txn=txn._replace(meta={**txn.meta,'related_original':json.dumps(op['related_original'],sort_keys=True)})
            if payload.get("normalize_counter"):
                entry_operations.prepare_counter(root, payload["normalize_counter"])
            for account in sorted(payload.get("normalize_counters", ())):
                entry_operations.prepare_counter(root, account)
            if payload.get('prepaid'):
                from core.application.account_booking import prepaid_account_bytes
                planned = prepaid_account_bytes(root, [txn])
                if planned is not None:
                    candidate_workspace.write_prepaid_account(root, planned)
            month=str(txn.date)[:7]
            candidate_workspace.write_manual_chunks(root,month,queries.entry_files.read_chunks(root,month)+[entries.render(txn)])
            queries.invalidate(root)
            ref=next(r for r,t in refs_for_month(root,month, queries=queries) if r['entry_id']==mid)
            after=snapshot(root,ref,txn, queries=queries)
        elif typ.startswith('manual_'):
            if typ=='manual_void':entry_operations.delete_entry(root,target['entry_id'],op['version'], queries=queries)
            else:
                when=valid_date(op['patch'].get('date') or str(txn.date))
                with queries.scopes.account_date(root,when):
                    evidence = {"settlement_evidence": op['_manual_settlement']} if op.get('_manual_settlement') is not None else {}
                    result=entry_operations.update_entry(root,target['entry_id'],op['patch'],op['version'], queries=queries, **evidence)
                queries.invalidate(root)
                after=voucher(root,next(r['locator'] for r,t in refs_for_month(root,result['month'], queries=queries)
                                          if r['entry_id']==target['entry_id']), queries=queries)
                after={k:after[k] for k in ('transaction','postings','entry_view','edit_values','adjustment_value')}
        elif typ.startswith('bill_'):
            hit=dict(id=target['entry_id'],month=target['month'],source_month=target.get('source_month') or target['month'],source='bill',txn=txn)
            patch={'undo':True} if typ=='bill_undo' else op['patch']
            entries._patch_bill(root,hit,patch,op['version'],None,review_files=review_files,queries=queries)
            apply_months.add(hit['source_month'])
        elif typ.startswith('adjustment_'):
            if typ=='adjustment_create':
                value=op['voucher'];month=value['date'][:7];aid='adj-'+uuid.uuid4().hex
                txn=adjustment_transaction(value,aid,draft['id'],draft['created_at'])
                candidate_workspace.replace_adjustments(month,[*candidate_workspace.read_adjustments(month),txn])
                ref=next(r for r,t in refs_for_month(root,month, queries=queries) if r['entry_id']==aid)
                after=snapshot(root,ref,txn, queries=queries)
            else:
                original=target['month'];kept=[t for t in candidate_workspace.read_adjustments(original)
                                               if (t.meta or {}).get('adjustment_id')!=target['entry_id']]
                candidate_workspace.replace_adjustments(original,kept)
                if typ=='adjustment_update':
                    value=op['voucher'];month=value['date'][:7]
                    replacement=adjustment_transaction(value,target['entry_id'],draft['id'],str((txn.meta or {}).get('recorded_at') or draft['created_at']))
                    replacement.meta['updated_at']=draft['updated_at']
                    candidate_workspace.replace_adjustments(month,[*candidate_workspace.read_adjustments(month),replacement])
                    ref=next(r for r,t in refs_for_month(root,month, queries=queries) if r['entry_id']==target['entry_id'])
                    after=snapshot(root,ref,replacement, queries=queries)
        elif typ=='source_correct':
            from core import source_corrections
            result=source_corrections.apply(root, op, draft['id'], queries=queries,
                                            candidate=candidate_workspace.source_corrections(),
                                            review_files=review_files, defer_business=True)
            source_months.add(result['source_month'])
            if op.get('decision') is not None:source_choices.setdefault(result['source_month'],{})[result['entry_id']]=op['decision']
            apply_months.add(result['source_month'])
        elif typ=='source_link':
            finish_business()
            from core.application import manual_source_links
            result=manual_source_links.apply(root,op,draft['id'],queries=queries,adjustment_blocks=candidate_workspace,remember_voucher=candidate_workspace.remember_voucher,
                                             save_manual_links=candidate_workspace.save_manual_links,write_manual=candidate_workspace.write_manual_chunks)
            before=result['manual_snapshot']
            if result.get('imported'):after=snapshot(root,*resolve_ref(root,result['imported'], queries=queries), queries=queries)
            else:
                from core import source_review
                after=snapshot(root,*source_review.resolve_effective_manual(root,op, queries=queries), queries=queries)
            apply_months.update(m for m in result['source_months'] if (Path(root)/'ledger'/f'extracted-{m}.bean').is_file())
        elif typ in ('queue_decisions','queue_balances'):
            month=op['month']
            if typ=='queue_decisions':
                tid=next(iter(op['decisions']))
                actual=entries.bill_index(root, queries=queries).get(tid)
                old=next(((r,t) for r,t in refs_for_month(root,actual['month'] if actual else month, queries=queries) if r['entry_id']==tid),None)
                if old:before=snapshot(root,*old, queries=queries)
            apply_months.add(month)
        elif typ == month_review_issues.REPORTING_FACT:
            month_review_issues.apply_candidate(root, op, queries=queries,
                                                save_facts=candidate_workspace.save_reporting_facts)
            events.append(dict(operation_id=op['operation_id'], before=None, after=None,
                               reporting_fact=dict(month=op['month'], issue_id=op['issue_id'],
                                                   kind=op['kind'], **op['_reporting_record'])))
            continue
        elif typ == market_correction.MARKET_REVIEW:
            # Pricing and valuation belong to the admitted close subprocess.
            pass
        else:raise CorrectionError('不支持的更正操作','type')
        events.append(dict(operation_id=op['operation_id'],before=before,after=after))
    finish_business()
    if annotation_jobs:
        from core.voucher_changes import apply_candidate_notes
        apply_candidate_notes(root,draft,annotation_jobs,events,queries=queries,
                            write_notes=candidate_workspace.save_voucher_notes)
    from core import source_corrections
    source_corrections.require_compatible_business(root,operations,queries=queries)
    if draft.get('_legacy'):
        apply_months.update(draft['_legacy'].get('pending_reapply',[]))
    return events,apply_months



def _number(value):
    return None if value is None else format(Decimal(str(value)),'f')


def _diff(before,after):
    return {k:format(Decimal(after[k])-Decimal(before[k]),'f') if before[k] is not None and after[k] is not None else None for k in before}


def _statement_diffs(before,after,unit):
    tables=[]
    for source,kind,title in (('bs','bs','资产负债表'),('is','is','利润表'),('cf','cf','现金流量表'),('equity','sce','所有者权益变动表')):
        b,a=before.get(source,{}),after.get(source,{})
        rows=[]
        for key in dict.fromkeys([*b,*a]):
            br,ar=b.get(key),a.get(key)
            bv=br.get('value') if br else Decimal(0);av=ar.get('value') if ar else Decimal(0)
            rows.append(dict(key=key,label=(ar or br)['label'],before=_number(bv),after=_number(av),
                             delta=_number(av-bv) if av is not None and bv is not None else None,unit=unit))
        tables.append(dict(kind=kind,title=title,rows=rows))
    return tables


def _same_issued_content(before, after, *, compare_notes=True):
    ""
    fields = ('bs', 'is', 'cf', 'rates', 'rates_open')
    if compare_notes and before.get('notes') != after.get('notes'):
        return False
    if any(before.get(key) != after.get(key) for key in fields):
        return False
    def journal(view):
        return [{key: value for key, value in row.items() if key not in ('voucher_ref', 'editable')}
                for row in view['journal']]
    return journal(before) == journal(after)


def _issued_comparison(root, candidate, month, before_name, after_name, before_issue, after_issue, *,
                       unit, inspect_precision, queries, reapply=False, stored_totals=False):
    from core import report_views
    from core.statement_payloads import issued_presentations

    b, bad_before = inspect_precision(archive_paths.inputs_root(root, month, before_name), month,
                                      **issued_presentations(before_issue))
    a, bad_after = inspect_precision(archive_paths.inputs_root(candidate, month, after_name), month,
                                     **issued_presentations(after_issue))
    if bad_before:
        b = {key: None for key in b}
    bad = bad_before or bad_after
    if bad:
        # Archived values beyond the output precision limit are not valid detailed comparables.
        tables = [dict(kind=key, title=title, rows=[]) for key, title in (
            ('bs', '资产负债表'), ('is', '利润表'), ('cf', '现金流量表'), ('sce', '所有者权益变动表'))]
    else:
        if stored_totals:
            b, a = policy_reissue.statement_totals(before_issue), policy_reissue.statement_totals(after_issue)
        bmodels, _ = report_views.correction_rows(root, month, before_name, queries=queries)
        amodels, issues = report_views.correction_rows(candidate, month, after_name, queries=queries)
        if any(item.get('severity') == 'error' for item in issues):
            raise CorrectionError('候选报表缺少完整依据，不能确认执行', code='candidate_incomplete', status=409)
        tables = _statement_diffs(bmodels, amodels, unit)
    row = dict(month=month, closed=True, before_archive=before_name,
               required_stages=['apply', 'close'] if reapply else ['close'],
               before=b, after=a, diff=_diff(b, a), unit=unit, statements=tables,
               changed=any(part['delta'] is not None and Decimal(part['delta']) != 0
                           for table in tables for part in table['rows']),
               checks=[dict(code='candidate_close', label='账本与出表校验', status='passed', detail='已通过同源出表链校验'),
                       dict(code='report_precision', label='金额分位精度', status='blocked' if bad else 'passed',
                            detail='现有输出无法准确保留分位，不能发行' if bad else '同源Decimal与输出分位一致')])
    return row, bad


def _batch_checks(months,blockers,retention):
    """Summarize checks actually completed; absent work is never a pass."""
    groups={}
    for month in months:
        for check in month['checks']:
            groups.setdefault(check['code'],[]).append((month['month'],check))
    checks=[]
    for code,items in groups.items():
        blocked=[month for month,check in items if check['status']!='passed']
        checks.append(dict(code=code,label=items[0][1]['label'],
            status='blocked' if blocked else 'passed',
            detail=('未通过期间：'+ '、'.join(blocked)) if blocked else
                   ('已核验期间：'+ '、'.join(month for month,_ in items))))
    # Other blockers (e.g. an unconfirmed reason) also apply to the batch.
    for blocker in blockers:
        if not any(check['code']==blocker['code'] for check in checks):
            checks.append(dict(code=blocker['code'],label='执行条件',status='blocked',detail=blocker['detail']))
    checks.append(dict(code='retention_plan',label='版本保留与依赖计划',
        status='passed' if retention['complete'] else 'blocked',
        detail='版本保留和比较期依赖已核验' if retention['complete'] else '版本保留计划尚未完成，不能执行'))
    return checks


def _guard_legacy_annotations(root,draft, *, queries):
    """An older finance draft cannot silently hide/erase a newer annotation."""
    from core import voucher_annotations
    from core.voucher_resolution import refs_for_month, resolve_ref
    doc=voucher_annotations.load(root, queries=queries)
    if not doc['records']:return
    for op in draft.get('_stored_operations',draft.get('operations',[])):
        if op['type']=='voucher_update':continue
        targets=[]
        if op.get('target') and 'note' in (op.get('patch') or {}):targets.append((op['target'],op['patch']['note']))
        if op['type']=='queue_decisions':
            targets.extend((ref,d['note']) for ref,t in refs_for_month(root,op['month'], queries=queries)
                           for tid,d in op['decisions'].items() if d and 'note' in d and ref['entry_id']==tid)
        for ref,note in targets:
            ref,txn=resolve_ref(root,ref, queries=queries)
            row=voucher_annotations.state(root,ref,txn,document=doc,mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads)
            if row['revision']!='0' and row['value']!=note:
                raise CorrectionError('这笔已有新的备注，请从调整凭证入口重新核对。','note','annotation_conflict',409,current_ref=ref)


def _preview_policy(root, draft, preview_id, workspace, basis, *, queries, inspect_precision,
                    prepare_retention, policy_runtime):
    from core.statement_payloads import issued_presentations

    if (policy_runtime is None or len(draft['operations']) != 1
            or len(draft.get('_stored_operations', [])) != 1 or draft.get('_legacy')):
        raise CorrectionError('会计政策追溯须单独预览和确认。', 'operations', 'policy_restatement_exclusive', 409)
    op = draft['operations'][0]
    decision = policy_runtime.prepare(root, op['rev'], op['amendment'], queries=queries, correction_id=draft['id'])
    months = list(decision.affected_months)
    if (op['month'] != decision.record['effective_from'] or not months
            or months != list(op.get('_effective_months') or [])):
        raise CorrectionError('会计政策追溯的月份依据已变化，请重新建立草稿。', 'month', 'preview_stale', 409)
    baselines = policy_reissue.issued_baselines(root, months, queries=queries,
                                               read_verified_edition=policy_runtime.read_verified_edition,
                                               content_digest=policy_runtime.content_digest)
    before_versions = {month: value['name'] for month, value in baselines.items()}
    if before_versions != decision.record['issued_restatement']['before_archives']:
        raise CorrectionError('原发行版本已有变化，请重新预览。', 'month', 'preview_stale', 409)

    workspace.prepare()
    candidate = workspace.candidate
    unit = queries.report_files.policy_files.projection(root).get("functional_currency", "CNY")
    threshold = capitalization_restatement.KEY in decision.record['set']
    scope = capitalization_restatement.SCOPE if threshold else 'portfolio_costs'
    with workspace.scope(), queries.scopes.identity_scope(candidate, root):
        workspace.stage_policy_documents(policy_runtime.documents(decision))
        if threshold:
            reviews = capitalization_restatement.reviews(
                root, candidate, baselines, decision.record, queries=queries,
                read_verified_edition=policy_runtime.read_verified_edition,
            )
        else:
            reviews = {month: policy_reissue.portfolio_cost_differences(
                archive_paths.inputs_root(root, month, baseline['name']), candidate, month, queries=queries)
                for month, baseline in baselines.items()}
        impact = {}

        def freeze_policy(proposed, modes):
            for month, baseline in baselines.items():
                original = baseline['statements']
                if not _same_issued_content(original, proposed[month], compare_notes=False):
                    raise CorrectionError(f'{month} 的新版本包含政策之外的报表或凭证变化。', 'month',
                                          'policy_restatement_scope_changed', 409)
                sources = (archive_paths.inputs_root(root, month, baseline['name']), candidate)
                for selected in sources:
                    _, problems = inspect_precision(selected, month, **modes[month])
                    if problems:
                        raise CorrectionError(f'{month} 的报表金额超出现有发行精度。', problems[0]['field'],
                                              'report_precision_unsupported', 409)
            impact.update(policy_reissue.statement_impact(baselines, proposed, reviews, scope=scope))
            if any(row['changed'] for row in impact['months']):
                raise CorrectionError('候选主表存在超出本次政策核对范围的变动。', 'month',
                                      'policy_restatement_scope_changed', 409)
            workspace.stage_policy_documents(policy_runtime.documents(decision, impact=impact))

        after_versions = policy_runtime.issue(candidate, baselines, freeze_policy)
        rows, after_reports, notes = [], {}, []
        for month, before_name in before_versions.items():
            after_name = after_versions[month]
            original = baselines[month]['statements']
            try:
                manifest, content = policy_runtime.read_verified_edition(
                    archive_paths.archive_dir(candidate, month, after_name))
                issued = json.loads(content)
                if (after_name == before_name or manifest.get('month') != month
                        or manifest.get('archive') != after_name):
                    raise archive_paths.ArchiveError('候选版本与发行清单不符。')
            except (archive_paths.ArchiveError, OSError, ValueError) as error:
                raise CorrectionError(f'{month} 的候选新版本未通过完整性检查。', 'month',
                                      'candidate_incomplete', 409) from error
            if (issued_presentations(original) != issued_presentations(issued)
                    or not _same_issued_content(original, issued, compare_notes=False)):
                raise CorrectionError(f'{month} 的新版本包含政策之外的报表或凭证变化。', 'month',
                                      'policy_restatement_scope_changed', 409)
            issued_inputs = archive_paths.inputs_root(candidate, month, after_name)
            if threshold:
                capitalization_restatement.verify_issued(issued_inputs, month, decision.record,
                                                          reviews[month], queries=queries)
            elif reviews[month] != policy_reissue.portfolio_cost_differences(
                    archive_paths.inputs_root(root, month, before_name), issued_inputs, month, queries=queries):
                raise CorrectionError(f'{month} 的投资台账与候选预览不一致。', 'month',
                                      'candidate_incomplete', 409)
            after_reports[month] = issued
            row, bad = _issued_comparison(root, candidate, month, before_name, after_name, original, issued,
                                          unit=unit, inspect_precision=inspect_precision, queries=queries,
                                          stored_totals=True)
            if bad:
                raise CorrectionError(f'{month} 的新版本未通过金额精度检查。', bad[0]['field'],
                                      'report_precision_unsupported', 409)
            row['after_archive'] = after_name
            row['statements_unchanged'] = True
            if threshold:
                row['capitalization_review'] = reviews[month]
                row['checks'].append(dict(code='capitalization_threshold', label='逐件购置确认',
                                          status='passed', detail='原购置与原值分录已逐件核对，新旧门槛的确认结论一致'))
            else:
                row['portfolio_costs'] = reviews[month]
                row['portfolio_cost_status'] = 'comparable' if reviews[month] else 'no_applicable_positions'
                row['changed'] = any(Decimal(item['delta']) != 0 for item in reviews[month])
            rows.append(row)
            items = [item for section in issued['notes']['sections'] for item in section['items']
                     if item['id'] == decision.record['id']]
            if len(items) != 1:
                raise CorrectionError(f'{month} 的拟发行附注缺少本次政策决议。', 'month',
                                      'candidate_incomplete', 409)
            notes.append(dict(month=month, before_archive=before_name, after_archive=after_name, items=items))
        if policy_reissue.statement_impact(baselines, after_reports, reviews, scope=scope) != impact:
            raise CorrectionError('新版本报表与已冻结的政策影响不一致。', code='candidate_incomplete', status=409)
        policy_reissue.require_candidate_changes(candidate, basis['files'], decision.before, after_versions,
                                                  input_fingerprints=queries.correction_facts.input_fingerprints)
        if correction_basis.read_basis(root, draft, queries=queries) != basis:
            raise CorrectionError('预览期间账本或程序已有变化，请重新预览', code='preview_stale', status=409)
        retention = prepare_retention(candidate, months, queries=queries, preserve=before_versions)
        blockers = [] if draft['reason']['confirmed'] and draft['reason']['code'] is not None else [
            dict(code='reason_required', detail='请先选择并确认更正原因。', field='reason')]
        event = dict(operation_id=op['operation_id'], type=policy_reissue.OPERATION, month=op['month'],
                     decision={**decision.record, 'effect': {'restatement': impact}})
        value = dict(preview_id=preview_id, correction_id=draft['id'], draft_revision=draft['revision'],
                     basis=dict(root_revision=digest(basis), code_revision=digest(basis['code']),
                                runtime_revision=digest(basis['runtime']), valuation_day=str(date.today())),
                     affected_months=months, closed_months=months, current_as_of=str(date.today()),
                     operations=[event], months=rows, current_balance_effects=[], blockers=blockers,
                     policy_restatement=dict(decision_id=decision.record['id'], scope=scope,
                                             statements_unchanged=True, notes=notes),
                     warnings=[], retention=retention, can_execute=retention['complete'] and not blockers,
                     checks=[dict(code='issued_booked_facts', label='原发行依据', status='passed',
                                  detail='已核对原发行快照、账簿和采用依据，各月主表与记账记录保留原值')])
        archives = [dict(month=month, archive=after_versions[month]) for month in months]
        return _persist_plan(root, draft, workspace, basis, value, [], archives, months,
                             queries=queries, prepare_interim=None)


def _preview_frozen_presentation(root, draft, preview_id, workspace, basis, *, queries, inspect_precision,
                                 entry_operations, review_files, prepare_retention):
    from core import close_archive, report_views
    from core.adapters.issue_markers import refresh_presentation_digest

    workspace.prepare()
    candidate = workspace.candidate
    months = sorted({op['month'] for op in draft['operations']})
    baselines = {month: next(op['_reporting_basis']['archive'] for op in draft['operations']
                             if op['month'] == month) for month in months}
    rows, archives, blockers = [], [], []
    unit = queries.report_files.policy_files.projection(root).get('functional_currency', 'CNY')
    with workspace.scope(), queries.scopes.identity_scope(candidate, root):
        events, _ = _apply_operations(candidate, copy.deepcopy(draft), queries=queries,
                                      entry_operations=entry_operations, review_files=review_files,
                                      candidate_workspace=workspace)
        for month, before in baselines.items():
            old = queries.report_files.archive_payload(root, month, before)
            frozen = archive_paths.inputs_root(root, month, before)
            operations = [op for op in draft['operations'] if op['month'] == month]
            facts = month_review_issues.revise_frozen_facts(queries.report_files.presentation_facts(frozen), operations)
            prior = report_views.previous_month(month)
            comparative = {prior: report_views.comparison_binding(root, month, before, files=queries.report_files)}
            after = close_archive.revise_candidate_presentation(candidate, month, before, facts=facts,
                                                                 comparison=comparative, digest=queries.month_digest)
            proposed = queries.report_files.archive_payload(candidate, month, after)
            original_payload = (old or {}).get('statements') or {}
            new_payload = (proposed or {}).get('statements') or {}
            original_values = {key: value for key, value in original_payload.items() if key != 'journal'}
            new_values = {key: value for key, value in new_payload.items() if key != 'journal'}
            if (not original_payload or not new_payload or original_values != new_values
                    or not _same_issued_content(original_payload, new_payload)):
                raise CorrectionError('列报更正候选与原发行账务金额或凭证不一致。', 'month',
                                      'reporting_fact_scope_changed', 409)
            row, bad = _issued_comparison(root, candidate, month, before, after,
                                          original_payload, new_payload,
                                          unit=unit, inspect_precision=inspect_precision, queries=queries,
                                          stored_totals=True)
            if bad:
                blockers.append(dict(code='report_precision_unsupported', month=month, field=bad[0]['field'],
                                     detail='原报表金额超出现有输出可准确表达的范围。'))
            rows.append(row)
            archives.append(dict(month=month, archive=after))
            refresh_presentation_digest(root, candidate, month, queries=queries)
        if correction_basis.read_basis(root, draft, queries=queries) != basis:
            raise CorrectionError('预览期间账本或程序已有变化，请重新预览。', code='preview_stale', status=409)
        retention = prepare_retention(candidate, months, queries=queries, preserve=baselines)
        if not draft['reason']['confirmed'] or draft['reason']['code'] is None:
            blockers.append(dict(code='reason_required', detail='请先选择并确认更正原因。', field='reason'))
        unchanged = not any(row['changed'] for row in rows)
        value = dict(preview_id=preview_id,correction_id=draft['id'],draft_revision=draft['revision'],
                     basis=dict(root_revision=digest(basis), code_revision=digest(basis['code']),
                                runtime_revision=digest(basis['runtime']), valuation_day=str(date.today())),
                     affected_months=months,closed_months=months,current_as_of=str(date.today()),
                     operations=events,months=rows,current_balance_effects=[],blockers=blockers,warnings=[],
                     retention=retention,can_execute=not unchanged and not blockers and retention['complete'])
        if unchanged:
            value['no_changes'] = True
        return _persist_plan(root, draft, workspace, basis, value, [], archives, months,
                             queries=queries, prepare_interim=None)


def adopted_extractions(draft):
    """Read only the server-proved source changes adopted by this preview."""
    adoption = draft.get('_legacy') or {}
    selected = set(adoption.get('months', [])) & set(adoption.get('pending_reapply', []))
    return {
        row['month']: change['after_sha256']
        for row in adoption.get('changes', [])
        if row.get('month') in selected and row.get('can_adopt') is True
        for change in row.get('changes', [])
        if change.get('type') == 'source' and change.get('field') == 'extraction'
        and change.get('pending_reapply') is True and change.get('source_ready') is True
        and change.get('after_sha256') and change.get('before_sha256') != change['after_sha256']
    }


def approved_extraction_revision(origin, month, *, queries):
    """The latest approved interim watermark or immutable issued input."""
    facts = queries.correction_facts
    archive = queries.month_reads.formal_archive(origin, month)
    if not archive:
        interim = facts.confirmed_interim(origin, month)
        if interim:
            return interim['facts'].get('extraction')
        archive = queries.report_files.latest_archive(origin, month)
    if archive:
        return facts.extraction_revision(archive_paths.inputs_root(origin, month, archive), month)
    return None


def _require_replay_sources(origin, candidate, months, adopted, *, queries):
    """Prove each source before any replay, including later valuation periods.

    Unchanged periods can carry approved positions forward even when there
    was no statement. A queue edit cannot import a newly added statement.
    """
    for month in sorted(months):
        if not queries.month_reads.has_issued(origin, month):
            continue
        expected = adopted.get(month) or approved_extraction_revision(origin, month, queries=queries)
        if queries.correction_facts.extraction_revision(candidate, month) != expected:
            raise CorrectionError('本期账单已有变动，请先明确采纳补充资料再重新预览。',
                                  code='unpublished_changes', status=409, month=month)


def preview(root,cid,preview_id,*,queries,inspect_precision,load_draft,entry_operations,prepare_retention,
            prepare_interim,candidate_workspace,run_candidate,review_files,policy_runtime=None,
            finalize_material_error=None):
    """Worker-only: preserve exact candidate outputs for a later publication."""
    from core import source_review, voucher_annotations
    draft=execution_draft(load_draft(root,cid));work=candidate_workspace.directory
    material_error = draft['reason']['code'] == material_prior_error.CODE
    source_review.check_draft_owner(draft['operations'],cid)
    candidate=candidate_workspace.candidate
    _guard_legacy_annotations(root,draft, queries=queries)
    basis=correction_basis.read_basis(root,draft,queries=queries)
    if any(op['type'] == policy_reissue.OPERATION for op in draft['operations']):
        if material_error:
            raise CorrectionError('重大前期差错须对应已发行的财务更正。', 'reason',
                                  'material_prior_error_scope_invalid', 409)
        return _preview_policy(root, draft, preview_id, candidate_workspace, basis, queries=queries,
                               inspect_precision=inspect_precision, prepare_retention=prepare_retention,
                               policy_runtime=policy_runtime)
    price_month = market_correction.requested_month(draft)
    presentation_only = bool(draft['operations']) and all(
        op['type'] == month_review_issues.REPORTING_FACT for op in draft['operations'])
    if presentation_only:
        for op in draft['operations']:
            month_review_issues.verify_operation(root, op, queries=queries)
        if not draft.get('_legacy') and not material_error:
            return _preview_frozen_presentation(root, draft, preview_id, candidate_workspace, basis, queries=queries,
                                                inspect_precision=inspect_precision, entry_operations=entry_operations,
                                                review_files=review_files, prepare_retention=prepare_retention)
    close_only = price_month is not None or presentation_only and not draft.get('_legacy')
    if price_month is not None:
        price_basis = market_correction.missing_basis(root, price_month, queries=queries)
        if draft['operations'][0].get('_market_basis') != price_basis:
            raise CorrectionError('待重核的历史行情依据已有变化，请重新建立草稿。',
                                  'month', 'market_review_stale', 409)
    source_review.check_batch(root,draft['operations'],require_maintenance=True, queries=queries)
    for op in draft['operations']:
        if op.get('_source_basis') is not None and op['_source_basis']!=input_snapshot(root,op['month'],source_reads=queries.source_reads):
            raise CorrectionError('这批确认使用的账单来源已有变化，请重新读取确认清单。',code='source_changed',status=409)
    from core import correction_refunds
    refund_proofs = None if close_only else correction_refunds.capture(root, draft, queries=queries)
    candidate_workspace.prepare()
    with candidate_workspace.scope():
        if voucher_annotations.only(draft):
            if material_error:
                raise CorrectionError('重大前期差错须对应已发行的财务更正。', 'reason',
                                      'material_prior_error_scope_invalid', 409)
            with queries.scopes.identity_scope(candidate,root):
                events,_=_apply_operations(candidate,copy.deepcopy(draft),queries=queries,entry_operations=entry_operations,review_files=review_files,candidate_workspace=candidate_workspace)
            if correction_basis.read_basis(root,draft,queries=queries)!=basis:raise CorrectionError('读取期间记录或备注已有变化，请重新预览。',code='preview_stale',status=409)
            value=dict(preview_id=preview_id,correction_id=cid,draft_revision=draft['revision'],
                basis=dict(root_revision=digest(basis),code_revision=digest(basis['code']),runtime_revision=digest(basis['runtime']),valuation_day=str(date.today())),
                affected_months=[],closed_months=[],current_as_of=str(date.today()),operations=events,months=[],current_balance_effects=[],
                blockers=[],warnings=[],retention=dict(policy=dict(keep_recent=3),complete=True,keep=[],reclaim=[],dependency_actions=[]),can_execute=True,
                checks=[dict(code='annotation_only',label='仅保存备注',status='passed',detail='本批不修改有效记账或已出报表。')])
            return _persist_plan(root,draft,candidate_workspace,basis,value,[],[],[],queries=queries,prepare_interim=prepare_interim)
        pending=legacy_pending(root, queries=queries)
        adopted=set((draft.get('_legacy') or {}).get('months',[]))
        if draft.get('_legacy'):
            current={row['month']:digest(row) for row in pending}
            if any(current.get(m)!=v for m,v in draft['_legacy']['basis'].items()):
                raise CorrectionError('待整理的旧改动已有变化，请重新读取并整理。',code='legacy_pending_stale',status=409)
        queued={op['month'] for op in draft['operations'] if op['type'] in ('queue_decisions','queue_balances')}
        replay_sources = set(queued)
        queued.update(op['imported']['month'] for op in draft['operations'] if op['type']=='source_link' and op.get('imported'))
        explicit={(op.get('target') or {}).get('entry_id') for op in draft['operations']}
        # A queue operation authorizes a decision on the reviewed input. The
        # worker re-applies the whole extraction, so a changed statement must
        # be explicitly adopted before *any* month is rebuilt or repriced.
        if any(not row['can_adopt'] or (row['month'] not in adopted and any(
                (change['type']=='manual' and change.get('entry_id') not in explicit)
                or change['type']=='source'
                or (change['type']=='review' and row['month'] not in queued)
                or change['type'] in ('policy','estimate','opening','valuation')
                for change in row['changes'])) for row in pending):
            raise CorrectionError('已结账月份还有未发行改动，请先整理为更正草稿。',code='unpublished_changes',status=409)
        known=queries.month_reads.known_months(root)
        touched=set(draft['months'])|adopted
        if not touched:raise CorrectionError('草稿还没有需要预览的更正内容','operations')
        first=min(touched)
        closed=[m for m in known if m>=first and queries.month_reads.is_closed(root, m)]
        supplemental = adopted_extractions(draft)
        pricing_months = set(supplemental) | ({price_month} if price_month else set())
        if pricing_months:
            replay_sources.update(m for m in closed if m >= min(pricing_months))
        _require_replay_sources(root, candidate, replay_sources, supplemental, queries=queries)
        if material_error and (not closed or finalize_material_error is None or any(
                not queries.month_reads.formal_archive(root, month)
                or queries.month_reads.formal_archive(root, month) != queries.report_files.latest_archive(root, month)
                for month in closed)):
            raise CorrectionError('重大前期差错须有可逐月比较的原正式发行版。',
                                  'reason', 'material_prior_error_archive_required', 409)
        unit = queries.report_files.policy_files.projection(root).get("functional_currency", "CNY")
        with queries.scopes.identity_scope(candidate,root):
            events,reapply=_apply_operations(candidate,copy.deepcopy(draft),queries=queries,entry_operations=entry_operations,review_files=review_files,candidate_workspace=candidate_workspace)
        # A source-owned November block may contain a corrected October event.
        # Replay each owning input once before issuing any accounting period.
        source_months={op['_source_month'] for op in draft['operations'] if op['type']=='source_correct'}
        for source_month in sorted(source_months):
            run_candidate(candidate,source_month,'apply',work/'candidate.log')
            reapply.discard(source_month)



        early=[]
        for month in sorted(set(closed)|touched):
            _,problems=inspect_precision(candidate,month)
            if problems:early.append((month,problems[0]))
        if early:
            empty=dict(assets=None,liabilities=None,equity=None,net_profit=None,cash=None)
            value=dict(preview_id=preview_id,correction_id=cid,draft_revision=draft['revision'],
                basis=dict(root_revision=digest(basis),code_revision=digest(basis['code']),runtime_revision=digest(basis['runtime']),valuation_day=str(date.today())),
                affected_months=sorted(set(closed)|touched),closed_months=closed,current_as_of=str(date.today()),
                operations=events,months=[dict(month=m,closed=m in closed,before_archive=queries.report_files.latest_archive(root,m),
                    required_stages=['close'] if m in closed else [],before=dict(empty),after=dict(empty),diff=dict(empty),unit=unit,
                    statements=[],changed=True,checks=[dict(code='report_precision',label='金额分位精度',status='blocked',
                        detail='输出接口无法准确保留分位，未生成可发行报表')]) for m,_p in early],
                current_balance_effects=[],blockers=[dict(code='report_precision_unsupported',month=m,field=p['field'],
                    detail='现有报表和表格接口不能准确表达这笔金额的分位；原始输入已保留，未执行更正。') for m,p in early],
                warnings=[],retention=dict(policy=dict(keep_recent=3),complete=False,keep=[],reclaim=[],dependency_actions=[]),can_execute=False)
            return _persist_plan(root,draft,candidate_workspace,basis,value,[],[],sorted(set(closed)|touched),queries=queries,prepare_interim=prepare_interim)
        live={m for m in known if m>=first}|touched
        ref_changes=[]
        for month in sorted(live):
            if close_only:
                if month in closed:
                    run_candidate(candidate,month,'close',work/'candidate.log')
                continue
            with queries.scopes.identity_scope(candidate,root):
                changed,needs=correction_refunds.refresh(candidate,draft,refund_proofs,live,queries=queries,
                    candidate_workspace=candidate_workspace,review_files=review_files)
            ref_changes.extend(changed)
            reapply.update(m for m in needs if m in closed)
            candidate_workspace.save_refund_context(live)
            if month in reapply:
                run_candidate(candidate,month,'apply',work/'candidate.log')
                with queries.scopes.identity_scope(candidate,root):
                    changed,needs=correction_refunds.refresh(candidate,draft,refund_proofs,live,queries=queries,
                    candidate_workspace=candidate_workspace,review_files=review_files)
                ref_changes.extend(changed)
                if month in needs:run_candidate(candidate,month,'apply',work/'candidate.log')
            if month in closed:
                run_candidate(candidate,month,'close',work/'candidate.log')
            live.remove(month)
        # Decision events keep an independent before/after whole-voucher snapshot.
        event_map={r['operation_id']:r for r in events}
        for op in draft['operations']:
            if op['type']=='source_correct':
                from core import source_corrections
                raw=source_corrections.raw_index(candidate,op['_source_month'],mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads).get(op['target']['entry_id'])
                effective=(op.get('patch') or {}).get('date')
                if effective is None:
                    record=next((r for r in source_corrections.active(candidate,op['_source_month'],source_files=queries.correction_facts) if r['entry_id']==op['target']['entry_id']),None)
                    effective=record['effective_values']['date'] if record else str(raw.date) if raw else None
                if effective:
                    with queries.scopes.identity_scope(candidate,root):
                        after=next(((r,t) for r,t in refs_for_month(candidate,effective[:7], queries=queries) if r['entry_id']==op['target']['entry_id']),None)
                        if after:event_map[op['operation_id']]['after']=snapshot(candidate,*after, queries=queries)
            if op['type']=='queue_decisions':
                tid=next(iter(op['decisions']))
                with queries.scopes.identity_scope(candidate,root):
                    actual=entries.bill_index(candidate, queries=queries).get(tid)
                    after=next(((r,t) for r,t in refs_for_month(candidate,actual['month'] if actual else op['month'], queries=queries) if r['entry_id']==tid),None)
                    if after:event_map[op['operation_id']]['after']=snapshot(candidate,*after, queries=queries)
            elif op['type'] in ('source_link','bill_override','bill_undo'):
                selected=op['imported'] if op['type']=='source_link' else op['target']
                if selected is None:continue
                with queries.scopes.identity_scope(candidate,root):
                    after=next(((r,t) for r,t in refs_for_month(candidate,selected['month'], queries=queries)
                                if r['entry_id']==selected['entry_id']),None)
                    if not after:raise CorrectionError('更正后的凭证未能完整核验，不能发行。',code='voucher_after_unavailable',status=409)
                    event_map[op['operation_id']]['after']=snapshot(candidate,*after, queries=queries)
        # Every later closed month is reissued chronologically, even when net is zero.
        rows=[];archives=[]
        same_issued_content = bool(draft.get('_legacy') and not draft['operations']
                                   and touched <= set(closed) and closed)
        precision_blockers=[]
        for month in closed:
            before_name=queries.report_files.latest_archive(root,month)
            after_name=queries.report_files.latest_archive(candidate,month)
            before_issue=queries.report_files.archive_payload(root,month,before_name)
            after_issue=queries.report_files.archive_payload(candidate,month,after_name)
            if before_issue is None or after_issue is None or presentation_only and before_name == after_name:
                raise CorrectionError('候选报表缺少完整依据，不能确认执行',code='candidate_incomplete',status=409)
            if same_issued_content:
                same_issued_content = _same_issued_content(before_issue['statements'],after_issue['statements'])
            row, bad = _issued_comparison(root, candidate, month, before_name, after_name,
                                          before_issue['statements'], after_issue['statements'],
                                          unit=unit, inspect_precision=inspect_precision, queries=queries,
                                          reapply=month in reapply)
            if bad:
                precision_blockers.append(dict(code='report_precision_unsupported',month=month,field=bad[0]['field'],
                    detail='这笔金额的分位超出现有报表或表格输出可准确表达的范围，原始输入已保留，尚未发行。'))
            rows.append(row)
            archives.append(dict(month=month,archive=after_name))
        for month in touched-set(closed):
            _,bad=inspect_precision(candidate,month)
            if bad:precision_blockers.append(dict(code='report_precision_unsupported',month=month,field=bad[0]['field'],
                detail='这笔金额的分位超出现有报表可准确表达的范围，原始输入已保留，尚未执行。'))
        loaded,errors,_=loader.load_file(str(candidate/'main.bean'))
        if errors:raise CorrectionError('候选账本尚未通过校验',code='candidate_invalid',status=409)
        if correction_basis.read_basis(root,draft,queries=queries)!=basis:raise CorrectionError('预览期间账本或程序已有变化，请重新预览',code='preview_stale',status=409)
        error_notes = None
        opening_blocker = None
        with queries.scopes.identity_scope(candidate,root):
            if material_error and not precision_blockers:
                if not any(row['changed'] for row in rows):
                    raise CorrectionError('本次未形成可核实的前期财务报表调整，请核对差错影响。',
                                          'reason', 'material_prior_error_no_financial_effect', 409)
                editions = {item['month']: item['archive'] for item in archives}
                record = material_prior_error.record(root, candidate, draft, rows, editions, queries=queries,
                                                     statement_diffs=_statement_diffs)
                items = candidate_workspace.freeze_material_prior_error(record, finalize=finalize_material_error)
                error_notes = dict(decision_id=record['id'], disclosure_month=record['disclosure_month'], notes=items)
                if not record['opening']['available']:
                    opening_blocker = dict(code='material_prior_error_opening_unavailable',
                                           month=record['opening']['month'], field='opening',
                                           detail=record['opening']['reason'])
                retention = prepare_retention(candidate, closed, queries=queries,
                                              preserve={row['month']: row['before_archive'] for row in rows})
            else:
                retention=prepare_retention(candidate,closed,queries=queries)
        if material_error and correction_basis.read_basis(root,draft,queries=queries)!=basis:
            raise CorrectionError('差错披露期间账本已有变化，请重新预览。', code='preview_stale', status=409)
        from core import report_model
        from core.reporting_integrity import reporting_currencies
        currencies_of = queries.report_files.policy_files.currencies
        end=date.today()+timedelta(days=1)
        before_entries = queries.load(root).entries
        before_balances=report_model.account_balances(
            before_entries,end,reporting_currencies(before_entries,currencies_of(root),end))
        after_balances=report_model.account_balances(
            loaded,end,reporting_currencies(loaded,currencies_of(candidate),end))
        from core.review_inputs import account_names
        names = account_names(root)
        effects=[]
        for account in sorted(set(before_balances)|set(after_balances)):
            b=before_balances.get(account,{})
            a=after_balances.get(account,{})
            for currency in sorted(set(b)|set(a)):
                left=b.get(currency,Decimal(0));right=a.get(currency,Decimal(0))
                if left!=right:effects.append(dict(account=account,name=names.get(account,account),currency=currency,
                                                   before=format(left,'f'),after=format(right,'f'),delta=format(right-left,'f')))
        blockers=precision_blockers+([] if draft['reason']['confirmed'] and draft['reason']['code'] is not None else [
            dict(code='reason_required',detail='请先选择并确认更正原因。',field='reason')]
        )
        if opening_blocker:
            blockers.append(opening_blocker)
        value=dict(preview_id=preview_id,correction_id=cid,draft_revision=draft['revision'],
                   basis=dict(root_revision=digest(basis),code_revision=digest(basis['code']),runtime_revision=digest(basis['runtime']),valuation_day=str(date.today())),
                   affected_months=sorted(set(closed)|touched),closed_months=closed,current_as_of=str(date.today()),
                   operations=events,months=rows,current_balance_effects=effects,blockers=blockers,
                   warnings=[dict(code='retention_dependency_blocked',detail='部分旧版依赖尚未完整，本次更正后将继续保留，待处理后再回收。')]
                            if any(v['reason']=='dependency_blocked' for v in retention['keep']) else [],
                   retention=retention,can_execute=retention['complete'] and not blockers,
                   checks=[dict(code='candidate_ledger',label='候选账本',status='passed',detail='完整候选账本加载无错误'),
                           dict(code='preview_basis',label='预览依据',status='passed',detail='计算前后的账本、来源、程序和运行依据一致')])
        if error_notes is not None:
            value['material_prior_error'] = error_notes
        if same_issued_content and not blockers and not any(row['changed'] for row in rows):
            value['no_changes'] = True
            value['can_execute'] = False
        if price_month is not None:
            value['market_review'] = dict(month=price_month, previous_archive=price_basis['archive'],
                                          prices=market_correction.added_evidence(before_entries, loaded))
        # Bind every control field, including retention scope and derived reference
        # history. A mutated plan cannot change cleanup/logging while keeping the
        # financial file hashes and old token unchanged.
        return _persist_plan(root,draft,candidate_workspace,basis,value,ref_changes,archives,sorted(set(closed)|touched),queries=queries,prepare_interim=prepare_interim)


def _persist_plan(root,draft,candidate_workspace,basis,value,ref_changes,archives,months,*,queries,prepare_interim):
    value['checks']=[*value.get('checks',[]),*_batch_checks(value['months'],value['blockers'],value['retention'])]
    candidate = candidate_workspace.candidate
    if prepare_interim is not None:
        prepare_interim(candidate,root,months,draft,queries=queries)
    candidate_files=queries.correction_facts.input_fingerprints(candidate)
    changes={p:v for p,v in candidate_files.items() if basis['files'].get(p)!=v}
    from core import voucher_annotations
    if any(op['type']=='voucher_update' and 'note' in op['changes'] for op in draft.get('_stored_operations',[])):
        annotation=queries.correction_facts.annotation_revision(candidate)
        if annotation is not None and annotation!=basis.get('annotation'):
            changes[voucher_annotations.PATH]=annotation
    reapply=sorted({row['month'] for row in value.get('months',[]) if 'apply' in row.get('required_stages',[])})



    changed=set(reapply)
    def financial(snapshot):
        if snapshot is None:return None
        return dict(transaction={k:v for k,v in snapshot['transaction'].items() if k not in ('note','version')},
                    postings=snapshot['postings'])
    for event in value.get('operations',[]):
        before,after=event.get('before'),event.get('after')
        if financial(before)!=financial(after):
            changed.update(snapshot['transaction']['date'][:7] for snapshot in (before,after) if snapshot)
    reapply=sorted(changed)
    reissue=sorted({row['month'] for row in value.get('months',[]) if row.get('closed') and 'close' in row.get('required_stages',[])})
    value['accounting_effect']=dict(reapply_months=reapply,reissue_months=reissue,
        notice='需要重新入账，并更新相关已出报表。' if reapply and reissue else '需要更新相关已出报表。' if reissue else '需要重新入账。' if reapply else None)
    deletions=[p for p in basis['files'] if p not in candidate_files]
    value['accounting_effect']['financial_changed']=bool((set(changes)|set(deletions))-{voucher_annotations.PATH} or archives)
    if value.get('no_changes'):
        value['accounting_effect'] = dict(reapply_months=[], reissue_months=[], financial_changed=False, notice=None)
    plan=dict(version=1,root=queries.scopes.root_key(root),correction_id=draft['id'],preview_id=value['preview_id'],basis=basis,
              changes=changes,deletions=deletions,archives=archives,months=months,ref_changes=ref_changes,preview=value)
    plan['annotation_only']=set(changes)=={voucher_annotations.PATH} and not deletions and not archives
    return candidate_workspace.save_plan(plan)
