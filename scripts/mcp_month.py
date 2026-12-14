"""Local MCP views and review drafts. Only Ledger's own UI finalizes financial changes."""
import re
from urllib.parse import urlencode


MONTH = {"type": "string", "pattern": r"^[0-9]{4}-(0[1-9]|1[0-2])$", "description": "账本月份 YYYY-MM"}
CORRECTION_ID = {"type": "string", "pattern": r"^cor-[0-9a-f]{32}$"}
TEXT = {"type": "string", "minLength": 1, "maxLength": 256}
REQUEST_ID = {**TEXT, "maxLength": 100, "description": "本次意图的唯一编号，重试同一次操作须沿用"}
OFFSET = {"type": "integer", "minimum": 0}
LIMIT = {"type": "integer", "minimum": 1, "maximum": 50}


def _schema(properties, *required):
    return dict(type="object", properties=properties, required=list(required), additionalProperties=False)


def _month(value):
    if not isinstance(value, str) or not re.fullmatch(MONTH["pattern"], value) or value.startswith("0000-"):
        raise ValueError("请用 YYYY-MM 指定账本月份。")
    return value


def _correction_path(value):
    if not isinstance(value, str) or not re.fullmatch(CORRECTION_ID["pattern"], value):
        raise ValueError("请使用更正草稿返回的编号。")
    return "/api/corrections/" + value


def _pick(data, *fields):
    return {field: data[field] for field in fields if field in data}


def _page(rows, offset, limit):
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("请提供非负起始位置，每页 1 到 50 项。")
    return {"items": rows[offset:offset + limit], "total": len(rows),
            "next_offset": offset + limit if offset + limit < len(rows) else None}


def _correction_href(correction_id):
    return "/app/books/corrections?" + urlencode({"correction": correction_id})


def _run(row):
    if row is None:
        return None
    return _pick(row, "run_id", "month", "stage", "started", "finished", "running", "exit_code", "cancelled")


def month_workflow(api, month):
    month = _month(month)
    detail = api.get("/api/months/" + month)
    work = detail["workflow"]
    if detail["month"] != month or work["version"] != 1:
        raise ValueError("未取得本月工作流，请重新读取。")
    financial = _pick(work["financial"], "has_posted", "has_issued", "posting_current", "issued_archive")
    actions = []
    for action in work["actions"]:
        if action["stage"] not in ("apply", "close"):
            continue
        blockers = [_pick(item, "code", "detail", "href", "targets") for item in work["blockers"]
                    if item["id"] in action["blocker_ids"]]
        actions.append({**_pick(action, "id", "label", "enabled", "href"), "blockers": blockers})
    return {"month": month, "state": detail["state"], "financial": financial, "label": work["label"],
            "recommended_step": work["recommended_step"], "steps": work["steps"], "actions": actions,
            "counts": detail["counts"], "active_run": _run(detail["active_run"]),
            "recent_runs": [_run(row) for row in detail["runs"]],
            "historical_corrections_href": "/app/books/corrections?" + urlencode({"month": month}),
            "confirmation": "入账和结账须在本机 incake 的相应步骤核对后执行；重新查询可看到任务及发行版本。"}


def _queue(api, month):
    queue = api.get("/api/queue/" + _month(month))
    if queue["month"] != month:
        raise ValueError("确认清单的月份已变化。")
    return queue


def _categories(actions):
    if "category" not in actions.get("allowed", []):
        return []
    return [_pick(item, "account", "name") for item in actions["category_accounts"]]


def month_review_items(api, month, section="queue", offset=0, limit=15):
    month = _month(month)
    if section == "closing":
        issues = api.get("/api/months/" + month + "/review-issues")
        if issues["month"] != month:
            raise ValueError("月末待办的月份已变化。")
        rows = [_pick(item, "id", "code", "object", "severity", "amount", "currency", "detail", "action", "href")
                for item in issues["items"]]
        return {"month": month, "section": section, **_page(rows, offset, limit)}
    if section != "queue":
        raise ValueError("请选择核对队列或月末待办。")
    queue = _queue(api, month)
    rows = []
    for group in queue["groups"]:
        if group["resolved"]:
            continue
        actions = group["actions"]
        rows.append({**_pick(group, "id", "date", "reason", "decision_label", "decision_issue", "duplicate_count"),
                     **_pick(actions, "amount", "currency", "direction", "allowed"),
                     "rows": [_pick(r, "payee", "display_narration", "counter_cn") for r in group["rows"]],
                     "categories": _categories(actions)})
    return {"month": month, "section": section, "queue_revision": queue["rev"], "counts": queue["counts"],
            **_page(rows, offset, limit)}


def _draft_info(draft):
    return {**_pick(draft, "id", "state", "revision", "months", "summary", "allowed_actions"),
            "ledger_href": _correction_href(draft["id"])}


def draft_month_category(api, month, group_id, queue_revision, account, request_id):
    queue = _queue(api, month)
    if not queue_revision or queue["rev"] != queue_revision:
        raise ValueError("确认清单已有变化，请重新读取后核对。")
    group = next((row for row in queue["groups"] if row["id"] == group_id), None)
    if not group or not any(row["account"] == account for row in _categories(group["actions"])):
        raise ValueError("该记录没有此分类选项，请在本月核对清单查看可选科目。")
    body = {"operations": [{"type": "queue_decisions", "month": month, "queue_revision": queue_revision,
                            "decisions": {group_id: {"account": account}}}],
            "reason": {"code": "wrong_category", "text": "", "confirmed": False},
            "idempotency_key": "mcp-month-queue:" + request_id}
    return _draft_info(api.post("/api/corrections", body)["correction"])


def _voucher_category(api, month, entry_id):
    view = api.get("/api/vouchers", month=_month(month), entry_id=entry_id)
    ref, form = view["voucher_ref"], view["edit_form"]
    if ref["month"] != month or ref["entry_id"] != entry_id or ref.get("archive") or view.get("as_issued"):
        raise ValueError("请选择本月的当前凭证。")
    options = []
    if form["available"] and form["business_mode"] == "manual" and "category" in form["business_fields"]:
        values = view.get("edit_values") or {}
        if values.get("kind") in ("income", "expense"):
            query = {k: values[k] for k in ("kind", "account_id", "sub_account", "currency") if values.get(k)}
            choices = api.get("/api/corrections/options", target_locator=ref["locator"], months=month,
                              date=view["transaction"]["date"], **query)["manual_options"]
            options = [_pick(item, "account", "name") for item in choices["categories"]
                       if item.get("root") in ("Income", "Expenses")]
    elif form["available"] and form["business_mode"] == "decision":
        business = view.get("business_edit") or {}
        if business.get("available") and business.get("group"):
            options = _categories(business["group"]["actions"])
    return view, options


def voucher_category_options(api, month, entry_id):
    view, options = _voucher_category(api, month, entry_id)
    form = view["edit_form"]
    return {"month": month, "entry_id": entry_id, "version": form["version"], "categories": options,
            "current": _pick(view.get("entry_view") or {}, "category", "category_cn"),
            "reason": form.get("reason") if options else form.get("reason") or "该笔凭证暂无可选普通收支分类。"}


def draft_voucher_category(api, month, entry_id, version, account, request_id):
    view, options = _voucher_category(api, month, entry_id)
    form = view["edit_form"]
    if form["version"] != version:
        raise ValueError("凭证已有变化，请重新查看当前分类和版本。")
    if not any(row["account"] == account for row in options):
        raise ValueError("请选择这笔凭证支持的分类。")
    changes = {"manual": {"category": account}} if form["business_mode"] == "manual" else {"decision": {"account": account}}
    intent = {"target": view["voucher_ref"], "version": version, "changes": changes}
    route = "/api/vouchers/adjust"
    plan = api.post(route, {**intent, "phase": "inspect"})
    if plan["outcome"] == "noop" and plan["next_action"] == "none":
        return {"outcome": "unchanged", "month": month, "entry_id": entry_id}
    if plan["outcome"] != "preview_required" or plan["next_action"] != "preview" or not plan.get("plan_token"):
        raise ValueError("当前更正需要在 incake 中核对。")
    saved = api.post(route, {**intent, "phase": "save", "plan_token": plan["plan_token"],
                             "idempotency_key": "mcp-month-voucher:" + request_id})
    if saved["outcome"] != "draft":
        raise ValueError("未取得分类草稿，请先查询该凭证的更正记录。")
    return {"outcome": "draft", "id": saved["correction_id"], "revision": saved["revision"],
            "ledger_href": _correction_href(saved["correction_id"])}


def draft_month_reissue(api, month, request_id):
    """Adopt only the current month's pending changes via Ledger's checked draft command."""
    body = {"adopt_legacy": {"months": [_month(month)]}, "idempotency_key": "mcp-month-reissue:" + request_id}
    return _draft_info(api.post("/api/corrections", body)["correction"])


def preview_month_correction(api, correction_id, revision, request_id):
    receipt = api.post(_correction_path(correction_id) + "/preview",
                       {"revision": revision, "idempotency_key": "mcp-month-preview:" + request_id})
    if receipt["correction_id"] != correction_id:
        raise ValueError("预览回执与草稿不符。")
    return {"id": correction_id, "state": receipt["state"], "run": _run(receipt.get("run")),
            "ledger_href": _correction_href(correction_id), "next_tool": "month_correction_status"}


def _preview_snapshot(snapshot):
    if not isinstance(snapshot, dict):
        return None


    return {"transaction": _pick(snapshot.get("transaction") or {}, "id", "date", "payee"),
            "postings": [_pick(line, "account", "account_name", "units", "unit") for line in snapshot.get("postings", [])]}


def month_correction_status(api, correction_id):
    detail = api.get(_correction_path(correction_id))
    draft = detail["correction"]
    if draft["id"] != correction_id:
        raise ValueError("更正记录编号不符。")
    preview = detail["preview"]
    if preview is not None:
        preview = {**_pick(preview, "affected_months", "closed_months", "accounting_effect", "can_execute",
                           "no_changes", "blockers", "warnings"),
                   "operations": [{"operation_id": item["operation_id"],
                                   "before": _preview_snapshot(item.get("before")),
                                   "after": _preview_snapshot(item.get("after"))} for item in preview.get("operations", [])],
                   "current_balance_effects": [_pick(item, "account", "name", "currency", "before", "after", "delta")
                                               for item in preview.get("current_balance_effects", [])],
                   "months": [_pick(m, "month", "before_archive", "required_stages", "unit", "before", "after", "diff",
                                    "changed", "checks") for m in preview["months"]]}
    execution = detail["execution"]
    if execution is not None:
        result = execution.get("result")
        execution = {**_pick(execution, "state", "execution_id", "run_id", "phase", "committed", "error"),
                     "result": _pick(result, "months", "archives", "retention_pending") if result else None}
    return {**_draft_info(draft), "reason": draft.get("reason"),
            "operations": [_pick(item, "type", "operation_id", "summary", "display_changes") for item in draft["operations"]],
            "error": draft.get("error"), "preview": preview, "execution": execution,
            "confirmation": "需要执行时，在本机 incake 打开此更正记录，核实原因、影响和报表版本后确认。"}


TOOLS = [
    ("month_workflow", "查询本月步骤、入账及结账资格、阻塞、确认页面路径、任务历史与当前发行状态。",
     _schema({"month": MONTH}, "month"), "read", month_workflow),
    ("month_review_items", "分页查询尚待人工判断的记录及可选分类，或用 closing 查询结账前待办。",
     _schema({"month": MONTH, "section": {"type": "string", "enum": ["queue", "closing"]},
              "offset": OFFSET, "limit": LIMIT}, "month"), "read", month_review_items),
    ("draft_month_category", "为核对队列一项建议普通收支分类，保存可预览的草稿。使用返回的清单版本与科目。",
     _schema({"month": MONTH, "group_id": TEXT, "queue_revision": TEXT, "account": TEXT, "request_id": REQUEST_ID},
             "month", "group_id", "queue_revision", "account", "request_id"), "monthly", draft_month_category),
    ("voucher_category_options", "用当月当前凭证的 entry_id 读取可改分类与版本。",
     _schema({"month": MONTH, "entry_id": TEXT}, "month", "entry_id"), "read", voucher_category_options),
    ("draft_voucher_category", "保存当前已入账凭证的普通收支分类更正草稿，供预览与本机确认。",
     _schema({"month": MONTH, "entry_id": TEXT, "version": TEXT, "account": TEXT, "request_id": REQUEST_ID},
             "month", "entry_id", "version", "account", "request_id"), "monthly", draft_voucher_category),
    ("draft_month_reissue", "把已发行月份已有的、可采用的待处理改动整理为重发草稿。返回草稿版本及确认页面。",
     _schema({"month": MONTH, "request_id": REQUEST_ID}, "month", "request_id"), "monthly", draft_month_reissue),
    ("preview_month_correction", "在隔离候选账本计算指定草稿版本的影响，随后查询 month_correction_status。",
     _schema({"correction_id": CORRECTION_ID, "revision": TEXT, "request_id": REQUEST_ID},
             "correction_id", "revision", "request_id"), "monthly", preview_month_correction),
    ("month_correction_status", "查询持久化草稿、预览差异、阻塞、执行结果和新版归档。",
     _schema({"correction_id": CORRECTION_ID}, "correction_id"), "read", month_correction_status),
]
