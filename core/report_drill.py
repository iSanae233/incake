"""Resolve a requested report capability against the source of the selected cells."""
from pathlib import Path
import re

from core import report_views as rv
from core.contracts.errors import ViewError
from core.contracts.storage_values import ReadChangedError
from core.report_scope import FROZEN_SCOPE_PREFIX, frozen_scope_payload, revision


def build(root, args, today=None, *, queries):
    from core.report_language import requested_locale

    locale = requested_locale(args, ViewError)
    try:
        _, result, _ = queries.observe_query(
            root, 'report-drill', lambda source: _build(source, args, today=today, queries=queries))
        if locale == "en":
            from core import report_english

            return report_english.drill(result)
        return result
    except ReadChangedError as exc:
        raise ViewError('来源账本或报表已有变化，请刷新后再查看','revision',409,code='source_changed') from exc


def _build(root,args,today=None,*,queries):
    allowed={'month','asof','from','to','table','row_id','column','revision','locale'}
    if hasattr(args,'getlist'):
        for field in args:
            if len(args.getlist(field))>1:raise ViewError('每个项目选项只能提供一次',field,code='invalid_scope')
    extra=set(args)-allowed
    if extra:raise ViewError('项目范围由来源报表确定，请重新打开明细',sorted(extra)[0],code='invalid_scope')
    for field in ('table','row_id','column','revision'):
        if not args.get(field):raise ViewError('请选择明确的报表项目与月份',field,code='invalid_scope')
    table=args['table']
    if table not in ('bs','is','cf','equity'):raise ViewError('不支持的报表类型','table',code='invalid_scope')
    selection={k:args[k] for k in ('month','asof','from','to') if k in args}
    cached=rv.read_comparison_context(root,selection,queries=queries)
    if cached:
        ident=rv.context_drill_key(table,args['row_id'],args['column'])
        result=cached['drills'].get(ident)
        if result is None:raise ViewError('该项目没有保留的同口径明细','row_id',422,code='unsupported_scope')
        if args['revision']!=result['origin']['revision']:
            raise ViewError('来源报表版本已有变化，请刷新后再查看','revision',409,code='source_changed')
        return result
    sources={};models={}
    view=rv.build_view(root,selection,today=today,queries=queries,sources_out=sources,scopes_out=models)
    column=args['column'];row=next((r for r in view[table+'_rows'] if r['id']==args['row_id']),None)
    if row is None or column not in {c['key'] for c in view['columns']}:
        raise ViewError('找不到所选报表项目或月份','row_id',404,code='scope_not_found')
    cap=row['drilldowns'].get(column)
    if cap is None:raise ViewError('该项目不提供同口径明细','row_id',422,code='unsupported_scope')
    selected=sources.get(column)
    if selected is None:raise ViewError('该列缺少可追溯来源','column',422,code='source_unavailable')
    model = models[column]
    received = args['revision']
    if received != cap['revision']:
        if (isinstance(received, str)
                and re.fullmatch(r'[0-9a-f]{64}', received)
                and received == revision(root, selected, selection, table, args['row_id'], column,
                                         selected.legacy_signature(queries))):
            # Already issued legacy request uses its exact old revision basis.
            cap = {**cap, 'revision': args['revision']}
            model.signature = selected.legacy_signature(queries)
        else:
            raise ViewError('来源账本或报表已有变化，请刷新后再查看','revision',409,code='source_changed')
    return frozen_scope_payload(selected,model,table,row,column,cap, queries=queries, validate_view=False)
