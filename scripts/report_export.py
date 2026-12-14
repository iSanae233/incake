""




































from dataclasses import dataclass
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from openpyxl import Workbook

from core.contracts.report_export import TABLES, TABLE_ORDER, REGISTER_SHEETS, ExportError
from core import report_range, report_views
from core.application.export_queries import (
    detail_months, resolve_months as resolve_for_export, summary_view, uses_legacy_disclosures,
)
from core.composition.ledger_queries import queries as bound_queries
from core.domain.account_vocabulary import cn_map
from core.report_language import requested_locale, table_title

MONTH_RE = re.compile(r"(?!0000)[0-9]{4}-(0[1-9]|1[0-2])")













# 区间上限：**引用** `GET /api/statements/range` 那一份，不另写一个数。
# 各写一份的症状是「界面能选 24 个月，导出到第 13 个月报错」。
MAX_MONTHS = report_range.MAX_MONTHS
month_seq = report_range.month_seq

# 台账四张 sheet 的**固定内部顺序**，与 `export_registers.main()` 一致——
# 同一份台账，随结账出的那本和用户点导出拿到的那本，sheet 顺序必须一样，
# 否则「按第二张 sheet 找持仓」这种人肉习惯会在两个出口之间失效。




# ── 请求解析 ────────────────────────────────────────────────────
#
# **错误文案的两条纪律**（本节所有 `ExportError` 一律照办）：
# ① `detail` 是给人看的——说清「哪儿不对、怎么才对」，不出现 tables /
#    save_to / range 这类载荷键名，也不拿 bs/journal 这类内部枚举当人话。
#    用户在界面上看到的是「资产负债表」，报错里也该是它。
# ② `field` 与 `options` 是给前端看的——机器字段一个字不动（前端靠 field
#    定位控件、靠 options 渲染可选项），文案怎么改都不许动它们。

_TABLE_NAMES_CN = "、".join(TABLES[t][0] for t in TABLE_ORDER)


def parse_tables(raw):
    """`tables` 校验：非空、值域内、去重保序（按 TABLE_ORDER）。"""
    if not isinstance(raw, (list, tuple)) or not raw:
        raise ExportError("至少选一张要导出的表", field="tables",
                          options=list(TABLE_ORDER))
    bad = [t for t in raw if t not in TABLES]
    if bad:
        raise ExportError(
            f"有 {len(bad)} 项不是可以导出的表：{'、'.join(map(str, bad))}；"
            f"可选的是 {_TABLE_NAMES_CN}",
            field="tables", options=list(TABLE_ORDER))
    return [t for t in TABLE_ORDER if t in set(raw)]


def parse_months(body):
    """`month` 与 `range` 二选一 → 月份序列（升序）。

    只校验**形状**（格式、二选一、from<=to、不超上限）；「这个月有没有
    数据」要等账本加载完才知道，归 `resolve_months()`。
    """
    month = body.get("month")
    rng = body.get("range")
    if month and rng:
        raise ExportError("单个月份和一段期间只能选一种，不能同时指定",
                          field="month")
    if month:
        if not isinstance(month, str) or not MONTH_RE.fullmatch(month):
            raise ExportError(f"月份格式应为 YYYY-MM（例如 2026-07），"
                              f"收到的是 {month!r}", field="month")
        return [month]
    if not isinstance(rng, dict):
        raise ExportError("要导出哪个期间？选一个月份，或给出起止月份",
                          field="month")
    lo, hi = rng.get("from"), rng.get("to")
    for label, val in (("起始月", lo), ("结束月", hi)):
        if not isinstance(val, str) or not MONTH_RE.fullmatch(val):
            raise ExportError(f"{label}格式应为 YYYY-MM（例如 2026-07），"
                              f"收到的是 {val!r}", field="range")
    if lo > hi:
        raise ExportError(f"起始月晚于结束月：{lo} → {hi}", field="range")
    months = month_seq(lo, hi)
    if len(months) > MAX_MONTHS:
        raise ExportError(
            f"一次最多导出 {MAX_MONTHS} 个月，本次选了 {len(months)} 个月"
            f"（{lo} → {hi}）", field="range")
    return months


def parse_save_to(raw):
    """`save_to` 校验：缺省 None（走下载流）；给了必须是**绝对路径**。

    路径不由前端拼、由用户在原生「另存为」对话框里选（桌面壳
    `scripts/desktop.py` 的 `pick_save_path()` 桥）。这里仍逐项校验——
    浏览器直连模式下它是用户手打进输入框的。
    """
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str):
        raise ExportError("保存位置应为一个完整路径", field="save_to")
    p = Path(raw)
    if not p.is_absolute():
        raise ExportError(f"保存位置要写完整路径（从盘符或 / 开始）："
                          f"{raw!r}", field="save_to")
    if p.is_dir():
        raise ExportError(f"保存位置指向的是一个文件夹，还差一个文件名：{raw}",
                          field="save_to")
    parent = p.parent
    if not parent.is_dir():
        raise ExportError(f"保存位置所在的文件夹不存在：{parent}",
                          field="save_to")
    if not os.access(parent, os.W_OK):
        raise ExportError(f"这个文件夹不允许写入：{parent}", field="save_to")
    if p.suffix.lower() != ".xlsx":
        p = p.with_name(p.name + ".xlsx")
    return p




def resolve_months(entries, months, root=None, *, queries=bound_queries):
    return resolve_for_export(entries, months, root, files=queries.report_files)


def load_live(root, *, queries=bound_queries):
    return queries.load(root).entries



def build_workbook(root, months, tables, entries_live, *, layout=None, basis=None, asof=None, ranged=False,
                   queries=bound_queries, locale="zh-CN"):
    """按 `tables` × `months` 摆一本工作簿；返回 `(Workbook, sheets, sources)`。

    **sheet 摆放是表优先**（同一张表的各月相邻）：多期对比时用户是横着
    翻同一张表的连续几个月，不是竖着看某个月的四张表。单月导出下两种
    摆法一样，故不设开关。`registers` 作为**一组** sheet 参与这条纪律——
    某月的台账四张连在一起，下一个月的台账四张紧随其后。

    `entries_live` 是当前账本的条目（调用方已加载好）；只有**没有归档**的
    月份用得上它。已结账月各自从自己那一版归档 inputs/ 重放，同一版只
    加载一次（同月的各张表共用一次加载）。
    """
    from core.application import register_reports
    from scripts.statement_sheets import append_notes

    if layout is not None or basis is not None or asof is not None or any(t in ('equity','balances','rates') for t in tables):
        from summary_export import render_summary
        document = summary_view(root, months, tables, entries_live, queries=queries, layout=layout, basis=basis, asof=asof, ranged=ranged, locale=locale)
        register_models, documents = {}, {}
        if "registers" in tables:
            for month in months:
                chosen = document.selected[month]
                register_models[month] = register_reports.build(
                    chosen.root, month, chosen.entries, files=queries.report_files,
                    legacy_disclosures=uses_legacy_disclosures(chosen.archive, chosen.payload), locale=locale)
                if locale == "en":
                    from core.report_notes_english import project_notes

                    docs = chosen.payload.get("notes")
                    documents[month] = (document.view["legacy"].get("notes") if not document.ranged else
                                        project_notes(docs, report_views.english_note_source(queries.report_files, chosen.root, docs)) if docs else None)
        return render_summary(document, months, tables, registers=register_models, documents=documents, locale=locale)
    from openpyxl import Workbook
    from scripts import statement_sheets
    from scripts.register_sheets import append_sheets as _write_registers

    renderers = {
        "bs": statement_sheets.balance_sheet_sheet,
        "is": statement_sheets.income_sheet,
        "cf": statement_sheets.cashflow_sheet,
        "journal": statement_sheets.journal_sheet,
    }
    wb = Workbook()
    wb.remove(wb.active)             # 默认那张空 sheet 不要
    sheets = []
    periods = detail_months(root, months, tables, entries_live, files=queries.report_files, locale=locale)
    sources = [period.source for period in periods]
    for t in tables:
        title, key = TABLES[t]
        title = table_title(t, title, locale)
        for period in periods:
            m = period.month




            suffix = "" if len(months) == 1 else f" {m}"
            if t == "registers":
                model = register_reports.build(period.root, m, period.entries, files=queries.report_files,
                                               legacy_disclosures=period.legacy_disclosures, locale=locale)
                sheets += _write_registers(wb, model, suffix, locale=locale)
                if locale == "en":
                    sheets.append(append_notes(wb, period.notes, m, suffix, locale=locale).title)
                continue
            ws = wb.create_sheet(f"{title}{suffix}"[:31])
            renderers[t](ws, period.models[key], locale=locale)
            sheets.append(ws.title)
    return wb, sheets, sources


def filename_for(months, tables, *, locale="zh-CN"):
    ""





    separator = "_to_" if locale == "en" else "至"
    span = months[0] if len(months) == 1 else f"{months[0]}{separator}{months[-1]}"
    title = table_title(tables[0], TABLES[tables[0]][0], locale) if len(tables) == 1 else ("Reports" if locale == "en" else "报表")
    return f"{title}_{span}.xlsx"

@dataclass
class WorkbookExport:
    workbook: "Workbook"
    destination: Path | None
    filename: str
    metadata: dict


def prepare(root, request, *, queries):
    """Select the requested live or issued book once before rendering the response."""
    locale = requested_locale(request, ExportError)
    months = parse_months(request)
    tables = parse_tables(request.get("tables"))
    destination = parse_save_to(request.get("save_to"))
    basis, asof = request.get("basis"), request.get("asof")
    historical = len(months) == 1 and (bool(asof) or basis == "as_issued")
    entries = [] if historical else load_live(root, queries=queries)
    if not historical:
        resolve_months(entries, months, root, queries=queries)
    workbook, sheets, sources = build_workbook(
        root, months, tables, entries, layout=request.get("layout"),
        basis=basis, asof=asof, ranged=bool(request.get("range")), queries=queries, locale=locale,
    )
    return WorkbookExport(workbook, destination, filename_for(months, tables, locale=locale),
                          dict(months=months, tables=tables, sheets=sheets, sources=sources))
