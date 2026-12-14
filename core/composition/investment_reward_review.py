"""User confirmation of an exact, reusable investment statement activity scope."""
from urllib.parse import urlencode

from core.adapters import investment_evidence
from core import notes, source_status
from core.account_declarations import list_accounts
from core.composition.publication import guard
from core.contracts.errors import CorrectionError
from core.contracts.period import correction_month
from core.domain.investment_activities import event_evidence
from core.domain.investment_facts import REWARD, digest, InvestmentSourceError
from core.investment_sources import confirmed_reward_records, funding_review, prior_reward_accounts, program_review
from core.matching_rules import queue_decisions


def review(root, month, *, queries, hinted=()):
    month = correction_month(month)
    read_only = bool(queries.month_reads.has_issued(root, month))
    try:
        pairs, revisions = investment_evidence.candidate_inputs(root, month, source_reads=queries.source_reads)
        accounts = prior_reward_accounts(root, month, source_reads=queries.source_reads)
        gaps, proofs = {}, {}
        if accounts and pairs:
            entries = queries.load(root).entries
            cash = notes.cash_events(month, entries, ccys=queries.report_files.policy_files.currencies(root))
            gaps, proofs = funding_review(month, entries, accounts, cash)
        _, view = program_review(root, month, pairs, source_reads=queries.source_reads,
                                 source_fingerprints=revisions, decisions=queue_decisions(root, month),
                                 hinted=hinted, funding_gaps=gaps, funding_proofs=proofs)
        view["posting_required"] = (not read_only
                                    and queries.month_reads.funding_pending(root, month))
    except InvestmentSourceError as exc:
        raise CorrectionError(str(exc), code="investment_evidence_changed", status=409) from exc
    view["read_only"] = read_only
    def income_accounts(row):
        return [{"account": account["account"], "name": account["cn_l2"] or account["cn_l1"]}
                for account in income if account["root"] == "Income" and not account["closed"]
                and account["date"] <= row["date"] and not account["account"].endswith(":Uncategorized")
                and (not account["currencies"] or row["currency"] in account["currencies"])]

    eligible = {identifier for issue in view["issues"] if issue["code"] == "investment_reward_funding"
                for identifier in issue["candidate_ids"]}
    income = list_accounts(root) if eligible or any(event["kind"] == REWARD for event in view["events"]) else []
    sources = (source_status.read_snapshot(root, month, queries=queries).rows
               if eligible and not read_only else ())
    for candidate in view["candidates"]:
        if candidate["id"] in eligible and not read_only:
            proof = candidate.get("funding_basis") or {}
            detail = ("已入账现金流水覆盖本笔交收。" if proof.get("eligible")
                      else "现有记录未能证明交收时的同币种资金足额。请核对投资账户期初余额、入金或交收流水。")
            matching = [row for row in sources
                        if row["channel_id"] == "za_invest" and candidate["source_file"] in row["files"]]
            if len(matching) == 1:
                source = matching[0]
                href = f"/app/month/{month}?" + urlencode({"step": 1, "source_id": source["id"]})
                label = f"核对{source['label']}结单"
            else:
                href = f"/app/month/{month}?step=2#rv-balances"
                label = "核对投资账户期末余额"
            candidate["funding_options"] = dict(
                income_accounts=income_accounts(candidate),
                self_funded={"eligible": bool(proof.get("eligible")), "detail": detail, "href": href, "label": label})
    for event in view["events"]:
        if event["kind"] == REWARD:
            event["income_accounts"] = income_accounts(event)
            choices = {row["account"] for row in event["income_accounts"]}
            if event.get("income_account") not in choices:
                event["income_account"] = None
            if not choices:
                event["can_confirm"] = False
        if read_only:
            event["can_confirm"] = False
    return view


def pending_funding(root, month, *, queries):
    if not prior_reward_accounts(root, month, source_reads=queries.source_reads):
        return []
    return [issue for issue in review(root, month, queries=queries)["issues"]
            if issue["code"] == "investment_reward_funding"]


def confirm_funding(root, month, payload, *, queries):
    month = correction_month(month)
    if not isinstance(payload, dict) or set(payload) - {"candidate_id", "kind", "source", "income_account"}:
        raise CorrectionError("请选择购股资金来源并填写确认依据。", "candidate_id")
    identifier, kind, evidence = (payload.get(key) for key in ("candidate_id", "kind", "source"))
    if (not isinstance(identifier, str) or kind not in ("self_funded", REWARD)
            or kind == REWARD and (not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 500)):
        raise CorrectionError("请选择购股资金来源并填写确认依据。", "candidate_id")
    with guard.write_scope(root):
        if queries.month_reads.has_issued(root, month):
            raise CorrectionError("本月已正式发行。", "month", "investment_evidence_issued", 409)
        current = review(root, month, queries=queries)
        expected = next((row for row in current["candidates"] if row["id"] == identifier), {})
        next_href = f"/app/month/{month}?step=3#month-review-issues"
        if expected.get("funding_kind") == kind:
            return {**current, "next_href": next_href}
        if kind == "self_funded" and expected and expected.get("funding_kind") != REWARD:
            if (expected.get("funding_basis") or {}).get("eligible"):
                return {**current, "next_href": next_href}
            raise CorrectionError("现有记录未能证明交收时的同币种资金足额。请核对投资账户期初余额、入金或交收流水。",
                                  "kind", "investment_funding_unverified", 409)
        options = expected.get("funding_options")
        if options is None or kind != REWARD:
            raise CorrectionError("该笔购股的记录或确认已变化，请刷新后核对。", "candidate_id",
                                  "investment_evidence_changed", 409)
        income = payload.get("income_account")
        if not isinstance(income, str) or income not in {account["account"] for account in options["income_accounts"]}:
            raise CorrectionError("请选择接受原币的奖励收入科目。", "income_account")
        try:
            pairs, revisions = investment_evidence.candidate_inputs(root, month, source_reads=queries.source_reads)
            records = confirmed_reward_records(root, month, pairs, [identifier], income, evidence,
                source_reads=queries.source_reads, source_fingerprints=revisions)
            investment_evidence.save_funding_confirmation(root, records)
        except InvestmentSourceError as exc:
            raise CorrectionError(str(exc), "candidate_id", "investment_evidence_changed", 409) from exc
        queries.invalidate(root)
        return {**review(root, month, queries=queries), "next_href": next_href}


def confirm_program(root, month, payload, *, queries):
    month = correction_month(month)
    if (not isinstance(payload, dict) or set(payload) - {"event_id", "kind", "confirmed", "end_month", "income_account"}
            or payload.get("confirmed") is not True or not isinstance(payload.get("event_id"), str)):
        raise CorrectionError("请确认已核实的活动记录及适用期间。", "event_id")
    end = payload.get("end_month")
    if end is not None and (not isinstance(end, str) or correction_month(end) < month):
        raise CorrectionError("活动结束月份不得早于起始月份。", "end_month")
    with guard.write_scope(root):
        current = review(root, month, queries=queries)
        if current["read_only"]:
            raise CorrectionError("本月已正式发行，请保留原报表并通过更正流程核对。", "month",
                                  "investment_evidence_issued", 409)
        options = [event for event in current["events"]
                   if event["id"] == payload["event_id"] and event["kind"] == payload.get("kind")]
        if len(options) != 1:
            raise CorrectionError("活动依据已变化或无法唯一确认，请重新查看来源。", "event_id",
                                  "investment_evidence_changed", 409)
        event = options[0]
        program = {"kind": event["kind"], "label": event["label"], "cash_account": event["cash_account"],
                   "source_event_id": event["id"], "source_event": event_evidence(event),
                   "start_month": month, "end_month": end, "confirmed": True}
        if event["kind"] == REWARD:
            income = payload.get("income_account") or event.get("income_account")
            if not isinstance(income, str) or income not in {row["account"] for row in event["income_accounts"]}:
                raise CorrectionError("请先登记接受原币的奖励收入科目。", "income_account")
            program["income_account"] = income
        program["id"] = digest(program)
        if any(active["id"] == program["id"] for active in current["programs"]):
            return current
        if not event["can_confirm"]:
            raise CorrectionError("该活动已有适用识别范围，或原件有重复记录。", "event_id",
                                  "investment_evidence_ambiguous", 409)
        investment_evidence.add_reward_program(root, program)
        return review(root, month, queries=queries)
