"""Pure workflow issue classification and task selection from explicit facts."""
from dataclasses import dataclass
from core.contracts import month_admission


@dataclass(frozen=True)
class WorkflowInputs:
    state: dict
    directory: dict
    facts: dict
    rows: list
    by_id: dict
    pending: list[str]
    failed: list[str]
    counts: dict
    flags: dict
    stale: dict
    period: dict
    issued: bool
    posted: bool
    posting_current: bool
    available: bool
    active: dict | None
    root_issue: dict | None


def analyse(state, directory, facts):
    rows = directory["sources"]
    pending = [row["id"] for row in rows if (row["kind"] != "online" or row["status"] == "stale")
               and row["selectable"] and row["status"] in ("ready", "stale")]
    failed = [row["id"] for row in rows if (row.get("last_attempt") or {}).get("outcome") == "failed"]
    posted = facts["has_posted"]
    root_issue = facts.get("root_issue")
    recovering = bool(root_issue and root_issue["code"] == "apply_recovery_required")
    current = posted and not recovering and not state["stale"]["apply"]["flag"] and not facts.get("posting_issue")
    return WorkflowInputs(state, directory, facts, rows, {row["id"]: row for row in rows},
        pending, failed, state["counts"], state["flags"], state["stale"], state["period"],
        facts["has_issued"], posted, current, any(row["selectable"] for row in rows),
        facts.get("active_run"), root_issue)


def classify_source_issue(row, issue):
    attempt_failed = (row.get("last_attempt") or {}).get("outcome") == "failed"
    if row.get("disabled_reason") and row["kind"] == "online":
        kind, detail = "connection", "在线来源尚未配置连接，请先到对应账户设置。"
    elif attempt_failed:
        kind, detail = "retry", "部分来源上次读取失败，请查看原因后重试；旧有效结果仍保留。"
    elif row["status"] == "stale":
        kind, detail = "update", "部分来源的资料已有变化，需要更新识别。"
    elif row["kind"] == "online" and row["status"] != "current":
        kind, detail = "fetch", "部分在线来源尚未读取本期资料。"
    elif row["files"] and row["status"] == "ready":
        kind, detail = "identify", "部分账单已上传，尚未识别，请选择对应来源。"
    else:
        kind, detail = "upload", "部分来源尚未上传本期账单。"
    return kind, detail


@dataclass(frozen=True)
class TaskPlan:
    recommended: int
    label: str
    primary: tuple
    statuses: list
    summaries: list
    blockers: list


def finalise_actions(actions, blockers):
    output = {key: dict(value) for key, value in actions.items()}
    for name in ("extract", "apply", "close"):
        item = output[name]
        item["blocker_ids"] = [b["id"] for b in blockers.values() if name in b["blocks"]]
        item["enabled"] = bool(item["enabled"] and not item["blocker_ids"])
    return output


def valuation_at_close(ctx):
    """These confirmed acquisitions can be priced and posted by the month-end command."""
    return month_admission.valuation_at_close(
        ctx.counts, extracted=ctx.facts["extracted"], issued=ctx.issued,
        blocked_manual=ctx.flags["blocked_manual"], stale_extract=ctx.stale["extract"]["flag"],
        posting_issue=ctx.facts.get("posting_issue"))


def can_retry_apply(ctx):
    issue = ctx.root_issue or {}
    return (issue.get('code') == 'apply_recovery_required'
            and issue.get('pending_months') == [ctx.state['month']]
            and not ctx.issued and ctx.period['phase'] != 'future')


def choose(ctx, actions, blockers):
    state, directory, facts = ctx.state, ctx.directory, ctx.facts
    rows, by_id, pending, failed = ctx.rows, ctx.by_id, ctx.pending, ctx.failed
    counts, flags, stale, period = ctx.counts, ctx.flags, ctx.stale, ctx.period
    issued, posted, posting_current, available = ctx.issued, ctx.posted, ctx.posting_current, ctx.available
    active, root_issue = ctx.active, ctx.root_issue


    priority = ("run_active", "root_write", "sources_identify", "sources_update", "sources_retry",
                "sources_fetch", "sources_connection", "sources_upload",
                "extraction_outdated", "source_identity_recheck", "entries_unconfirmed", "manual_source_links",
                "apply_incomplete", "investment_funding_posting_required", "posting_outdated", "posting_required", "manual_month",
                "balances_unconfirmed", "account_reconciliation", "investment_funding_required", "presentation_review_required",
                "correction_required", "period_not_ended")
    rank = {code: i for i, code in enumerate(priority)}
    ordered = sorted(blockers.values(), key=lambda b: rank.get(b["id"], len(rank)))
    close_block = next((b for b in ordered if "close" in b["blocks"]), None)
    apply_block = next((b for b in ordered if "apply" in b["blocks"]), None)
    pricing = valuation_at_close(ctx)
    actionable_failure = any(by_id[key]["selectable"] for key in failed)
    unadopted = {item["source_id"] for item in directory["completeness"].get("advisories", ())
                 if item["code"] == "source_not_adopted"}
    funding_apply = actions.get("apply_investment_funding", {}).get("enabled")
    planning_pending = ([key for key in pending if key not in unadopted]
                        if posting_current or issued or funding_apply else pending)
    source_conflict = any(issue["code"] not in ("source_extraction_required", "period_not_ended")
                          for issue in directory["completeness"]["blockers"])
    collect_in_progress = (not issued and posting_current and period["phase"] == "in_progress"
                           and not facts["extracted"] and not counts.get("files") and not pending and not failed
                           and not any(row["files"] or row.get("last_success") for row in rows)
                           and not source_conflict
                           and not counts["unresolved"] and not state.get("correction_notices")
                           and not any(facts.get(key) for key in (
                               "identity_rechecks", "unconfirmed_balances", "close_review_blocker"))
                           and not stale["extract"]["flag"] and not active and not root_issue)
    first = ("upload" if collect_in_progress
             else ("extract" if actions["extract"]["enabled"] else "upload")
             if pending or actionable_failure or stale["extract"]["flag"]
             else "review" if facts["extracted"] and directory["completeness"]["can_review"]
             else next((b["action"] for b in ordered if b["source_ids"]), "extract" if available else "upload"))
    second = ("view_entries" if issued else "review" if counts["unresolved"] or state.get("correction_notices")
              else "prepare_close" if pricing else "view_entries" if posting_current else "apply" if actions["apply"]["enabled"]
              else apply_block["action"] if apply_block else "review")
    third = ("reports" if issued else "close" if actions["close"]["enabled"]
             else close_block["action"] if close_block else "review")
    recommended = (3 if issued else 1 if planning_pending or actionable_failure or stale["extract"]["flag"]
                   else 3 if counts.get("prepaid_due") and actions["close"]["enabled"] and not facts["extracted"]
                   else 1 if collect_in_progress
                   else 1 if not facts["extracted"] and not posted
                   else 2 if counts["unresolved"] or state.get("correction_notices")
                   else 3 if period["phase"] == "ended" and (pricing or third == "apply_investment_funding")
                   else 2 if not posting_current
                   else 2 if period["phase"] != "ended" else 3)
    if active:
        recommended, first = 1, "view_run"
    elif can_retry_apply(ctx):
        recommended, first, second = 2, "apply", "apply"
    elif root_issue and root_issue["code"] == "apply_recovery_required" and blockers["root_write"]["action"] == "review":
        recommended, first, second = 2, "review", "review"
    elif root_issue:
        recommended, first = 1, blockers["root_write"]["action"]
    statuses = [
        "outdated" if any(row["status"] == "stale" for row in rows) else "pending" if pending or failed
        else "done" if facts["extracted"] else "ready" if available else "pending",
        "done" if issued else "pending" if counts["unresolved"] else "ready" if pricing else "outdated" if stale["apply"]["flag"] else "done" if posting_current
        else "ready" if actions["apply"]["enabled"] else "blocked",
        "done" if issued else "ready" if actions["close"]["enabled"] else "blocked",
    ]
    summaries = [
        f"{len(pending)} 个来源待识别或更新，{len(failed)} 个来源上次读取失败。" if pending or failed
        else "已有识别结果；仍可选择来源重新读取。" if facts["extracted"] else "请上传资料或选择已连接的在线来源。",
        "本期入账记录已归档。" if issued else f"还有 {counts['unresolved']} 笔记录待核对。" if counts["unresolved"]
        else "分类已确认，固定资产将在月末结账时完成计价和入账。" if pricing
        else "预付服务已确认，入账时将自动核实交易日汇率。" if counts.get("prepaid_valuation")
        else "已有入账记录，新资料尚待识别；识别后再核对差异。" if posting_current and planning_pending
        else "已有入账记录，可以继续补充本月账单。" if collect_in_progress
        else "已有入账记录，当前识别结果已采用。" if posting_current
        else "已入账记录仍保留，本次识别或确认变更尚待入账。" if posted else "核对记录后确认入账，期末余额也在这里核对。",
        "本期已出具报表。" if statuses[2] == "done"
        else "本期有到期预付服务，结账时确认本期摊销费用。" if actions["close"]["enabled"] and counts.get("prepaid_due")
        else "已满足月结条件，可结账生成报表。" if actions["close"]["enabled"]
        else close_block["detail"] if close_block else "请先完成识别与入账，再检查本月结账条件。",
    ]
    if active or root_issue:
        statuses[0] = "blocked"
        summaries[0] = "任务正在执行，可查看进度；暂不能重复启动。" if active else blockers["root_write"]["detail"]
    manual_only = directory["completeness"].get("manual_only") and not issued and not active and not root_issue
    if manual_only:
        # The month can have zero transactions. Do not invent a posting or
        # offer to upload an unrelated statement in order to reach its close.
        first = "balances"
        statuses[0] = "done"
        summaries[0] = "本期按账户手动核对。"
        if not counts["unresolved"] and not state.get("correction_notices"):
            second = "balances"
            complete = "account_reconciliation" not in blockers
            statuses[1] = "done" if complete else "pending"
            summaries[1] = "本期账户已核对。" if complete else blockers["account_reconciliation"]["detail"]
            recommended = 3 if complete and period["phase"] == "ended" else 2
    primary = (first, second, third)
    label = ("处理中" if active else "待恢复" if root_issue else "已结账" if issued else "待重试" if actionable_failure
             else "资料待更新" if stale["extract"]["flag"] or any(by_id[key]["status"] == "stale" for key in pending)
             else "待核对" if manual_only and "account_reconciliation" in blockers
             else "待结账" if manual_only and actions["close"]["enabled"]
             else "进行中" if manual_only and period["phase"] == "in_progress"
             else "待识别" if planning_pending
             else "待补资料" if not facts["extracted"] and not posted
             else "待核对" if counts["unresolved"] or state.get("correction_notices")
             else "待结账" if pricing and period["phase"] == "ended" else "待期末计价" if pricing
             else "待入账" if not posting_current else "进行中" if period["phase"] == "in_progress"
             else "尚未开始" if period["phase"] == "future" else "待结账" if actions["close"]["enabled"]
             else "待核对" if facts.get("unconfirmed_balances") or facts.get("close_review_blocker")
             else "待补资料")
    return TaskPlan(recommended, label, primary, statuses, summaries, ordered)
