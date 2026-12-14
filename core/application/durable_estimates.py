""








import copy
import datetime
import re
from pathlib import Path

from core.domain import policy_rules as policy
from core.application import month_status
from core.contracts import request_memo
from core.domain import accounting_policy


MONTH_RE = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")


class DurableError(Exception):
    """输入不合法。field 供前端定位控件。"""

    def __init__(self, msg, field=None):
        super().__init__(msg)
        self.field = field


class Conflict(Exception):
    """rev 不匹配——文件在编辑期间被别处改过。"""

    def __init__(self, rev):
        self.rev = rev
        super().__init__("台账文件已被其他地方改动")








def _last_issued_month(root, *, queries):
    reads = queries.month_reads
    return max((month for month in reads.known_months(root) if reads.has_issued(root, month)), default=None)


def _decision_day(estimate, clean):
    today = datetime.date.today()
    supplied = estimate.get("decided_on")
    day = today
    if supplied not in (None, ""):
        try:
            day = datetime.date.fromisoformat(supplied)
        except (TypeError, ValueError):
            raise DurableError("决议日期应为有效的 YYYY-MM-DD。", "decided_on") from None
        if day.isoformat() != supplied:
            raise DurableError("决议日期应为有效的 YYYY-MM-DD。", "decided_on")
        if day > today:
            raise DurableError("决议日期不能晚于登记日。", "decided_on")
    if clean["from"] < day.isoformat()[:7]:
        raise DurableError(
            f"生效月 {clean['from']} 早于决议所在月份 {day.isoformat()[:7]}。"
            "请选择当月或以后月份。有明确的历史决议时，可以填写实际决议日期。", "from")
    if len(clean["reason"]) < 5:
        raise DurableError("填写至少 5 个字的变更理由，供报表附注引用。", "reason")
    return day.isoformat()


def validate_estimate(root, estimate, require_reason=True, *, queries):
    if not isinstance(estimate, dict):
        raise DurableError("请提供固定资产估计变更。", "estimate")
    eff = str(estimate.get("from") or "")
    if not MONTH_RE.fullmatch(eff):
        raise DurableError(f"生效月应为 YYYY-MM：{eff}", "from")
    issued = _last_issued_month(Path(root), queries=queries)
    if issued and eff <= issued:
        raise DurableError(
            f"生效月 {eff} 必须晚于最后已发行月份 {issued}。"
            "会计估计变更从符合条件的生效月起适用。", "from")
    fields = {}
    if estimate.get("life_months") is not None:
        v = estimate["life_months"]
        if not isinstance(v, int) or not 1 <= v <= 1200:
            raise DurableError("折旧年限应为 1-1200 个月的整数", "life_months")
        fields["life_months"] = v
    if estimate.get("residual_rate") is not None:
        try:
            v = float(estimate["residual_rate"])
        except (TypeError, ValueError):
            raise DurableError("残值率应为 0-0.9 的数", "residual_rate")
        if not 0 <= v <= 0.9:
            raise DurableError("残值率应为 0-0.9 的数", "residual_rate")
        fields["residual_rate"] = v
    if estimate.get("method"):
        allowed = policy.IMPLEMENTED["fixed_assets.method"]
        if str(estimate["method"]) not in allowed:
            raise DurableError(f"折旧方法应为 {sorted(allowed)} 之一", "method")
        fields["method"] = str(estimate["method"])
    if not fields:
        raise DurableError("至少要改一项（年限 / 残值率 / 方法）", "estimate")
    clean = {"from": eff, **fields, "reason": str(estimate.get("reason") or "").strip()}
    if require_reason:
        clean["decided_on"] = _decision_day(estimate, clean)
    return clean


def _asset_for(items, fa_id):
    item = next((row for row in items if row["id"] == fa_id), None)
    if item is None:
        raise DurableError(f"台账里没有这件资产:{fa_id}", "id")
    return item


def _preview_effect(root, item, clean, *, queries):
    document, changes = queries.report_files.policy_files.pair(root)
    before = accounting_policy.depreciation_schedule(item, document, changes)
    cand = copy.deepcopy(item)
    cand.setdefault("estimates", []).append(clean)
    after = accounting_policy.depreciation_schedule(cand, document, changes)

    bm = {d.isoformat()[:7]: a for _, d, a in before["periods"]}
    am = {d.isoformat()[:7]: a for _, d, a in after["periods"]}
    eff = clean["from"]
    diffs = [{"month": m, "before": float(bm.get(m, 0)),
              "after": float(am.get(m, 0))}
             for m in sorted(set(bm) | set(am))
             if m >= eff and bm.get(m, 0) != am.get(m, 0)]
    return {
        "id": item["id"],
        "effective_from": eff,
        "monthly_before": float(bm.get(eff, 0)),
        "monthly_after": float(am.get(eff, 0)),
        "last_period_before": before["periods"][-1][1].isoformat()[:7]
        if before["periods"] else None,
        "last_period_after": after["periods"][-1][1].isoformat()[:7]
        if after["periods"] else None,
        "months_changed": len(diffs),
        "samples": diffs[:6],
        "restated_closed": 0,
    }


def preview(root, fa_id, estimate, *, queries):
    """Show a trial schedule and the reason an otherwise valid draft cannot be saved."""
    root = Path(root)
    item = _asset_for(queries.report_files.ledger_assets(root), fa_id)
    clean = validate_estimate(root, estimate, require_reason=False, queries=queries)
    blocker = None
    try:
        _decision_day(estimate, clean)
    except DurableError as error:
        blocker = {"field": error.field, "detail": str(error)}
    return {**_preview_effect(root, item, clean, queries=queries),
            "can_save": blocker is None, "save_blocker": blocker}


def append_estimate(root, rev, fa_id, estimate, *, queries, storage, require_write):
    """追加一条逐件估计变更。读-改-写整文件（保留头部注释），rev 乐观锁。"""
    with storage.locked(root) as physical, request_memo.fresh():
        require_write(physical)
        return _append(physical, rev, fa_id, estimate, queries=queries, storage=storage)


def _append(root, rev, fa_id, estimate, *, queries, storage):
    root = Path(root)
    if queries.month_reads.active_run(root):
        raise DurableError("有结账任务正在运行，改台账要等它跑完", "busy")
    cur = storage.revision(root)
    if rev is not None and rev != cur:
        raise Conflict(cur)

    clean = validate_estimate(root, estimate, queries=queries)
    items = queries.report_files.ledger_assets(root)
    item = _asset_for(items, fa_id)
    pv = _preview_effect(root, item, clean, queries=queries)
    clean["effect"] = {
        "monthly_before": pv["monthly_before"],
        "monthly_after": pv["monthly_after"],
        "last_period_before": pv["last_period_before"],
        "last_period_after": pv["last_period_after"],
    }

    item.setdefault("estimates", []).append(clean)

    storage.replace(root, items)
    return {"rev": storage.revision(root), "item": item}



def _month_end(month):
    import calendar
    y, m = int(month[:4]), int(month[5:7])
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def snapshot(root, *, queries, read_revision):
    ""












    root = Path(root)
    closed = month_status.last_closed_month(root, queries=queries)
    issued = _last_issued_month(root, queries=queries)
    current_month = datetime.date.today().isoformat()[:7]
    ref = closed or current_month
    cutoff = _month_end(ref)
    facts = queries.report_files.policy_files.pair(root)
    pol, changes = facts
    eff = policy.effective(ref, pol, changes=changes).get("fixed_assets", {}) or {}

    items = []
    for it in queries.report_files.ledger_assets(root):
        sched = policy.depreciation_schedule(it, pol=pol, changes=changes)
        acc = policy.accum_through(sched, cutoff)
        seg = accounting_policy.current_segment(sched, ref)
        items.append({
            "id": it["id"], "name": sched["name"],
            "date": sched["bought"].isoformat(),
            "cost": float(sched["cost"]), "ccy": sched["ccy"],
            "life_months": int(seg["life_months"]) if seg
            else sched["life_months"],
            "residual_rate": float(seg["residual_rate"]) if seg
            else float(sched["residual_rate"]),
            "method": seg["method"] if seg else sched["method"],
            "monthly": float(seg["monthly"]) if seg
            else float(sched["monthly"]),
            "k": acc["k"], "accum": float(acc["accum"]),
            "net": float(sched["cost"] - acc["accum"]),
            "dep_end": sched["periods"][-1][1].isoformat()[:7]
            if sched["periods"] else None,
            "segments": [{
                "from_month": s["from_month"],
                "life_months": int(s["life_months"]),
                "residual_rate": float(s["residual_rate"]),
                "method": s["method"],
                "monthly": float(s["monthly"]),
            } for s in sched["segments"]],
            "estimates": it.get("estimates") or [],
            "schedule": [{"month": d.isoformat()[:7], "amount": float(a)}
                         for _, d, a in sched["periods"]],
        })

    return {
        "rev": read_revision(root),
        "last_closed_month": closed,
        "last_issued_month": issued,
        "earliest_effective": max(current_month, policy._next_month(issued)) if issued else current_month,
        "policy": {
            "treatment": eff.get("treatment", "capitalize"),
            "method": eff.get("method", "straight_line"),
            "life_months": eff.get("life_months", 36),
            "residual_rate": float(eff.get("residual_rate", 0.10)),
            "capitalize_min": eff.get("capitalize_min", {}),
        },
        "items": items,
    }
