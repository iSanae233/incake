"""Freeze only the needed comparison projection before an archive is reclaimed."""
from core import correction_vouchers, report_scope
from core.contracts.errors import ViewError
from core.report_views import build_view, context_drill_key, read_comparison_context


def materialize_comparison_context(root,month,archive,prior,prior_archive,*,queries,retirement):
    args=dict(month=month,asof=archive)
    existing=read_comparison_context(root,args,queries=queries)
    if existing:
        if existing['comparison']!=dict(month=prior,archive=prior_archive):
            raise ViewError('比较期冻结依据不一致，未回收旧报表','asof',409)
        return
    sources={};models={}
    view=build_view(root,args,queries=queries,sources_out=sources,scopes_out=models,include_review_links=False)
    column=next((v for v in view['columns'] if v['month']==prior),None)
    if not column or column.get('archive')!=prior_archive or column['source']=='unavailable':
        raise ViewError('无法完整冻结原比较期，未回收旧报表','asof',422)
    if not view['completeness']['complete']:
        raise ViewError('报表依据尚未完整，不能回收其比较期版本','asof',422)
    drills={}
    for table in ('bs','is','cf','equity'):
        for row in view[table+'_rows']:
            for col,cap in row['drilldowns'].items():
                if cap and cap.get('enabled'):
                    drills[context_drill_key(table,row['id'],col)]=report_scope.frozen_scope_payload(
                        sources[col],models[col],table,row,col,cap,queries=queries)
    view.pop('legacy',None)
    vouchers={}
    for drill in drills.values():
        for section in (drill.get('journal') or {}).get('months',[]):
            for row in section.get('rows',[]):
                ref=row.get('voucher_ref')
                if ref and (ref['month'],ref['archive'])==(prior,prior_archive):
                    key=correction_vouchers.proof_key(ref)
                    if key not in vouchers:vouchers[key]=ref
    vouchers=correction_vouchers.capture_many(root,list(vouchers.values()), queries=queries)
    content=dict(version=1,workspace=queries.scopes.root_key(root),comparison=dict(month=prior,archive=prior_archive),
                 view=view,drills=drills,vouchers=vouchers)
    retirement.freeze_comparison(root,month,archive,content)
    # The same request renders identically before/after the external context.
    frozen=read_comparison_context(root,args,queries=queries)
    if frozen['view']!={**view,'legacy':queries.report_files.archive_payload(root,month,archive)['statements']}:
        retirement.discard_comparison(root,month,archive)
        raise ViewError('比较期冻结校验未通过，未回收旧报表','asof',422)
