"""Resolve current or issued accounting facts before workbook rendering."""
from core.domain.accounting_policy import CurrencyScope, base_of
from dataclasses import dataclass
from pathlib import Path

from core import report_views, statement_models
from core.contracts.report_export import ExportError
from core.notes import LEGACY_NOTES_VERSION
from core.periods import date
from core.statement_payloads import cutoff_of, issued_presentations, months_available


def resolve_months(entries, months, root=None, *, files):
    """月份必须是**本系统的可查询期间**（有过交易），否则 404。

    与 `/api/statements` 的 NoMonth 同一条判据（`months_available`）——
    「导出得到一张空表」比报错更难发现：用户会以为那个月真的什么都没有。
    """
    have = set(months_available(entries, root=root, initial_month=files.first_reporting_month(root) if root is not None else None))
    if root is not None:
        have.update(m for m in files.known_months(root) if files.is_closed(root,m))
    missing = [m for m in months if m not in have]
    if missing:
        raise ExportError(
            f"这些月份没有可导出的报表（那个月还没有任何交易）："
            f"{'、'.join(missing)}", field="month", status=404)
    return months


@dataclass
class ExportMonth:
    month: str
    root: Path
    entries: list
    models: dict
    source: dict
    legacy_disclosures: bool
    notes: dict | None = None


def uses_legacy_disclosures(edition, statements):
    """A workbook export follows the report format of its selected issued source."""
    notes = (statements or {}).get("notes") or {}
    return bool(edition) and notes.get("version") in (None, LEGACY_NOTES_VERSION)


def detail_months(root, months, tables, live_entries, *, files, locale="zh-CN"):
    periods = []
    need_models = any(table != "registers" for table in tables)
    for month in months:
        edition = files.formal_archive(root, month, date.today())
        book, entries = files.export_source(root, month, edition, live_entries)
        archived = files.archive_payload(root, month, edition) if edition else None
        issued = archived["statements"] if archived else None
        models = {}
        if need_models:
            currencies = files.policy_files.currencies(book)
            if issued:
                currencies = CurrencyScope(issued["rates"], base_of(currencies))
            cutoff = date.fromisoformat(issued["cutoff"]) if issued else cutoff_of(month)
            models = statement_models.full_month(entries, month, currencies,
                files.policy_files.technical_equity(book), files.accounting_version(book),
                fixed_currencies=issued is not None, cutoff=cutoff,
                **(issued_presentations(issued) if issued is not None else {}))
        source = dict(month=month, as_issued=edition, source="as_issued" if edition else "live")
        document = None
        if locale == "en" and "registers" in tables:
            from core import notes
            from core.report_notes_english import project_notes

            original = issued.get("notes") if issued is not None else notes.build(book, month, entries, files=files)
            document = project_notes(original, report_views.english_note_source(files, book, original)) if original else None
        periods.append(ExportMonth(month, book, entries, models, source, uses_legacy_disclosures(edition, issued), document))
    return periods


@dataclass
class SummaryView:
    view: dict
    balances: dict | None
    selected: dict
    ranged: bool


def summary_view(root,months,tables,entries,*,queries,layout=None,basis=None,asof=None,ranged=False,locale="zh-CN"):
    if layout not in (None,'summary'):raise ExportError('请选择汇总报表布局',field='layout')
    ranged=ranged or len(months)>1
    basis=basis or ('as_issued' if asof else 'period_defaults' if ranged else 'current')
    if basis not in ('current','as_issued','period_defaults'):raise ExportError('请选择有效的报表来源',field='basis')
    if ranged and (basis!='period_defaults' or asof):
        raise ExportError('区间导出请沿用各月已选来源，单一归档版本仅用于单月',field='basis')
    args={'from':months[0],'to':months[-1]} if ranged else {'month':months[0]}
    if not ranged:
        if basis=='current' and asof:raise ExportError('当前口径不能同时选择历史版本',field='asof')
        if basis in ('as_issued','period_defaults'):
            chosen=asof or queries.report_files.latest_archive(root,months[0])
            if not chosen:raise ExportError('所选月份没有可用归档',field='asof',status=404)
            args['asof']=chosen
    try:
        selected={}
        if locale == "en":
            args["locale"] = locale
        view=report_views.build_view(root,args,entries,queries=queries,sources_out=selected)
        if "registers" in tables:
            # A retained comparison may come from its preserved projection.
            # The workbook still reads the exact primary edition named by the column.
            for column in view["columns"]:
                month = column["month"]
                if month in months and month not in selected and column["source"] != "unavailable":
                    selected[month] = report_views.source(
                        root, month, entries, queries=queries, archive=column["archive"],
                    )
        balances=report_views.balance_view(root,args,entries,queries=queries,selected_source=selected.get(months[-1])) if 'balances' in tables else None
    except report_views.ViewError as exc:
        raise ExportError(str(exc),field=exc.field,status=exc.status) from None
    if any(c['source']=='unavailable' and c['month'] in months for c in view['columns']):
        raise ExportError('所选期间有月份尚无可导出报表，请先调整期间或补齐资料',field='month',status=404)
    view = dict(view)
    for table in tables:
        if table in ("bs", "is", "cf", "equity"):
            key = table + "_rows"
            view[key] = report_views.ordered_rows(view[key])
    return SummaryView(view, balances, selected, ranged)
