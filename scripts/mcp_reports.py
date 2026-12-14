"""Bound, read-only MCP projections of Ledger's reporting queries."""
import re
from datetime import date
from itertools import chain, islice


_MONTH = r"[0-9]{4}-(?:0[1-9]|1[0-2])"
_VERSION = r"v[0-9]+"
_TABLES = ("bs", "is", "cf", "equity")
_MONTH_FIELD = {"type": "string", "pattern": "^" + _MONTH + "$"}
_SOURCE_FIELD = {"type": "string", "pattern": "^(formal|live|v[0-9]+)$", "default": "formal",
                 "description": "formal 取本月正式版，live 取实时数据，vN 取固定发行版。"}
_TEXT = {"type": "string", "minLength": 1, "maxLength": 2048}
_PAGING = {"offset": {"type": "integer", "minimum": 0},
           "limit": {"type": "integer", "minimum": 1, "maximum": 100}}
_DELTAS = ("net_delta", "assets_delta", "liabs_delta", "equity_delta")


def _schema(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required),
            "additionalProperties": False}


_REF = _schema({"month": _MONTH_FIELD, "source": {"type": "string", "pattern": "^(live|v[0-9]+)$"},
                "table": {"enum": ["bs", "is"], "type": "string"}, "row_id": _TEXT,
                "column": _MONTH_FIELD, "revision": _TEXT},
               ("month", "source", "table", "row_id", "column", "revision"))


def _pick(row, *keys):
    return {k: row[k] for k in keys if k in row}


def _check_month(month):
    if not isinstance(month, str) or not re.fullmatch(_MONTH, month) or month.startswith("0000-"):
        raise ValueError("月份应为 YYYY-MM。")


def _select(api, month, source):
    _check_month(month)
    if source == "formal":
        source = api.formal_archive(month)
        if source is None:
            raise ValueError("该月没有正式发行版。可列出该月的发行版本，或明确查询实时数据。")
    if source == "live":
        return source, {"month": month}
    if not isinstance(source, str) or not re.fullmatch(_VERSION, source):
        raise ValueError("请选择 formal、live 或指定的 vN 发行版。")
    return source, {"month": month, "asof": source}


def _page(offset, limit):
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("offset 应为非负整数，limit 应在 1 至 100 之间。")


def _window(rows, offset, limit):
    _page(offset, limit)
    total = len(rows)
    end = offset + limit
    return {"total": total, "offset": offset, "next_offset": end if end < total else None,
            "rows": rows[offset:end]}


def list_report_versions(api, month=None):
    if month is not None:
        _check_month(month)
    result = api.get("/api/closes", **({"month": month} if month else {}))
    periods = {month: []} if month else {}
    for row in result["archives"]:
        if not row.get("reclaimed"):
            periods.setdefault(row["month"], []).append(_pick(row, "archive", "created_at"))
    return {"book": api.book_label, "periods": [
        {"month": period, "formal": api.formal_archive(period), "versions": versions}
        for period, versions in sorted(periods.items(), reverse=True)]}


def _report_view(api, query, source):
    view = api.get("/api/report-view", **query)
    main = next((c for c in view["columns"] if c["key"] == query["month"]), None)
    kind = "current" if source == "live" else "as_issued"
    if (view.get("month") != query["month"] or not main or
            (main["source"], main["archive"]) != (kind, query.get("asof"))):
        raise ValueError("报表期间或来源与请求不一致，请重新选取版本。")
    return view


def _enabled_ref(row, column, month, source, table):
    cap = row["drilldowns"].get(column)
    if (cap and cap.get("enabled") is True and cap.get("revision") and
            (cap["table"], cap["row_id"], cap["column"]) == (table, row["id"], column)):
        return {"month": month, "source": source, **_pick(cap, "table", "row_id", "column", "revision")}
    return None


def get_report(api, month, table, source="formal", offset=0, limit=50):
    _page(offset, limit)
    if table not in _TABLES:
        raise ValueError("请选择资产负债、损益、现金流量或权益变动表。")
    source, query = _select(api, month, source)
    view = _report_view(api, query, source)
    columns = [_pick(c, "key", "month", "as_of", "source", "archive") for c in view["columns"]]
    window = _window(view[table + "_rows"], offset, limit)
    rows = []
    for row in window["rows"]:
        cells = []
        for c in columns:
            key = c["key"]
            cells.append({"column": key, "amount": row["cells"][key],
                          "drill_ref": _enabled_ref(row, key, month, source, table)})
        rows.append({**_pick(row, "id", "parent_id", "role", "label"), "cells": cells})
    completeness = view["completeness"]
    return {"book": api.book_label, "month": month, "source": source, "table": table,
            "currency": view["currency"], "columns": columns, "complete": completeness["complete"],
            "issues": [_pick(i, "code", "message", "severity") for i in completeness["issues"]],
            **window, "rows": rows}


def _restated_period(period):
    result = _pick(period, "month", "available", "before_archive", "portfolio_cost_status",
                   "statements_unchanged", *_DELTAS)
    if "portfolio_costs" in period:
        result["portfolio_costs"] = [
            _pick(row, "account", "name", "symbol", "quantity", "currency", "method_before",
                  "method_after", "before", "after", "delta") for row in period["portfolio_costs"]]
    if "capitalization_review" in period:
        review = period["capitalization_review"]
        amounts = _pick(review, "currency", "before", "after")
        for group in ("opening", "purchases"):
            if group in review:
                amounts[group] = [_pick(asset, "asset_id", "name", "date", "source_month", "original_amount",
                                        "original_currency", "cost", "cost_currency", "before_threshold",
                                        "after_threshold") for asset in review[group]]
        result["capitalization_review"] = amounts
    return result


def _difference_rows(rows):
    return [_pick(row, "key", "label", "before", "after", "delta", "unit") for row in rows]


def _difference_tables(tables):
    return [{**_pick(t, "kind", "title"), "rows": _difference_rows(t["rows"])} for t in tables]


def _note_item(item):
    field = item.get("fields") or {}
    projected = _pick(field, "effective_from", "decided_on", "basis", "apply", "apply_cn", "standard",
                      "pending", "effect_scope", "change_treatment", "disclosure_ref", "reason", "attribution",
                      "before_archive", "after_archive", "nature", "evidence", "genesis_month",
                      "functional_currency", "ccy", "amount", "asserted", "display", "opened", "closed_date")
    if "decision_items" in field:
        projected["decision_items"] = [_pick(row, "key", "before", "after", "tier", "standard")
                                       for row in field["decision_items"]]
    if "application_basis" in field:
        projected["application_basis"] = _pick(field["application_basis"], "code", "reason", "confirmed",
                                               "standard_reference", "earliest_practicable_from")
    if "decision_effect" in field:
        effect = field["decision_effect"]
        decision = _pick(effect, "monthly_before", "monthly_after", "last_period_before", "last_period_after",
                         "entries_rewritten", "restated_closed_months")
        if "monthly_by_currency" in effect:
            decision["monthly_by_currency"] = [_pick(r, "currency", "before", "after")
                                               for r in effect["monthly_by_currency"]]
        projected["decision_effect"] = decision
    if "direct_effect" in field:
        projected["direct_effect"] = _pick(field["direct_effect"], "current_before", "current_after",
                                           "current_delta", "future_before", "future_after", "future_delta",
                                           "months_changed", "last_period_before", "last_period_after")
    if "restatement" in field:
        effect = field["restatement"]
        projected["restatement"] = None if effect is None else {
            "affected_months": effect["affected_months"],
            "months": [_restated_period(r) for r in effect["months"]],
            "cumulative": None if effect["cumulative"] is None else _pick(effect["cumulative"], *_DELTAS)}
    if "statements" in field:
        projected["statements"] = _difference_tables(field["statements"])
    if "comparatives" in field:
        projected["comparatives"] = [{**_pick(p, "month", "before_archive", "after_archive"),
                                      "statements": _difference_tables(p["statements"])} for p in field["comparatives"]]
    if "opening" in field:
        opening = field["opening"]
        projected["opening"] = {**_pick(opening, "month", "as_of", "available", "reason"),
                                "rows": _difference_rows(opening["rows"])}
    return {**_pick(item, "id", "kind", "heading", "paragraphs"), "fields": projected}


def get_report_notes(api, month, source="formal", section=None, item_id=None, offset=0, limit=25):
    _page(offset, limit)
    if section is not None and (not isinstance(section, str) or not 1 <= len(section) <= 2048):
        raise ValueError("附注章节无效。")
    if item_id is not None and section is None:
        raise ValueError("选取附注条目时请同时指定章节。")
    source, query = _select(api, month, source)
    statements = api.get("/api/statements", **query)
    if (statements.get("month") != month or statements.get("archive") != query.get("asof")
            or bool(statements.get("as_issued")) != ("asof" in query)):
        raise ValueError("附注期间或来源与请求不一致。")
    result = {"book": api.book_label, "month": month, "source": source}
    notes = statements.get("notes")
    if notes is None:
        return {**result, "status": "not_disclosed", "sections": []}
    if notes["month"] != month:
        raise ValueError("附注期间与报表期间不一致。")
    result["notes_version"] = notes["version"]
    if section is None:
        return {**result, "status": "available", "sections": [
            {**_pick(s, "key", "title", "standard", "empty", "note"), "item_count": len(s["items"])}
            for s in notes["sections"]]}
    selected = next((s for s in notes["sections"] if s["key"] == section), None)
    if selected is None:
        return {**result, "section": section, "status": "section_not_disclosed"}
    result.update(_pick(selected, "title", "standard", "note"), section=section)
    items = selected["items"]
    if item_id is not None:
        items = [item for item in items if item.get("id") == item_id]
        if not items:
            return {**result, "status": "item_not_found"}
    window = _window(items, offset, limit)
    rows = [_note_item(i) for i in window["rows"]]
    if "formats" in notes:
        fields_by_kind = {}
        for row in rows:
            fields_by_kind.setdefault(row["kind"], set()).update(row["fields"])
        result["formats"] = {
            kind: [_pick(f, "key", "label", "type") for f in notes["formats"].get(kind, []) if f["key"] in fields]
            for kind, fields in fields_by_kind.items()}
    return {**result, "status": "no_events" if selected["empty"] else "available", **window, "rows": rows}


def get_report_detail(api, drill_ref, detail="components", offset=0, limit=25):
    _page(offset, limit)
    if detail not in ("components", "postings"):
        raise ValueError("请选择项目构成或相关分录。")
    if (not isinstance(drill_ref, dict) or set(drill_ref) != set(_REF["required"]) or
            any(not isinstance(value, str) or not value or len(value) > 2048 for value in drill_ref.values())):
        raise ValueError("请使用报表单元格返回的完整 drill_ref。")
    month, table, key = drill_ref["month"], drill_ref["table"], drill_ref["column"]
    _check_month(key)
    if table not in ("bs", "is") or drill_ref["source"] == "formal":
        raise ValueError("必须使用报表签发的具体来源和支持的报表项目。")
    source, query = _select(api, month, drill_ref["source"])
    view = _report_view(api, query, source)
    row = next((r for r in view[table + "_rows"] if r["id"] == drill_ref["row_id"]), None)
    column = next((c for c in view["columns"] if c["key"] == key), None)
    if not row or not column or _enabled_ref(row, key, month, source, table) != drill_ref:
        raise ValueError("报表明细引用无效或来源已变，请重新读取该项目。")
    args = _pick(drill_ref, "table", "row_id", "column", "revision")
    data = api.get("/api/report-drill", **query, **args)
    origin = data["origin"]
    if (_pick(origin, *args) != args or
            (origin["source"], origin.get("archive")) != (column["source"], column["archive"])):
        raise ValueError("明细的期间或来源与报表项目不一致。")
    result = {"book": api.book_label, "month": month, "source": source, "detail": detail,
              "origin": _pick(origin, "table", "row_id", "column", "title", "as_of", "source",
                              "archive", "revision"), "measure": data["measure"], "currency": data["currency"],
              "reconcile": _pick(data["reconcile"], "expected", "actual", "rounding", "difference", "complete")}
    if detail == "components":
        window = _window(data["rows"], offset, limit)
        components = []
        for item in window["rows"]:
            projected = _pick(item, "id", "parent_id", "kind", "label", "account", "value_cny", "symbol")
            if item.get("native") is not None:
                projected["native"] = _pick(item["native"], "currency", "amount")
            components.append(projected)
        return {**result, "status": "available", **window, "rows": components}
    if data.get("journal") is None:
        return {**result, "status": "postings_unavailable"}
    groups = [g["rows"] for g in data["journal"]["months"]]
    total = sum(len(group) for group in groups)
    postings = islice(chain.from_iterable(groups), min(offset, total), min(offset + limit, total))
    return {**result, "status": "available", "total": total, "offset": offset,
            "next_offset": offset + limit if offset + limit < total else None,
            "rows": [_pick(r, "voucher", "line", "date", "acct", "ccy", "dr_raw", "cr_raw", "dr", "cr",
                           "narration", "narration_full") for r in postings]}


def get_cash_summary(api, date_from=None, date_to=None):
    query = {"basis": "actual_cash"}
    if date_from is not None or date_to is not None:
        try:
            start, end = (date.fromisoformat(s) for s in (date_from, date_to))
        except (TypeError, ValueError):
            raise ValueError("起止日期须成对提供，格式为 YYYY-MM-DD。") from None
        if (start.isoformat(), end.isoformat()) != (date_from, date_to) or start > end:
            raise ValueError("收付起止日期无效。")
        query.update(date_from=date_from, date_to=date_to)
    data = api.get("/api/daily-view", **query)
    flow = data["flow"]
    if flow.get("basis") != "actual_cash":
        raise ValueError("当前程序未提供实际收付口径。")
    return {"book": api.book_label, "basis": flow["basis"], "currency": data["currency"],
            "period": _pick(data["period"], "from", "to", "empty", "has_activity"),
            "source": _pick(data["source"], "kind", "revision"), "complete": flow["actual_cash_complete"],
            **_pick(flow, "income", "expense", "surplus"),
            "spend_cats": [_pick(c, "name", "v") for c in flow["spend_cats"]],
            "income_cats": [_pick(c, "name", "v") for c in flow["income_cats"]],
            "unresolved_transactions": flow["reconciliation"]["unresolved_transactions"]}


_SELECTOR = {"month": _MONTH_FIELD, "source": _SOURCE_FIELD}
_DATE = {"type": "string", "format": "date"}
TOOLS = [
    ("list_report_versions", "列出账本保留的发行版本和各期间的正式版。可选单月。", _schema({"month": _MONTH_FIELD}),
     "read", list_report_versions),
    ("get_report", "读取一张月报及比较列，返回可钻取单元格的 drill_ref。bs 资产负债、is 损益、cf 现金流、equity 权益变动。",
     _schema({**_SELECTOR, "table": {"type": "string", "enum": list(_TABLES)}, **_PAGING}, ("month", "table")),
     "read", get_report),
    ("get_report_notes", "读取相同来源的附注。省略 section 列出章节，指定章节后可按条目 ID 筛选。决议影响按整项读取。",
     _schema({**_SELECTOR, "section": {**_TEXT, "description": "取该发行版章节目录返回的 key。"}, "item_id": _TEXT,
              **_PAGING}, ("month",)), "read", get_report_notes),
    ("get_report_detail", "原样传回 get_report 给出的 drill_ref，查看项目构成或有据可查的相关分录。",
     _schema({"drill_ref": _REF, "detail": {"type": "string", "enum": ["components", "postings"]}, **_PAGING},
             ("drill_ref",)), "read", get_report_detail),
    ("get_cash_summary", "查看实际收付总额、净额及大类。追问子类或大额单笔用 get_cash_breakdown；比较月份用 compare_cash_months。",
     _schema({"date_from": _DATE, "date_to": _DATE}), "read", get_cash_summary),
]
