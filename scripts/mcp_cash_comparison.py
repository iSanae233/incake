""
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal

from core.adapters.root_lock import locked_workspace
from core.composition.ledger_queries import queries
from core.contracts.errors import WalletError
from core.daily_summary import reliable_boundaries
from mcp_reports import _check_month


def _bounds(month, today):
    _check_month(month)
    start = date.fromisoformat(month + "-01")
    if start > today:
        raise ValueError("所选月份还未开始。")
    end = start.replace(day=monthrange(start.year, start.month)[1])
    return start, min(end, today), end


def _windows(month, compare_to, window, today):
    start, end, last = _bounds(month, today)
    if compare_to is None:
        if start == date.min:
            raise ValueError("该月没有可用的上一自然月。")
        compare_to = (start - timedelta(days=1)).isoformat()[:7]
    if compare_to == month:
        raise ValueError("请选择两个不同的月份。")
    other_start, other_end, other_last = _bounds(compare_to, today)
    if window not in ("auto", "calendar"):
        raise ValueError("请选择 auto 或 calendar 比较范围。")
    aligned = window == "auto" and (end < last or other_end < other_last)
    if aligned:
        day = min(end.day, other_end.day)
        end, other_end = end.replace(day=day), other_end.replace(day=day)
    return ("same_elapsed_days" if aligned else "calendar",
            (start, end, last), (other_start, other_end, other_last))


def _read_month(api, period, direction):
    start, end, last = period
    data = api.get("/api/daily-view", basis="actual_cash", date_from=start.isoformat(), date_to=end.isoformat())
    actual = data["period"]
    flow = data["flow"]
    if (flow.get("basis") != "actual_cash" or (actual.get("from"), actual.get("to"))
            != (start.isoformat(), end.isoformat()) or data["source"]["kind"] != "current_ledger"):
        raise ValueError("当前账本返回的口径或期间与查询不一致。")
    first = actual["data_bounds"]["first"]
    _, reliable = reliable_boundaries(api.root, date.fromisoformat(first) if first else None,
                                      policy_files=queries.report_files.policy_files)
    if reliable is None:
        coverage = "empty_book"
    elif end < reliable:
        coverage = "before_history"
    elif start < reliable:
        coverage = "partial_history"
    else:
        coverage = "in_history"
    has_history = coverage in ("in_history", "partial_history")
    fields = ("income", "expense", "surplus")
    summary = {"month": start.isoformat()[:7], "from": start.isoformat(), "to": end.isoformat(),
               "full_month": end == last, "history_coverage": coverage,
               "reliable_from": reliable.isoformat() if reliable else None,
               "has_activity": actual["has_activity"], "cash_complete": flow["actual_cash_complete"],
               "unresolved_transactions": flow["reconciliation"]["unresolved_transactions"],
               "revision": data["source"]["revision"],
               "totals": {key: flow[key] if has_history else None for key in fields}}
    categories = flow["spend_cats" if direction == "expense" else "income_cats"]
    return summary, {row["name"]: Decimal(str(row["v"])) for row in categories}, data["currency"]


def _amount(value):
    return format(value if value else Decimal(0), ".2f")


def _difference(now, prior):
    change = now - prior
    return {"current": _amount(now), "baseline": _amount(prior), "delta": _amount(change),
            "percent_change": _amount(change * 100 / prior) if prior > 0 else None}


def _compare(api, current_period, previous_period, direction, window, limit):
    current, now, currency = _read_month(api, current_period, direction)
    prior, before, prior_currency = _read_month(api, previous_period, direction)
    if prior_currency != currency:
        raise ValueError("两个期间的本位币不一致，无法直接比较。")
    comparable = all(m["history_coverage"] == "in_history" and m["cash_complete"] for m in (current, prior))
    result = {"book": api.book_label, "basis": "actual_cash", "currency": currency, "direction": direction,
              "window": window, "current": current, "baseline": prior, "comparable": comparable,
              "differences": None, "increases": None, "decreases": None}
    if comparable:
        result["differences"] = {k: _difference(Decimal(str(current["totals"][k])), Decimal(str(prior["totals"][k])))
                                 for k in current["totals"]}
        changes = [(k, now.get(k, Decimal(0)), before.get(k, Decimal(0))) for k in sorted(now.keys() | before.keys())]
        ranked = sorted(changes, key=lambda x: -abs(x[1] - x[2]))
        for name, increasing in (("increases", True), ("decreases", False)):
            rows = [(k, a, b) for k, a, b in ranked if a != b and (a > b) == increasing]
            result[name + "_count"] = len(rows)
            result[name] = [{"category": k, **_difference(a, b)} for k, a, b in rows[:limit]]
    return result


def compare_cash_months(api, month, compare_to=None, direction="expense", window="auto", limit=10):
    if direction not in ("expense", "income") or type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("方向须为 expense 或 income，每组返回 1 至 50 项。")
    mode, current, previous = _windows(month, compare_to, window, date.today())
    try:
        # Both reads and their history boundaries must describe one physical book at one point in time.
        with locked_workspace(api.main_root(None)):
            return _compare(api, current, previous, direction, mode, limit)
    except WalletError as exc:
        raise ValueError("账本正忙，请稍后重新比较两个期间。") from exc


MONTH = {"type": "string", "pattern": r"^[0-9]{4}-(0[1-9]|1[0-2])$"}
TOOLS = [
    ("compare_cash_months", "比较两个月的实际收付、净额和分类增减。默认比上个自然月；涉及进行中月份时 auto 按两期相同已过天数比较，calendar 按各月实际可用截止日。历史不完整时返回原因并保留已知数。",
     {"type": "object", "additionalProperties": False, "required": ["month"], "properties": {
         "month": MONTH, "compare_to": MONTH, "direction": {"type": "string", "enum": ["expense", "income"]},
         "window": {"type": "string", "enum": ["auto", "calendar"]},
         "limit": {"type": "integer", "minimum": 1, "maximum": 50}}}, "read", compare_cash_months),
]
