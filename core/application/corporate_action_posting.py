"""Prepare split entries on an explicit inventory and commit under posting admission."""
from datetime import date
from decimal import Decimal

from core import corporate_actions as ca, invest_view, lots
from core.contracts.errors import CorrectionError
from core.ledger_months import impacted_closed


def month_bounds(month):
    import calendar
    from datetime import date
    y, m = int(month[:4]), int(month[5:7])
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def positions_before(entries, fiat, on):
    cutoff = on
    kept = [e for e in entries if getattr(e, "date", None) and e.date < cutoff]
    out = {}
    for (account, ccy), evs in invest_view.instrument_events(kept, fiat).items():
        res = lots.run(evs, qty_exp=None)
        rows = [{"date": l["date"], "qty": l["qty"],
                 "unit_cost": l["unit_cost"]} for l in res["lots"]
                if l["qty"] > 0]
        if rows:
            out[(account, ccy)] = {"lots": rows, "cost_ccy": res["cost_ccy"],
                                   "ending_cost": res["ending_cost"]}
    return out


def plan(entries, fiat, month, equities, symbols, splits, fetch_splits):
    start, end = month_bounds(month)
    held = positions_before(entries, fiat, end)          # 月末口径先看有哪些标的
    symbols_held = sorted({ccy for _, ccy in held})





    want = [s for s in symbols_held
            if s in equities and (not symbols or s in symbols)]

    if splits is None:
        raw = fetch_splits(want, start, end)
        events = {sym: [ca.split_event(sym, r["date"], r["numerator"],
                                       r["denominator"], source="yahoo")
                        for r in rows] for sym, rows in raw.items()}
    else:
        events = splits

    actions, skipped = [], []
    for sym in want:
        hits = ca.splits_in_period(events.get(sym) or [], start, end)
        if not hits:
            continue
        for ev in hits:
            # 批次按**该次拆股生效日之前**取（同月两次拆股时第二次要吃
            # 第一次的结果，所以逐次各取一遍，不是一次取完套两个比）
            pos = positions_before(entries, fiat, ev.date)
            bucket = next(((k, v) for k, v in pos.items() if k[1] == sym),
                          None)
            if bucket is None:
                skipped.append((sym, f"{ev.date} 拆股生效日之前无持仓，"
                                     f"无批次可重整"))
                continue
            (account, _), info = bucket
            actions.append({
                "account": account, "symbol": sym, "on": ev.date,
                "numerator": ev.numerator, "denominator": ev.denominator,
                "lots": info["lots"], "ccy": info["cost_ccy"],
                "source": ev.source or "yahoo",
            })
    return {"actions": actions, "text": ca.split_entries(actions), "symbols": want,
            "events": events, "skipped": skipped}


def post(context, expected, *, posting, plan_again, has_issued, list_months, pending_apply_months):
    month = context.month
    with posting.admit(context):
        if pending_apply_months(context.root):
            raise CorrectionError("请先恢复未完成的入账。", code="apply_recovery_required", status=409)
        if impacted_closed(context.root, [month], has_issued=has_issued, list_months=list_months):
            raise CorrectionError("已发行月份的公司行动须走更正流程。", code="closed_period", status=409)
        current = plan_again(expected["events"])
        if current["symbols"] != expected["symbols"] or current["text"] != expected["text"]:
            raise CorrectionError("公司行动的持仓或指定标的已变化，请重新预览。", code="stale_plan", status=409)
        with posting.open_journal().transaction((("operation", "corporate-actions"),)) as writer:
            return posting.write_corporate_actions(current["text"], writer=writer)


