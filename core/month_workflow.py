"""Pure workflow assembly over explicit facts and semantic navigation helpers."""
from core import workflow_rules, workflow_navigation
from core.contracts import month_admission
from core.workflow_navigation import STEP_LABELS


def project(state, directory, *, facts):
    ctx = workflow_rules.analyse(state, directory, facts)
    state, directory, facts = ctx.state, ctx.directory, ctx.facts
    rows, by_id, pending, failed = ctx.rows, ctx.by_id, ctx.pending, ctx.failed
    counts, flags, stale, period = ctx.counts, ctx.flags, ctx.stale, ctx.period
    issued, posted, posting_current, available = ctx.issued, ctx.posted, ctx.posting_current, ctx.available
    month = state["month"]
    route = workflow_navigation.routes(month)
    hrefs = route.steps
    review, balances, journal, reports = route.review, route.balances, route.journal, route.reports
    actions = {}
    blockers = {}

    def action(identity, label, href, *, stage=None, enabled=True):
        actions[identity] = dict(id=identity, label=label, stage=stage, href=href,
                                 enabled=bool(enabled), blocker_ids=[])
        return identity

    pricing = workflow_rules.valuation_at_close(ctx)
    action("extract", "选择来源并识别", hrefs[1], stage="extract", enabled=available)
    action("apply", "重新入账" if posted or stale["apply"].get("basis") == "incomplete" else "确认并入账", hrefs[2], stage="apply",
           enabled=period["can_apply"] and not pricing)
    action("close", "结账并生成报表", hrefs[3], stage="close", enabled=period["can_close"])
    action("upload", "上传或补充账单", hrefs[1])
    action("review", "核对识别记录", review)
    action("balances", "核对期末余额", balances)
    action("view_entries", "查看已入账记录", journal)
    action("reports", "查看本月报表", reports)

    def block(identity, code, detail, blocks, target, source_id=None, source_detail=None):
        if identity not in blockers:
            blockers[identity] = dict(id=identity, code=code, detail=detail,
                                      source_ids=[], blocks=list(blocks),
                                      href=actions[target]["href"], action=target, targets=[])
        item = blockers[identity]
        if source_id and source_id not in item["source_ids"]:
            item["source_ids"].append(source_id)
            destination = dict(source_id=source_id, label=by_id[source_id]["label"],
                               action=target, href=actions[target]["href"])
            if source_detail:
                destination["detail"] = source_detail
            item["targets"].append(destination)
        for name in blocks:
            if name not in item["blocks"]:
                item["blocks"].append(name)
        return item

    def source_target(row, kind):
        identity, label, href = workflow_navigation.source_action(row, kind, route)
        return action(identity, label, href)

    # Close-only source issues remain close-only. Their displayed remedy is
    # resolved from the same catalogue, not from a misleading generic detail.
    manual_only = bool(directory["completeness"].get("manual_only"))
    for issue in directory["completeness"]["blockers"]:
        if issue["code"] == ((state.get("account_reconciliation") or {}).get("manual_csv_pending") or {}).get("code"):
            continue  # Account reconciliation supplies the recovery action below.
        if manual_only and issue["code"] == "manual_month":
            continue
        if issue["code"] in {"coverage_confirmation_required", "source_coverage_incomplete"}:
            continue
        row = by_id.get(issue.get("source_id"))
        if row is None:
            if issue["code"] == "period_not_ended":
                continue  # Calendar below supplies the exact earliest date.
            identity = ("extraction_outdated" if issue["code"] in ("source_dependencies_changed", "source_versions_outdated")
                        else "extraction_required" if issue["code"] == "source_extraction_required" else issue["code"])
            block(identity, issue["code"], issue["detail"], issue["stages"], "extract" if available else "upload")
            continue
        kind, detail = workflow_rules.classify_source_issue(row, issue)
        target = source_target(row, kind)
        block("sources_" + kind, "sources_" + kind, detail, issue["stages"], target, row["id"],
              issue["detail"] if issue["code"] == "source_attempt_failed" else None)

    if stale["extract"]["flag"]:
        block("extraction_outdated", "extraction_outdated", stale["extract"].get("why") or "识别依据已有变化，请更新来源。",
              ["apply", "close"], "extract" if available else "upload")
    if not facts["extracted"] and not manual_only:
        block("extraction_required", "extraction_required", "尚无可入账的识别结果，请先选择来源识别。",
              ["apply"], "extract" if available else "upload")
    for issue in month_admission.review_blockers(counts["unresolved"], facts.get("identity_rechecks", [])):
        item = block(issue["code"], issue["code"], issue["detail"], ["apply", "close"], "review")
        if "review_targets" in issue:
            item["review_targets"] = issue["review_targets"]
    if flags["blocked_manual"] and not manual_only:
        block("manual_month", "manual_month", "本月由手工维护，自动入账会造成重复入账，请核对现有账簿。",
              ["apply"], "view_entries")
    if state.get("correction_notices"):
        block("manual_source_links", "manual_source_links", "请先核对手工记录与账单是否为同一笔。",
              ["apply", "close"], "review")
    if pricing:
        action("prepare_close", "前往月末结账", hrefs[3])
    issue = month_admission.posting_blocker(facts.get("posting_issue"), pricing=pricing,
                                           extracted=facts["extracted"], posted=posted)
    if issue:
        if issue["code"] == "investment_funding_posting_required" and not issued:
            target = action("apply_investment_funding", "更新购股入账",
                            workflow_navigation.review_href(month, "apply_investment_funding"), stage="apply")
            block(issue["code"], issue["code"], issue["detail"], ["close"], target)
        else:
            block(issue["code"], issue["code"], issue["detail"], ["close"], "review")
    if facts.get("unconfirmed_balances"):
        block("balances_unconfirmed", "balances_unconfirmed", "已暂存的人工余额尚未确认为期末数，请核对后保存。",
              ["close"], "balances")
    if not issued:
        from core.application.month_qualification import account_blocker
        if account_issue := account_blocker(state.get("account_reconciliation") or {}):
            block("account_reconciliation", account_issue["code"], account_issue["detail"], ["close"], "balances")
    if close_review := facts.get("close_review_blocker"):
        target = close_review["target"]
        if target != "balances":
            label = "核对购股资金" if target == "investment_funding" else "补充月结依据"
            action(target, label, workflow_navigation.review_href(month, target))
        block(close_review["code"], close_review["code"], close_review["detail"], ["close"], target)
    if period["phase"] != "ended":
        block("period_not_ended", "period_not_ended",
              f"本期尚未结束，正式月结最早为 {period['earliest_close_on']}。",
              ["apply", "close"] if period["phase"] == "future" else ["close"],
              "view_entries" if posted else "upload")
    if issued:
        block("correction_required", "correction_required", "本期已出具报表。",
              ["apply", "close"], "reports")
    if not available and not manual_only:
        block("source_selection_required", "source_selection_required", "暂没有可识别的来源，请上传账单或配置连接。",
              ["extract"], "upload")

    active = facts.get("active_run")
    root_issue = facts.get("root_issue")
    if active:
        action("view_run", "查看正在执行的任务", workflow_navigation.run_href(route, active["run_id"]))
        block("run_active", "run_active", "已有任务正在执行，请等待完成后再操作。",
              ["extract", "apply", "close"], "view_run")
    elif workflow_rules.can_retry_apply(ctx):
        # Recovery itself is admissible before reading draft confirmations or
        # source versions. The worker checks them freshly before a new write.
        actions["apply"]["enabled"] = True
        for item in blockers.values():
            if "apply" in item["blocks"]:
                item["blocks"].remove("apply")
        block("root_write", root_issue["code"], root_issue["detail"], ["extract", "close"], "apply")
    elif root_issue and root_issue["code"] == "apply_recovery_required":
        pending_months = root_issue["pending_months"]
        target, detail = "review", root_issue["detail"]
        if len(pending_months) == 1:
            if pending_months[0] != month:
                target = action("apply_recovery_month", "前往待恢复月份",
                                workflow_navigation.routes(pending_months[0]).steps[2])
            else:
                detail = "上次入账未能恢复，请保留文件和任务日志并核对。"
        block("root_write", root_issue["code"], detail, ["extract", "apply", "close"], target)
    elif root_issue:
        recovering_source = root_issue["code"] == "source_recovery_required"
        target = "extract" if recovering_source and available else action("recover", "查看并恢复任务", route.recovery)
        block("root_write", root_issue["code"], root_issue["detail"],
              ["apply", "close"] if recovering_source else ["extract", "apply", "close"], target)

    actions = workflow_rules.finalise_actions(actions, blockers)
    if funding := actions.get("apply_investment_funding"):
        funding.update(enabled=actions["apply"]["enabled"], blocker_ids=actions["apply"]["blocker_ids"])
    plan = workflow_rules.choose(ctx, actions, blockers)
    advisory_sources = [
        {**notice, "label": by_id[notice["source_id"]]["label"]}
        for notice in directory["completeness"].get("advisories", ())
        if notice["source_id"] in by_id
    ]
    source_advisory = dict(
        detail="报表按本月已采用的资料生成。",
        sources=advisory_sources,
    ) if advisory_sources and not issued else None
    result = dict(version=1, recommended_step=plan.recommended, label=plan.label,
                financial=dict(has_posted=posted, has_issued=issued, posting_current=posting_current,
                               **({"issued_archive": facts["issued_archive"]} if facts.get("issued_archive") else {})),
                inputs=dict(source_revision=directory["revision"], pending_source_ids=pending,
                            failed_source_ids=failed, default_source_ids=list(directory["default_source_ids"])),
                steps=workflow_navigation.render_steps(plan, route), actions=list(actions.values()), blockers=plan.blockers)
    if source_advisory:
        result["source_advisory"] = source_advisory
    return result


def next_action(workflow):
    """Legacy shape adapted from the exact action used by the new three screens."""
    step = workflow["steps"][workflow["recommended_step"]-1]
    actions = {action["id"]: action for action in workflow["actions"]}
    action = actions[step["primary_action"]]
    href = action["href"]
    goto = workflow_navigation.legacy_goto(action)
    reason = next((block["detail"] for block in workflow["blockers"] if block["id"] in action["blocker_ids"]), None)
    return dict(stage=action["stage"], goto=goto, href=href, label=action["label"], enabled=action["enabled"], reason=reason)
