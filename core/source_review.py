"""Explicit source/manual review, including pure final-fact draft projection.

All references identify real live or retired proofs. Projected money is display
and validation context, never a fabricated future VoucherRef or temporary GL.
"""
from core.contracts.legacy_hash import correction_digest, transaction_content
from core.contracts.errors import CorrectionError
from core.contracts.period import MONTH, correction_month
from core.review_catalog import decision_catalog
from core.review_inputs import account_names
from core.presentation_amounts import currency_amount
from core.entry_records import has_authored_entries
from core.matching_facts import cash_leg
from core.source_proposals import raw_index, validate as validate_source
from core.voucher_resolution import refs_for_month, resolve_ref
from core.source_effective import active_source_months, active_unreplaced_sources, effective, replace
from core.source_link_projection import active_links
from core.source_input_snapshot import review_input_snapshot
from core.application.source_observations import active_identity_conflicts, declared_csv_coverage
from core.domain import manual_source_facts as links
from core.domain import review_decisions
from core.application.saved_review import saved_queue
from core.refund_scope import read_scope as refund_read_scope
from core.application import write_admission
from core.application.draft_queries import source_review_facts as load_draft
from core.application.extracted_transactions import review_revisions
from core.contracts import request_memo
from base64 import urlsafe_b64encode,urlsafe_b64decode
from copy import deepcopy
from functools import cache
from datetime import date
from calendar import monthrange
from decimal import Decimal
from pathlib import Path
import json
from core.application.query_scope import observe_publication
from core.contracts.storage_values import ReadChangedError

_DRAFT_LABEL_PREFIX = '补记（尚未入账）\n'


def fail(detail,field=None,code='source_review_stale',status=409):
    return CorrectionError(detail,field,code,status)


def encode(value):return urlsafe_b64encode(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).decode().rstrip('=')
def decode(value):
    try:return json.loads(urlsafe_b64decode(value+'='*(-len(value)%4)))
    except (ValueError,TypeError,UnicodeDecodeError):raise fail('核对票据无法读取，请重新打开。') from None


def final_facts(txn):
    from core.contracts.identity import LEGACY_RESERVED_FIELDS
    value=transaction_content(txn)
    value['meta']={k:v for k,v in value['meta'].items() if k not in LEGACY_RESERVED_FIELDS and k not in ('updated_at','supersedes_manual','manual_source_link')}
    return value


def planned_ref(draft,op,txn,*,workspace_key):
    identity=op.get('_manual_id')
    if not identity:raise fail('这笔旧补记草稿需要先重新保存，才能生成核对证明。','draft_revision')
    signature=correction_digest(final_facts(txn))
    value=dict(month=str(txn.date)[:7],entry_id=identity,source='manual',stage='draft',archive=None,
        content_revision=signature,correction_id=draft['id'],operation_id=op['operation_id'])
    value['locator']=encode(dict(v=1,root=workspace_key,**value))
    return value


def _records(root,months,ops,*,draft=None, queries):
    from core import entry_records as entries
    from core.application.entry_commands import _normalize_for_write
    ops=[op.get('_business_operation') if op['type']=='voucher_update' else op for op in ops]
    ops=[op for op in ops if op is not None]
    manuals=[];imported=[]
    known=queries.month_reads.known_months(root)
    def authored():
        rows=[]
        if has_authored_entries(root, known, entry_files=queries.entry_files):
            for month in known:
                rows.extend(refs_for_month(root, month, queries=queries, authored_only=True))
        seen={r['entry_id'] for r,t in rows}
        for record in active_links(root, read_links=queries.correction_facts.manual_links):
            if record['decision']=='same_transaction' and record.get('manual_proof') and record['manual']['entry_id'] not in seen:
                ref,txn=resolve_ref(root,record['manual_proof'], queries=queries);rows.append((ref,txn));seen.add(ref['entry_id'])
        return rows
    manuals=list(request_memo.memo('authored-source-records',(str(root),queries.scopes.current_scope(root)),authored))
    for month in months:
        refs=refs_for_month(root,month,stage='extracted', queries=queries)
        replacing={op['target']['entry_id'] for op in ops if op['type']=='source_correct'
                   and (op.get('_source_month') or op['target'].get('source_month') or op['target']['month'])==month}
        preserved=active_unreplaced_sources(root, month, replacing, source_files=queries.correction_facts)
        txns=effective(root,month,[t for r,t in refs],records=preserved, source_files=queries.correction_facts)
        imported.extend((ref,txn) for (ref,raw),txn in zip(refs,txns))
    by_manual={r['entry_id']:(r,t) for r,t in manuals}
    by_source={(r['month'],r['entry_id']):(r,t) for r,t in imported}
    for op in ops:
        if op['type']=='manual_create' and draft is not None:
            p=_normalize_for_write(root,op['entry'],queries=queries,settlement_evidence=op.get('_manual_settlement'))
            txn=entries.build_txn(p,op.get('_manual_id'),op.get('_manual_recorded_at') or draft['created_at'])
            ref=planned_ref(draft,op,txn,workspace_key=queries.scopes.root_key(root))
            if ref['entry_id'] in by_manual:raise fail('补记计划编号已被实际记录占用，请先核查。','manual')
            by_manual[ref['entry_id']]=(ref,txn)
        elif op['type']=='manual_update':
            identity=op['target']['entry_id']
            if identity not in by_manual:continue
            ref,txn=by_manual[identity]
            body=entries.manual_replacement_body(txn,op['patch']);parts=_normalize_for_write(
                root,body,queries=queries,prior=txn,settlement_evidence=op.get('_manual_settlement'))
            by_manual[identity]=(ref,entries.build_txn(parts,identity,str((txn.meta or {}).get(entries.META_RECORDED) or '')))
        elif op['type']=='manual_void':by_manual.pop(op['target']['entry_id'],None)
        elif op['type']=='source_correct':
            checked=validate_source(root,op, queries=queries);key=(checked['source_month'],checked['entry_id'])
            if key not in by_source:continue
            ref,txn=by_source[key]
            raw=checked['raw']
            if raw is None:by_source.pop(key,None)
            else:by_source[key]=(ref,raw if op.get('reset') else replace(root,raw,checked['effective_values']))
    return list(by_manual.values()),list(by_source.values())


def _scope(root,months,imported,review_month,extracted,*,read_sections,mode_of,source_reads):
    from core.application import account_source_selection as setup
    from core.contracts.source_formats import wallet_filename, with_sources
    names=account_names(root);assets=setup.valid_assets(root);sources=[]
    for month in months:
        path=Path(root)/'ledger'/f'extracted-{month}.bean'
        if month not in extracted:continue
        current=[(r,t) for r,t in imported if r['month']==month]
        sections=read_sections(path)
        source_names=[name for _,name in sections]
        if not source_names:source_names=[path.name]
        physical={id(t):name for name,t in with_sources([t for r,t in current],sections)}
        original=raw_index(root,month,mode_of=mode_of,source_reads=source_reads)
        # Review scope binds bytes, not the validity of unrelated evidence.
        # A corrupt Wise original-currency pool remains blocked in its own
        # resolver/write gate; it cannot break ordinary same-currency reads.
        inputs=review_input_snapshot(root,month,source_reads=source_reads)
        raw_hash=extracted[month]
        for filename in source_names:
            group=[(r,t) for r,t in current if (physical.get(id(t)) or path.name)==filename]
            accounts={leg.account for r,t in group if (leg:=cash_leg(t)) is not None}
            wallet=wallet_filename(filename)
            if wallet:
                for asset in assets:
                    if asset.get('account_id')==wallet['account_id'] and asset.get('channel')==wallet['channel']:
                        accounts.update(setup.asset_accounts(asset))
            dates=sorted(str(original[r['entry_id']].date) for r,t in group if r['entry_id'] in original)
            key=month+'/'+filename
            declared = declared_csv_coverage(root, month, filename, source_reads=source_reads)
            revision=correction_digest(dict(source=key,raw=raw_hash,inputs=inputs,
                projected=[final_facts(t) for r,t in group]))
            sources.append(dict(source_id=key,label=filename,coverage_kind='declared' if declared else 'observed' if dates else 'unknown',
                **{'from':declared[0] if declared else dates[0] if dates else None,'to':declared[1] if declared else dates[-1] if dates else None},
                observed_from=dates[0] if dates else None,observed_to=dates[-1] if dates else None,
                review_from=review_month+'-01',review_to=min(date.today().isoformat(),f"{review_month}-{monthrange(int(review_month[:4]),int(review_month[5:]))[1]:02d}"),
                accounts=[dict(account=a,name=names.get(a,a)) for a in sorted(accounts)],revision=revision,
                evidence=['来源已实际识别；观察日期不代表完整导出覆盖。'] if dates else ['该来源已经绑定并识别，但没有交易；不推定手工记录已经核对。']))
    token=encode(dict(months=months,signature=correction_digest(sources)))
    return dict(sources=sources,revision=token)


def _summary_label(summary, names):
    amounts = [
        f"{names.get(leg['account'], leg['account'])} "
        f"{currency_amount(Decimal(leg['amount']), leg['currency'])} {leg['currency']}"
        for leg in summary['amounts']
    ]
    heading = '，'.join(filter(None, (summary['date'], summary['payee'])))
    return '\n'.join(filter(None, (heading, *amounts, summary['narration'])))


def _candidate(manual,mt,imported,it,scope_revision,*,manual_label,allow_nonexact,names,monthly_evidence,existing_links):
    from core import entry_records as entries, decision_model
    from core.domain import manual_double
    a,b=links._cash(mt),links._cash(it)
    if not a or not b:return None
    common=set(a)&set(b)
    exact=bool(common and all(a[k]==b[k] for k in common) and abs((mt.date-it.date).days)<=3)
    if not exact and not allow_nonexact:return None
    differences=[]
    am=links._summary(mt);bm=links._summary(it)
    mc,ic=cash_leg(mt),cash_leg(it)
    direction=lambda leg:'转入' if leg and leg.units.number>0 else '转出' if leg else None
    model, saved_items = monthly_evidence(imported["month"])
    mcat=entries.category_facets(mt,names);icat=entries.category_facets(it,names)
    fields=[('date','日期',str(mt.date),str(it.date)),('account','资金账户','、'.join(names.get(k,k) for k in sorted({k[0] for k in a})),'、'.join(names.get(k,k) for k in sorted({k[0] for k in b}))),
            ('currency','币种','、'.join(sorted({k[1] for k in a})),'、'.join(sorted({k[1] for k in b}))),
            ('amount','原币金额','；'.join(f'{v} {ccy}' for (acct,ccy),v in a.items()),'；'.join(f'{v} {ccy}' for (acct,ccy),v in b.items())),
            ('direction','资金方向',direction(mc),direction(ic)),('category','业务类别',mcat['category_cn'],icat['category_cn'])]
    # Decimal equality ignores display scale, while preserving each original
    # signed amount/currency string in summaries and any genuine difference.
    amount_changed=(a!=b if a.keys()==b.keys() else
                    sorted((ccy,value) for (account,ccy),value in a.items())
                    !=sorted((ccy,value) for (account,ccy),value in b.items()))
    for key,title,before,after in fields:
        if key=='amount' and not amount_changed:continue
        if before!=after:differences.append(dict(field=key,label=title,before=before,after=after))
    blocked=None;use_source=False;compatible=True
    double = None
    try:
        double = manual_double.record_of(mt)
        if double:
            compatible = a == b and len(a) == 1 and (not double["settlements"] or mt.date == it.date)
            p = None
        elif manual['source']=='adjustment':
            # Existing balanced professional allocations are not ordinary
            # two-leg manuals. Preserve them only with the exact single cash
            # account/currency/amount and no security cost or price changes.
            compatible=(a==b and len(a)==1 and all(not p.cost and not p.price for p in mt.postings))
            p=None
        else:p=entries.decompose(mt)
        facts=decision_model.item_of(it);context=decision_model.context(facts,it)
        decision_model._category_source(context,'source',None)
        direction='in' if p and p['kind']=='income' else 'out'
        if p is not None:
            if p['kind']=='transfer':
                compatible = a == b
            else:
                compatible=direction==context['direction']
                if compatible:
                    decision_model.validate({**facts,'reason':'confirm','decision':{'account':p['category']}},model,txn=it)
    except (entries.EntryError,decision_model.DecisionError,ValueError):compatible=False
    item = saved_items.get(imported['entry_id'])
    if not double and item and review_decisions.has_decision(item.get('decision')):
        try:
            decision_model.validate({**item,**decision_model.item_of(it)},model,txn=it)
            use_source=True
        except decision_model.DecisionError:pass
    allowed=['keep_both']
    consumed=any(row['decision']=='same_transaction' and row['manual']['entry_id']!=manual['entry_id']
                 and links._find_source(row,[(imported,it)]) is not None for row in existing_links)
    replaceable = links._can_replace(it)
    if consumed:blocked='这笔原单已承接另一笔手工记录，请先核对原有关联或撤销重复手工记录。'
    elif replaceable and (compatible or use_source) and (manual['source']=='manual' or compatible and a==b):allowed.insert(0,'same_transaction')
    elif not compatible:blocked='两笔方向、币种或用途不相容；请先确认来源业务，或更正原手工记录。'
    elif not replaceable:blocked='该来源包含受保护的复杂结构，请从原业务处理。'
    revision=correction_digest(dict(manual=manual,imported=imported))
    return dict(candidate_id='ml-'+revision[:32],revision=revision,manual=manual,imported=imported,
        manual_summary=am,imported_summary=bm,manual_label=manual_label,imported_label=_summary_label(bm,names),
        evidence=['候选仅用于人工核对，不会按相似金额自动合并。'],allowed_decisions=allowed,
        scope_revision=scope_revision,recommended=exact,differences=differences,blocked_reason=blocked,
        use_source_decision_allowed=use_source,_compatible=compatible,
        _manual_facts=final_facts(mt),_imported_facts=final_facts(it))


@observe_publication
def review(root,month,*,manual_locator=None,search=None,include_nonexact=False,months=None,
           correction_id=None,draft_revision=None,operations=None,_legacy_basis=False, queries):
    try:
        with request_memo.capture() as observed, refund_read_scope():
            result = _review(root, month, manual_locator=manual_locator, search=search,
                             include_nonexact=include_nonexact, months=months, correction_id=correction_id,
                             draft_revision=draft_revision, operations=operations, legacy_basis=_legacy_basis, queries=queries)
        queries.validate_observations('source-review', observed)
    except ReadChangedError as exc:
        raise fail('核对期间来源或原始依据已有变化，请重新核对。','review_context') from exc
    return result


def _review_basis(root, declarations, *, queries):
    code = queries.correction_facts.program_fingerprint()
    physical = Path(root).resolve()
    if declarations is not None:
        revisions = set()
        for item in declarations.dependencies:
            path = Path(item.ref.physical_path)
            if not path.is_relative_to(physical):
                break
            name = path.relative_to(physical).as_posix()
            if item.kind == 'blob':
                revisions.add(('blob', name, item.revision.content_revision))
            elif item.kind == 'probe':
                revisions.add(('kind', name, item.revision.kind))
            elif item.kind == 'glob':
                matches = [(Path(match.path).relative_to(physical).as_posix(), match.kind)
                           for match in item.matches]
                revisions.add(('glob', name, item.pattern, tuple(matches)))
        else:
            # Directory and binding observations still protect the current
            # read. A persisted basis binds stable results: starting a run or
            # saving its draft may create directories but changes no input.
            return dict(basis_version=2,
                        basis=correction_digest(dict(ledger=sorted(revisions), code=code,
                                            publication=queries.publication_epoch(root,parent=False))))
    return dict(basis=correction_digest(dict(ledger=queries.signature(root), code=code)))


def _review(root,month,*,manual_locator=None,search=None,include_nonexact=False,months=None,
            correction_id=None,draft_revision=None,operations=None,legacy_basis=False, queries):
    correction_month(month);months=list(dict.fromkeys(months or [month]))
    if len(months)>24 or month not in months or any(not isinstance(m,str) or not MONTH.fullmatch(m) for m in months):
        raise fail('请在包含当前目标月的24个月内核对。','months',status=400)
    if bool(correction_id)!=bool(draft_revision):raise fail('更正批次与版本须同时提供。','draft_revision',status=400)
    draft=load_draft(root,correction_id,read_draft=queries.correction_facts.review_draft) if correction_id else None
    if draft is not None and draft_revision!=draft['revision']:raise fail('更正草稿已变化，请重新打开。','draft_revision')
    ops=(operations if operations is not None else draft['operations'] if draft else [])
    business=[deepcopy(op) for op in ops if op['type']!='source_link']
    if draft:
        saved={op['operation_id']:op for op in draft['operations']}
        for op in business:
            if op['type']=='manual_create':
                original=saved.get(op['operation_id']) or {}
                op['_manual_id']=original.get('_manual_id');op['_manual_recorded_at']=original.get('_manual_recorded_at')
    owning=active_source_months(root, month, source_files=queries.correction_facts)
    owning.extend(op.get('_source_month') or op['target'].get('source_month') or op['target']['month']
                  for op in business if op['type']=='source_correct' and month in
                  (op['target']['month'],(op.get('patch') or {}).get('date','')[:7]))
    months=list(dict.fromkeys([*months,*owning]))
    if len(months)>24:raise fail('相关来源跨越超过24个月，请缩小核对范围。','months',status=400)
    declarations = queries.declared_inputs(root) if draft and not legacy_basis else None
    extracted = review_revisions(root, months)
    manuals,imported=_records(root,months,business,draft=draft, queries=queries)
    scope=_scope(root,months,imported,month,extracted,read_sections=queries.month_reads.extracted_sections,
                 mode_of=queries.report_files.policy_files.matching_mode,source_reads=queries.source_reads)
    original=None
    if manual_locator:
        match=next(((r,t) for r,t in manuals if r['locator']==manual_locator),None)
        if match is None and decode(manual_locator).get('stage')=='draft':
            raise fail('这笔补记操作已删除或内容已变化，请重新打开本批核对。','manual')
        original,unused=match if match else resolve_ref(root,manual_locator, queries=queries)
        if original['source'] not in ('manual','adjustment'):raise fail('请选择实际手工记录。','manual_locator',status=400)
    accounts={v['account'] for source in scope['sources'] for v in source['accounts']}
    active=active_links(root, read_links=queries.correction_facts.manual_links);items=[]
    retired={r['manual']['entry_id'] for r in active if r['decision']=='same_transaction' and r.get('manual_proof')}
    affected={(op.get('_source_month') or op['target'].get('source_month') or op['target']['month'],op['target']['entry_id'])
              for op in business if op['type']=='source_correct'}
    maintained={row['manual']['entry_id'] for row in active if row.get('imported')
                and (row['imported']['month'],row['imported']['entry_id']) in affected}
    @cache
    def monthly_evidence(source_month):
        document = saved_queue(root, source_month)
        items = {}
        for item in document.get("items", ()):
            items.setdefault(item["id"], item)  # Old queues can contain repeated IDs.
        model = decision_catalog(root, month=source_month, doc=document, memoize_refunds=True,
                                 refund_files=queries.refund_files)
        return model, items

    names = account_names(root) if manuals else {}
    search_term = ' '.join(search.casefold().split()) if search else ''
    for mr,mt in manuals:
        if mt.date>date.today():continue
        if original is not None and original['entry_id']!=mr['entry_id']:continue
        manual_label = (_DRAFT_LABEL_PREFIX if mr['stage']=='draft' else '')+_summary_label(links._summary(mt),names)
        pairings=[]
        for ir,it in imported:
            candidate=_candidate(mr,mt,ir,it,scope['revision'],manual_label=manual_label,
                allow_nonexact=include_nonexact or bool(manual_locator) or mr['entry_id'] in retired,
                names=names,monthly_evidence=monthly_evidence,existing_links=active)
            if candidate is not None:pairings.append(candidate)
        required=bool(mr['entry_id'] in maintained or (str(mt.date)[:7]==month and set(a for a,ccy in links._cash(mt))&accounts)
                      or any(p['recommended'] for p in pairings))
        selected=original is not None and original['entry_id']==mr['entry_id']
        if not required and not selected and not pairings:continue
        if search_term:
            pairings = [p for p in pairings
                        if search_term in ' '.join((p['imported_label']+' '+manual_label).casefold().split())]
        previous=[row for row in active if row['manual']['entry_id']==mr['entry_id']]
        status='unreviewed'
        for row in previous:
            match=next(((ir,it) for ir,it in imported if row.get('imported') and ir['month']==row['imported']['month'] and ir['entry_id']==row['imported']['entry_id']),None)
            manual_matches=(row.get('manual_effective_facts')==final_facts(mt) if row.get('manual_effective_facts') is not None else
                            row['manual'].get('content_revision')==mr.get('content_revision') or row.get('manual_proof')==mr)
            valid=manual_matches and (row.get('scope_revision')==scope['revision'] or row['decision']=='same_transaction')
            if row['decision']!='not_in_statement':
                valid=valid and match is not None and row.get('source_facts')==links._facts(match[1])
            status='resolved' if valid else 'stale'
            if valid:break
        revision=correction_digest(dict(manual=mr,scope=scope['revision'],effective=final_facts(mt)))
        items.append(dict(review_id='sr-'+revision[:32],revision=revision,manual=mr,manual_summary=manual_label,required=required,status=status,
            scope_reason='该资金账户已有本期实际识别来源，需明确核对手工记录是否已包含。' if required else '不在本来源资金账户的必核范围，可主动关联。',
            candidates=pairings,allowed_decisions=['not_in_statement'],can_search=bool(scope['sources']),
            search_reason=None if scope['sources'] else '所选月份尚无实际识别来源。',_manual_facts=final_facts(mt)))
    context=None
    if draft:
        business_revision=correction_digest(business)
        basis = _review_basis(root, declarations, queries=queries)
        token=encode(dict(root=queries.scopes.root_key(root),correction_id=correction_id,business_revision=business_revision,months=months,
            **basis,
            scope=scope['revision'],facts=correction_digest(dict(manual=[(r,final_facts(t)) for r,t in manuals],imported=[(r,final_facts(t)) for r,t in imported]))))
        context=dict(token=token,correction_id=correction_id,business_revision=business_revision)
    conflicts = [conflict for owned in months for conflict in active_identity_conflicts(root, owned, source_reads=queries.source_reads)]
    payload=dict(scope=scope,items=items,identity_conflicts=conflicts,review_context=context)
    payload['revision']=correction_digest(payload)
    return payload


def public(value):
    if isinstance(value,dict):return {k:public(v) for k,v in value.items() if not k.startswith('_')}
    if isinstance(value,list):return [public(v) for v in value]
    return value


def validate(root,op,*,operations=None, queries):
    """Validate real original references against current or bound final facts."""
    reference=op.get('manual')
    if isinstance(reference,dict) and reference.get('stage')=='draft':
        if not op.get('review_context'):raise fail('未入账补记只能在本批最终事实中核对。','review_context')
        binding=decode(op['review_context'])
        if binding.get('root')!=queries.scopes.root_key(root) or binding.get('correction_id')!=reference.get('correction_id'):
            raise fail('补记证明与核对批次不一致。','manual')
        manual=reference
    else:manual,mt=resolve_ref(root,reference, queries=queries)
    if manual['source'] not in ('manual','adjustment'):raise fail('请选择实际手工凭证。','manual',status=400)
    decision=op.get('decision')
    if decision not in ('same_transaction','keep_both','not_in_statement'):raise fail('请选择核对结论。','decision',status=400)
    imported=op.get('imported')
    if imported is not None:
        imported,it=resolve_ref(root,imported, queries=queries)
        if imported['stage']!='extracted':raise fail('请选择真实识别来源。','imported',status=400)
    if decision=='not_in_statement' and imported is not None:raise fail('本次账单未包含不能同时选择另一笔原单。','imported',status=400)
    context=op.get('review_context');draft=None
    if context:
        bound=decode(context)
        if bound.get('basis_version') not in (None, 2):
            raise fail('核对票据的版本无法核实，请重新读取。','review_context')
        if bound.get('root')!=queries.scopes.root_key(root):raise fail('核对上下文不属于当前账本。','review_context')
        draft=load_draft(root,bound.get('correction_id'),read_draft=queries.correction_facts.review_draft)
        months=bound.get('months');month=months[0] if isinstance(months,list) and months else None
    elif op.get('scope_revision'):
        bound=decode(op['scope_revision']);months=bound.get('months');month=months[0] if isinstance(months,list) and months else None
    else:month=(imported or manual)['month'];months=[month]
    if not month:raise fail('核对范围已变化，请重新读取。','scope_revision')
    projected=review(root,month,months=months,manual_locator=manual['locator'],include_nonexact=True,
        correction_id=draft['id'] if draft else None,draft_revision=draft['revision'] if draft else None,
        operations=operations if operations is not None else draft['operations'] if draft else [],
        _legacy_basis=bool(context and bound.get('basis_version') is None), queries=queries)
    if context and projected['review_context']['token']!=context:raise fail('拟更正事实或原始依据已变化，请重新核对。','review_context')
    if op.get('scope_revision') is not None and projected['scope']['revision']!=op['scope_revision']:
        raise fail('本次来源范围或内容已变化，请重新核对。','scope_revision')
    row=next((v for v in projected['items'] if v['manual']==manual),None)
    if row is None:raise fail('该手工记录已不在本次核对范围。','manual')
    if decision=='not_in_statement':
        if any(op.get(k)!=row[k] for k in ('review_id','revision')) or op.get('scope_revision')!=projected['scope']['revision']:
            raise fail('手工记录或本次范围已有变化，请重新核对。','review_id')
        return dict(**{k:v for k,v in row.items() if k not in ('revision','manual')},manual=manual,imported=None,
                    revision=row['revision'],scope_revision=projected['scope']['revision'],_imported_facts=None)
    candidate=next((p for p in row['candidates'] if p['candidate_id']==op.get('candidate_id') and p['imported']==imported),None)
    if candidate is None or candidate['revision']!=op.get('revision'):raise fail('这两笔记录已变化，请重新读取。','candidate_id')
    if not candidate['recommended'] and op.get('scope_revision')!=projected['scope']['revision']:
        raise fail('非精确关联需要当前完整核对范围。','scope_revision')
    if decision not in candidate['allowed_decisions']:raise fail(candidate['blocked_reason'] or '这笔不能按所选方式承接。','decision',status=400)
    if decision=='same_transaction' and not candidate['_compatible'] and not (op.get('use_source_decision') is True and candidate['use_source_decision_allowed']):
        raise fail('请先明确采用来源已确认的业务处理，或更正原手工用途。','use_source_decision',status=400)
    return candidate


def check_draft_owner(operations,cid=None):
    if not isinstance(operations,list):return
    for op in operations:
        if not isinstance(op,dict):continue
        if not op.get('review_context'):continue
        if cid is None or decode(op['review_context']).get('correction_id')!=cid:
            raise CorrectionError('请在原更正草稿中继续核对，不能把核对票据复制到另一批。','review_context','source_review_stale',409)


def check_batch(root,ops,*,require_maintenance=False, queries):
    """Cross-pair and no-pair contradictory consumption fails before preview."""
    manual={};sources={}
    for op in ops:
        if op['type']!='source_link':continue
        found=validate(root,op,operations=ops, queries=queries)
        key=found['manual']['entry_id']
        if key in manual:raise fail('同一手工记录在本批有多个相互矛盾的核对结论。','manual',status=400)
        manual[key]=op
        if op['decision']=='same_transaction':
            key=(found['imported']['month'],found['imported']['entry_id'])
            if key in sources:raise fail('同一账单原单不能承接两笔不同手工记录。','imported',status=400)
            sources[key]=op
        op['_review_expected']=dict(manual=found['_manual_facts'],imported=found.get('_imported_facts'))
        op['_review_record']=deepcopy(found)
        op['_review_months']=decode(found['scope_revision'])['months']
        op['_review_months']=sorted(set(op['_review_months'])|{r['imported']['month'] for r in active_links(root, read_links=queries.correction_facts.manual_links)
            if r['manual']['entry_id']==op['manual']['entry_id'] and r.get('imported')})
        related=any(other['type'] in ('manual_update','manual_void','source_correct') and other.get('target')
                    and other['target']['entry_id'] in (op['manual']['entry_id'],(op.get('imported') or {}).get('entry_id')) for other in ops)
        if related and not op.get('review_context'):raise fail('同批更正后需在最终事实中重新核对。','review_context')
    # Existing retired manual allocations cannot vanish when a source is fixed.
    for op in ops:
        if op['type']!='source_correct':continue
        linked=[r for r in active_links(root, read_links=queries.correction_facts.manual_links) if r['decision']=='same_transaction'
                and r.get('imported') and r['imported']['entry_id']==op['target']['entry_id'] and r['imported']['month']==op['_source_month']]
        if require_maintenance and any(r['manual']['entry_id'] not in manual for r in linked):
            raise fail('该来源已承接手工记录，请在同批明确维护或重新确认关联。','source_review','source_review_required')


def resolve_effective_manual(root,op, *, queries):
    """Worker-only same-ID rebinding after validated same-batch business edits."""
    if not op.get('review_context') or not write_admission.controlled(root):return resolve_ref(root,op['manual'], queries=queries)
    expected=op.get('_review_expected')
    if not expected:raise fail('缺少该批核对的最终事实证明。','review_context')
    identity=op['manual']['entry_id']
    for month in queries.month_reads.known_months(root):
        match=next(((r,t) for r,t in refs_for_month(root,month, queries=queries) if r['entry_id']==identity and r['source'] in ('manual','adjustment')),None)
        if match:
            if final_facts(match[1])!=expected['manual']:raise fail('更正后的手工事实与已确认核对不一致。','review_context')
            return match
    ref,txn=resolve_ref(root,op['manual'], queries=queries)
    if final_facts(txn)!=expected['manual']:raise fail('退休手工证明与该批核对事实不一致。','review_context')
    return ref,txn


def revalidate_for_apply(root,op, *, queries):
    if not op.get('review_context') or not write_admission.controlled(root):return validate(root,op, queries=queries)
    expected=op.get('_review_expected');record=op.get('_review_record')
    if not expected or not record:raise fail('缺少该批核对的最终事实证明。','review_context')
    resolve_effective_manual(root,op, queries=queries)
    if op.get('imported'):
        ref,raw=resolve_ref(root,op['imported'], queries=queries)
        batch=raw_index(root,ref['month'],mode_of=queries.report_files.policy_files.matching_mode,source_reads=queries.source_reads)
        current=dict(zip(batch,effective(root,ref['month'],list(batch.values()), source_files=queries.correction_facts))).get(ref['entry_id'])
        if current is None or final_facts(current)!=expected['imported']:raise fail('最终来源事实与已核对上下文不一致。','review_context')
    return record


def require_resolved(root,month, *, queries):
    model=review(root,month, queries=queries)
    pending=next((r for r in model['items'] if r['required'] and r['status']!='resolved'),None)
    if pending:raise fail('本次来源相关的手工记录还未明确核对，请先确认是否已包含。','source_review','source_review_required')


def notices(root,month, *, queries):
    try:model=review(root,month, queries=queries)
    except CorrectionError as exc:
        if exc.code not in ('source_correction_stale','source_link_stale'):raise
        return [dict(code=exc.code,detail=exc.detail,href='/app/book-corrections')]
    return [dict(code='source_review_required',detail='本次来源相关的手工记录尚未核对，请确认是否已经包含。',
                 review_id=v['review_id'],href=f'/app/month/{month}')
            for v in model['items'] if v['required'] and v['status']!='resolved']


def candidates(root, months=None, *, queries):
    months=months or queries.month_reads.known_months(root)
    if not isinstance(months,list) or any(not isinstance(m,str) or not MONTH.fullmatch(m) for m in months):
        raise CorrectionError('请选择有效的核对月份','months')
    known=queries.month_reads.known_months(root)
    links=active_links(root, read_links=queries.correction_facts.manual_links)
    # Early queue/month pages must not require a complete GL when no authored
    # or retired record exists that could be duplicated by an import.
    if (not has_authored_entries(root, known, entry_files=queries.entry_files)
            and not any(row['decision']=='same_transaction' for row in links)):
        return []
    if not months:return []
    model=review(root,months[0],months=months, queries=queries)
    retired={r['manual']['entry_id'] for r in links if r['decision']=='same_transaction' and r.get('manual_proof')}
    return [public(candidate) for row in model['items'] if row['status']!='resolved'
            for candidate in row['candidates'] if candidate['recommended'] or row['manual']['entry_id'] in retired]
