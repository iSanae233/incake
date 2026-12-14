""
from core.application import durable_pricing, month_inputs, month_qualification, month_review, saved_review
from core.contracts import request_memo
from core.domain.review_decisions import acquisition_intent
from core.command_checks import require_stage_period
from core.contracts.errors import CloseError


@request_memo.fresh()
def execute(context, scope=None, *, extract, post, issue, queries, price_assets=None, post_valuation=None):
    month, stage, root = context.month, context.stage, context.root
    require_stage_period(context, queries=queries)
    count = 0
    if stage in ("extract", "all"):
        count = extract(context, scope)
        if stage == "extract":
            return None
        month_inputs.require_source_stage(root, month, "close", queries=queries)
    elif stage == "book":
        if not durable_pricing.permits_apply_retry(root, month, stage, queries=queries):
            month_inputs.require_current_extraction(root, month)
        month_inputs.require_source_stage(root, month, "close", queries=queries)
        count = month_review.unresolved_count(root, month, refund_files=queries.refund_files)
    elif stage not in ("apply", "close"):
        raise CloseError(f"未知阶段 {stage}（extract/apply/close/book/all）")

    funding_posting = (stage in ("apply", "close") and not queries.month_reads.has_issued(root, month)
                       and queries.month_reads.funding_pending(root, month))
    if stage == "close" and funding_posting:
        raise CloseError("购股资金确认已保存，请更新购股入账。")
    recovering_funding = funding_posting and month in queries.pending_apply_months(root)
    if stage == "apply" and price_assets is not None and not recovering_funding:
        if any(acquisition_intent(item.get("decision")) if funding_posting else (item.get("decision") or {}).get("prepaid")
               for item in saved_review.saved_queue(root, month).get("items", ())):
            # Refreshing an explicitly confirmed purchase still re-applies
            # the whole adopted month, including any asset already confirmed.
            month_inputs.require_current_extraction(root, month)
            month_inputs.require_source_stage(root, month, "apply", queries=queries)
            price_assets(root, month, only_prepaid=not funding_posting)

    pending = []
    valuation_posting = False
    if stage == "close" or count:
        document = saved_review.saved_queue(root, month)
        if any(acquisition_intent(item.get("decision")) for item in document.get("items", ())):
            retry = stage == "close" and durable_pricing.permits_apply_retry(root, month, stage, queries=queries)
            if retry:
                # The locked apply worker must recover before reading ledger-dependent inputs.
                valuation_posting = True
            else:
                review = month_qualification.check_review(document, root=root, refund_files=queries.refund_files)
                review.require_confirmed()
                count, pending = review.unresolved, review.pending
                if stage == "close":
                    evidence = queries.month_reads.posting_issue(root, month)
                    valuation_posting = month_qualification.pricing_due(
                        root, month, document, review, evidence, queries=queries)
                    if not valuation_posting:
                        pending = []
    if count:
        from core.review_query import require_identity_rechecks
        require_identity_rechecks(root, document, refund_files=queries.refund_files)
        if stage == "all":
            raise CloseError(f"确认清单还有 {count} 笔待确认——确认完再入账并出报表",
                             debug=(f"队列有 {count} 项待人工定夺：编辑 "
                                    f"{month_review.queue_path(root, month)} 后跑 close_month.py "
                                    f"{month} apply / close"))
        raise CloseError(f"队列还有 {count} 项没确认，先回「确认」一步定夺完再结账")
    if pending:
        if stage == "close":
            month_inputs.require_current_extraction(root, month)
            month_inputs.require_source_stage(root, month, "close", queries=queries)
        if price_assets is not None:
            price_assets(root, month)
        review = month_qualification.check_review(saved_review.saved_queue(root, month), root=root,
                                                  refund_files=queries.refund_files)
        count, pending = review.unresolved, review.pending
        if count or pending:
            subject = "预付服务" if pending and any((row.get("decision") or {}).get("prepaid") for row in pending) else "固定资产"
            raise CloseError(f"{subject}仍缺正式计价，已保存的确认保留，可稍后重新结账。" if pending
                             else "确认清单已有变动，请核对后重新结账。")
    if stage == "close" and valuation_posting:
        (post_valuation or post)(context.for_operation(month, "apply"))
    elif stage != "close":
        post(context.for_operation(month, "apply"))
    if stage != "apply":
        issue(context.for_operation(month, "close"))
