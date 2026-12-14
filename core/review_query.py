"""Read account options, source transactions and a projected review queue."""
from decimal import Decimal, InvalidOperation
from pathlib import Path

from core.application import saved_review
from core.contracts import queue_identity
from core.contracts.month_admission import identity_recheck_message
from core.contracts.errors import CorrectionError, ViewError
from core.domain import accounting_policy, queue_business, review_decisions
from core.application.extracted_transactions import raw_transactions
from core.domain.review_decisions import merge_business_decision
from core.review_catalog import decision_catalog
from core.presentation_amounts import currency_amount


from core.review_inputs import (
    _accounts_cache, _extract_cache, _read_scoped, account_catalog, account_names, accounts,
    allowed_accounts, allowed_transfer_accounts, extracted_txns, read_overrides, transfer_accounts,
)








def _txn_index(root, month, *, mode_of, source_reads):
    """{条目 id: [Transaction,...]}。

    id 走 `queue_identity.txn_ids()`（去塌陷 v2）——同指纹的第 2 笔起带 `#2`/`#3`
    后缀，与 `close_month.scan_items`/`apply_decisions` 同一份编号，故本纪元
    生成的队列里**每个 id 恰好一笔**。值仍是列表：形状不变，且纪元前的
    存量队列（塌陷组共用裸指纹）读进来时那一格确实会有多笔。
    """
    idx = {}
    txns = extracted_txns(root,month,mode_of=mode_of, source_reads=source_reads)
    for tid, e in zip(queue_identity.txn_ids(txns), txns):
        idx.setdefault(tid, []).append(e)
    return idx


@_read_scoped
def read_queue(root, month, *, business_ids=(), include_classified=False, source_operations=(),
               decision_overrides=None, queries):
    """队列全量（已按 id 合并成 groups，前端不做合并逻辑）。"""
    try:
        return _read_queue(root, month, business_ids=business_ids, include_classified=include_classified,
                           source_operations=source_operations, decision_overrides=decision_overrides, queries=queries)
    except CorrectionError as exc:
        if exc.code != "n26_transfer_link_conflict" or source_operations or decision_overrides:
            raise
        root = Path(root)
        doc = saved_review.saved_queue(root, month)
        if not doc.get("n26_statement_present"):
            raise
        from core.n26_reconciliation import read_statement
        from core.n26_transfer_links import review_statement
        statement = read_statement(root / "ledger" / f"extracted-{month}.bean", month)
        n26 = review_statement(root, month, statement, queries.load(root).entries, queries=queries, projection=None)
        return dict(month=month, exists=True, rev=saved_review.revision_for(root, month), source=doc.get("source", ""),
                    balances={"n26_statement": n26}, groups=[], rule_effects=[], transfer_accounts=[],
                    manual_rows=[], auto_rows=[], overrides_pending={"count": 0, "latest_decided_on": None},
                    reconcile=None, alipayhk_reconcile=None, payment_reconciliation=None,
                    correction_notices=[dict(code=exc.code, detail=exc.detail, href=f"/app/month/{month}")],
                    counts=dict(items=0, groups=0, unresolved=0, pending_valuation=0, pending_balances=0, by_reason={}))


def _read_queue(root, month, *, business_ids, include_classified, source_operations, decision_overrides, queries):
    root = Path(root)
    saved_doc = saved_review.saved_queue(root, month)
    historical_decisions={it.get('id'):dict(it.get('decision') or {})
                          for it in saved_doc.get('items') or []}
    projection = project_review(root, month, saved_doc, business_ids=business_ids,
                                include_classified=include_classified and bool(saved_doc),
                                source_operations=source_operations, queries=queries)
    doc = projection["doc"]
    if decision_overrides:
        from copy import deepcopy
        doc=deepcopy(doc)
        for item in doc.get('items',[]):
            if item['id'] in decision_overrides:
                item['decision']=merge_business_decision(item['id'],item.get('decision'),decision_overrides[item['id']])
                item['business_edit']=True
    names = account_names(root)
    snap_accts = queries.report_files.policy_files.snapshot_accounts(root)
    items = doc.get("items") or []
    from core.domain import decision_rules as decision_model
    from core.transaction_view import descriptive_fields
    from core import matching_rules as matching
    # The optional classified rows carry display-only decisions. Recursing over
    # them would change the original-expense revision from the candidates route.
    refund_doc = doc if source_operations or decision_overrides else saved_doc
    model_rows = decision_catalog(root, month=month, doc=refund_doc, memoize_refunds=True, refund_files=queries.refund_files)
    cash_accts = matching.cash_of(root)
    txn_map = dict(zip(queue_identity.txn_ids(projection["txns"]), projection["txns"]))
    source_path = root / "ledger" / f"extracted-{month}.bean"
    source_map = {id(t):s for s,t in matching.with_sources(
        [t for t in txn_map.values() if t is not None],
        matching.extracted_sources(source_path) if source_path.is_file() else [])}
    decision_map = {id(txn_map[it["id"]]):it.get("decision") for it in items if txn_map.get(it.get("id")) is not None}

    # 同 id 合并。**语义已变**（去塌陷 v2）：`generate_queue` 现在按
    # `queue_identity.txn_ids()` 发号，同指纹的第 2 笔起带 `#2`/`#3` 后缀，所以新
    # 生成的队列里同 id 只可能有一条——两笔同指纹交易各成一组、各自决定
    # 各自生效，不再需要 UI 替引擎把话说圆。
    # 这段合并因此退化成**存量兼容路径**：纪元前生成的队列（以及归档在
    # reports/<月>/ 里、被重新打开查看的那些）塌陷组共用裸指纹，那时引擎
    # 确实只认一份决定，UI 不合并就会让用户以为分别处理了两笔。留着它是
    # 为了把旧文件如实呈现，不是新写入路径——别再往这条路上加功能。
    groups, originals, order = {}, {}, []
    for it in items:
        gid = it.get("id")
        if gid not in groups:
            originals[gid] = it
            groups[gid] = {
                "id": gid, "reason": it.get("reason"), "date": it.get("date"),
                "decision": dict(it.get("decision") or {}),
                "resolved": queue_business.is_resolved(it, model_rows, txn_map.get(gid),review_decisions.overrides(doc).get(gid)),
                # 跨源同笔合并标记（`close_month.scan_items` 从分录
                # metadata 转抄进队列文件）：`{sources: [...], round: ...}`
                # 或 None。界面据此说明「这是两边账单合并的一笔」——不带
                # 这个字段的话，用户看到的就只是一笔普通待确认，双来源这件
                # 事只活在 yaml 里，等于没告诉他。
                "merge": it.get("merge") or None,
                # 辅助单据贴合标记（同上转抄）：`{from: "wechathk_shot",
                # ref: <截图落盘名>}` 或 None——「商户名是从截图贴来的」
                "enrich": it.get("enrich") or None,



                "transfer_account_cn": names.get(
                    (it.get("decision") or {}).get("transfer_account") or "",
                    "") or None,
                "rows": [],
            }
            order.append(gid)
        g = groups[gid]
        row = {
            "row_key": f"{gid}#{len(g['rows'])}",
            "payee": it.get("payee", ""),
            "narration": it.get("narration", ""),
            "amount": it.get("amount", ""),
            "account": it.get("account", ""),
            "account_cn": names.get(it.get("account", ""), "—"),
            "counter_account": it.get("counter_account", ""),
            "counter_cn": names.get(it.get("counter_account", ""), "—"),
        }
        if txn_map.get(gid) is not None:
            row.update(descriptive_fields(txn_map[gid], source_map.get(id(txn_map[gid])), cash_accts))
        else:
            from types import SimpleNamespace
            row.update(descriptive_fields(SimpleNamespace(meta={},payee=it.get("payee"),
                                                           narration=it.get("narration", ""))))
        g["rows"].append(row)

    rec_view, reconfirm = _reconcile_view(doc, names)
    out_groups = []
    durable_defaults = None
    for gid in order:
        g = groups[gid]
        original = originals[gid]
        transaction = txn_map.get(gid)
        g["actions"] = decision_model.actions(original, model_rows, transaction, review_decisions.overrides(doc).get(gid))
        g["covered_by"] = original.get("covered_by") or None
        if intent := projection.get('active_bridges', {}).get(gid):
            g['transfer_bridge'] = dict(account_id=intent['bridge']['account_id'],
                                        other_entry_id=next(leg['locator'] for leg in intent['legs'] if leg['locator'] != gid))
        g["rule_classification"] = original.get("rule_classification") or None
        if original.get("source_classified") or g["rule_classification"]:
            g["source_classified"] = True
        if original.get("_projected_classification"):
            g["classified_projection"] = True
        g["decision_warnings"] = decision_model.warnings(original, transaction, review_decisions.overrides(doc).get(gid))
        g["saved_original"] = decision_model.saved_original(original, model_rows, transaction)
        if g["covered_by"]:
            g["actions"]["allowed"] = []
            g["actions"]["can_create_category"] = False
            g["actions"]["can_create_counter_account"] = False
            g["actions"]["counter_accounts"] = []
            g["actions"]["prepaid_accounts"] = []
        g["decision_issue"] = (None if g["covered_by"] else decision_model.issue(original, model_rows, transaction,review_decisions.overrides(doc).get(gid)))
        g["pending_valuation"] = _pending_valuation(original, g["decision_issue"])
        if g["pending_valuation"]:
            g["resolved"] = True
        if not g["resolved"] and original.get("identity_recheck"):
            recheck = _identity_recheck_target(month, original, g["decision_issue"])
            g["identity_recheck"] = recheck
            g["decision_warnings"].append({"code": recheck["code"], "detail": recheck["detail"]})
        model_kind, _ = (decision_model.validate(original, model_rows, txn=transaction)
                         if not g["decision_issue"] else (None, None))
        old_kind = queue_business.decision_kind(original, model_rows, transaction,review_decisions.overrides(doc).get(gid))
        g["decision_kind"] = (review_decisions.acquisition_intent(original.get("decision")) if g["pending_valuation"] else
                              model_kind or {"account":"category","expense":"category"}.get(old_kind, old_kind) or "unresolved")
        g["legacy_liability_transfer"] = model_kind == "legacy_liability_transfer"
        if g["legacy_liability_transfer"]:
            g["decision_label"] = ("偿还负债（旧版）" if g["actions"]["direction"] == "out"
                                   else "负债资金转入（旧版）")
        elif model_kind == "repayment":
            mode = (original.get("decision") or {})["repayment"]["mode"]
            g["decision_label"] = {"principal":"还本金","interest":"付利息","mixed":"本息合并还款"}[mode]
        else:
            g["decision_label"] = {"asset_transfer":"自己账户互转","external_purpose":"外部账户最终用途",
                                   "refund":"退回支出","borrowing":"借入／往来", "prepaid":"预付服务"}.get(g["decision_kind"])
        if old_kind == "covered":
            g["decision_label"] = "已与主笔关联"
        elif (original.get("_reciprocal_transfer") or {}).get("statement_target"):
            g["decision_kind"] = "asset_transfer"
            g["decision_label"] = "自己账户互转"
            g["transfer_account_cn"] = names.get(original["_reciprocal_transfer"]["statement_target"])
        elif old_kind == "rule":
            g["decision_label"] = "规则自动分类"
        elif original.get("_projected_classification"):
            g["decision_label"] = "已自动归类"
        target = (original.get("decision") or {}).get("account") or ""
        if target.startswith(("Assets:", "Liabilities:")):
            g["decision_account_kind"] = "counter"
            counter = model_rows.get(target) or {}
            g["decision_account_cn"] = counter.get("name") or names.get(target) or target
            if g["resolved"]:
                g["decision_label"] = counter.get("counter_label") or g["decision_account_cn"]
        g["transfer_evidence"] = decision_model.transfer_evidence(original, transaction, model_rows,
                         [t for t in txn_map.values() if t is not None],source_map,decision_map)
        # 「原来记为 X」（F-79 精修）：这张卡是上次某条作废决定的同日同额
        # 唯一后继时挂上提示——只显示，不搬决定。**只在该卡尚未决定时下发**
        # （F-84 ①）：用户重新确认后提示的使命已完成，再挂着只会让人以为
        # 还有事；撤销决定后卡回到待确认，提示随之重现。`reconcile` 顶层节
        # 不受影响——它是覆盖式报告，直到下次重提取才整体刷新。判据只此一处：
        # `queue_business.is_resolved`（g["resolved"] 即其结果）
        g["reconfirm"] = (None if g["resolved"]
                          else reconfirm.get(gid))
        g["duplicate_count"] = len(g["rows"])
        g["durable_defaults"] = None
        g["durable_preview"] = None
        if (original.get("decision") or {}).get("prepaid") and not g["covered_by"]:
            g["prepaid_preview"] = _prepaid_preview(original, model_rows, transaction)
        g["default_durable_name"] = None
        durable_issue = g["actions"].get("durable_issue") or {}
        if "durable" in g["actions"]["allowed"] or durable_issue.get("code") == "missing_rate":
            if durable_defaults is None:
                policy, changes = queries.report_files.policy_files.pair(root, missing_projection=True)
                effective = accounting_policy.effective(month, policy, changes)
                life, rate, method = accounting_policy.depreciation_terms(
                    effective.get("fixed_assets") or {}, fallback=policy.get("fixed_assets"))
                durable_defaults = {"life_months": life, "residual_rate": float(rate), "method": method}
            g["durable_defaults"] = durable_defaults
            g["default_durable_name"] = (g["rows"][0]["narration"] or "")[:20]
        if "durable" in g["actions"]["allowed"] and not durable_issue:
            purchase = decision_model.durable_purchase(original, model_rows, transaction)
            g["durable_preview"] = _durable_preview(root, original, purchase, files=queries.report_files)
        elif durable_issue.get("code") == "missing_rate" and not g["covered_by"]:
            estimate = _durable_estimate(original, model_rows, transaction)
            if estimate is not None:
                g["durable_preview"] = _durable_preview(root, original, estimate, files=queries.report_files)
        purpose=decision_model.approved_purpose(original,model_rows,transaction,names)
        if purpose is not None:
            g['approved_purpose']=purpose
            if gid in historical_decisions:
                g['historical_decision']=historical_decisions[gid]
            g['decision']=review_decisions.blank_decision()
            g['decision_kind']='approved_financial_fact';g['decision_label']=purpose['label']
            g['resolved']=purpose['source_valid'];g['legacy_liability_transfer']=False
            g['rule_classification']=None;g['covered_by']=None;g['transfer_account_cn']=None
            g['decision_warnings']=[]
            for row in g['rows']:
                row['counter_account']=purpose['account'];row['counter_cn']=purpose['account_cn']
        out_groups.append(g)

    from core.payment_reconciliation import read as read_payment_reconciliation
    from core.source_review import notices as correction_notices

    alipayhk = saved_review.saved_alipayhk_report(root, month)

    count_items = [item for item in items
                   if not (include_classified and item.get("_projected_classification"))]
    pending_valuation = []
    unresolved = unresolved_count({**doc, "items": count_items}, rows=model_rows, txns=txn_map,
                                  pending_valuation=pending_valuation)
    statement_section = {}
    if saved_doc.get("n26_statement_present"):
        from core.n26_reconciliation import read_statement
        from core.n26_transfer_links import review_statement
        statement = read_statement(source_path, month)
        statement_section["balances"] = {"n26_statement": review_statement(
            root, month, statement, queries.load(root).entries, queries=queries,
            projection=projection)}
    return {
        **statement_section,
        "month": month,
        "exists": bool(doc),
        "correction_notices":correction_notices(root,month, queries=queries),
        "rev": saved_review.revision_for(root, month),
        "source": doc.get("source", ""),
        "counts": {
            "items": len(count_items),
            "groups": len({item["id"] for item in count_items}),
            "unresolved": unresolved,
            "pending_valuation": len(pending_valuation),
            "pending_balances": len(review_decisions.pending_balances(doc)),
            "by_reason": _by_reason(count_items),
        },
        "groups": out_groups,
        "rule_effects": projection["rule_effects"],
        "manual_rows": _manual_rows(doc, names, snap_accts,root=root,month=month,find_archive=queries.month_reads.formal_archive, phase=queries.month_reads.calendar_period(month)),
        "auto_rows": _auto_rows(doc, names, snap_accts),
        "overrides_pending": overrides_pending(root, month, queries=queries),
        # 最近一次重提取的对账（F-78 ② / F-79）：覆盖式报告，只反映最近
        # 一次；没有（纪元前的队列）为 null
        "reconcile": rec_view,
        "alipayhk_reconcile": alipayhk,
        "payment_reconciliation": read_payment_reconciliation(root, month, alipayhk=alipayhk),



        "transfer_accounts": transfer_accounts(root,policy_files=queries.report_files.policy_files),
    }


def _prev_view(prev, names):
    ""
    if not isinstance(prev, dict):
        return None
    if prev.get("repayment"):
        d = prev["repayment"]
        return {"repayment": {"mode":d.get("mode"),
                "liability_cn":names.get(d.get("liability_account"), d.get("liability_account")),
                "interest_cn":names.get(d.get("interest_account"), d.get("interest_account"))}}
    if prev.get("external_purpose"):
        d = prev["external_purpose"]
        return {"external_purpose":{"category_cn":names.get(d.get("account"),d.get("account")),"note":d.get("note")}}
    if prev.get("prepaid"):
        value = prev["prepaid"]
        return {"prepaid": {"expense_cn": names.get(value.get("expense_account"), value.get("expense_account")),
                            "start_month": value.get("start_month"), "months": value.get("months")}}
    if prev.get("refund"):
        d=prev["refund"]
        return {"refund":{"category_cn":names.get(d.get("account"),d.get("account")),"note":d.get("note")}}
    if prev.get("borrowing"):
        d=prev["borrowing"]
        return {"borrowing":{"liability_cn":names.get(d.get("liability_account"),d.get("liability_account")),"note":d.get("note")}}
    if prev.get("transfer_account"):
        return {"transfer_account_cn": names.get(prev["transfer_account"],
                                                 prev["transfer_account"])}
    if prev.get("account"):
        return {"category_cn": names.get(prev["account"], prev["account"])}
    return None


def _reconcile_view(doc, names):
    """队列 `reconcile` 节 → `(顶层视图, {后继卡 id: reconfirm 提示})`。

    富化（展示名）旁路派生，不写回 YAML（本模块第①条纪律）。"""
    rec = review_decisions.reconcile_of(doc)
    if rec is None:
        return None, {}
    inv, hints = [], {}
    for r in rec.get("invalidated") or []:
        if not isinstance(r, dict):
            continue
        prev = _prev_view(r.get("prev"), names)
        row = {"id": r.get("id"), "kind": r.get("kind"),
               "reason": r.get("reason"), "source": r.get("source"),
               "prev": prev, "successor": r.get("successor")}
        inv.append(row)
        if row["successor"]:
            hints[row["successor"]] = {"from_id": row["id"],
                                       "reason": row["reason"], "prev": prev}
    view = {"prior_queue": bool(rec.get("prior_queue")),
            "summary": dict(rec.get("summary") or {}),
            "by_reason": dict(rec.get("by_reason") or {}),
            "invalidated": inv}
    return view, hints


def overrides_pending(root, month, *, queries):
    """改判决定里尚未随并账生效的摘要。

    单条 override 没有"已生效"标记（apply 读它写进月文件的 auto-import
    块，写完不会回写队列文件），只能整体判：借用 month_state 的
    stale.apply 口径——从未并过账，整节 overrides 都算待生效；并过账后
    改判节的内容摘要与并账戳不符（F-78 ③：内容判据；纪元前没有戳的块
    退回「队列比月文件新」），那之后的改判待生效；否则早生效了，摘要为空。
    """
    root = Path(root)
    doc = saved_review.saved_queue(root, month)
    ov = review_decisions.overrides(doc)
    if not ov:
        return {"count": 0, "latest_decided_on": None}

    pending = True
    if queries.month_reads.block_filled(root, month):
        ch = queries.month_reads.apply_changes(root, month, doc)
        pending = (ch["overrides_changed"] if ch["basis"] == "stamp"
                   else ch["decisions_changed"])
    if not pending:
        return {"count": 0, "latest_decided_on": None}
    latest = max((v.get("decided_on") for v in ov.values() if v.get("decided_on")),
                 default=None)
    return {"count": len(ov), "latest_decided_on": latest}


def _by_reason(items):
    out = {}
    for it in items:
        out[it.get("reason")] = out.get(it.get("reason"), 0) + 1
    return out


def _measurement_of(acct, snapshot_accounts):
    ""


    return "snapshot" if acct in snapshot_accounts else "plain"


def _manual_rows(doc, names, snapshot_accounts, *, root, month, find_archive, phase):
    from core.balance_verification import verification
    rows = []
    for acct, v in sorted((doc.get("balances") or {}).items()):
        rows.append({
            "account": acct, "cn": names.get(acct, acct),
            "multi": isinstance(v, list),
            "value": v if v not in (None,) else "",
            "measurement": _measurement_of(acct, snapshot_accounts),
            "verification": verification(root,month or doc.get('month'),doc,acct,find_archive=find_archive,phase=phase),
        })
    return rows


def _auto_rows(doc, names, snapshot_accounts):
    return [{"account": a, "cn": names.get(a, a), "values": list(v),
             "measurement": _measurement_of(a, snapshot_accounts)}
            for a, v in sorted((doc.get("auto_balances") or {}).items())]


@_read_scoped
def preview_purchase(root, month, entry_id, decision, *, queries, source_operations=(),
                     decision_overrides=None, prepaid=False):
    """Resolve the same current source and correction as the voucher editor."""
    from core.domain import decision_rules as decision_model, prepayments

    try:
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise review_decisions.Invalid("请选择本月的原始付款记录", field="entry_id")
        if not isinstance(decision, dict):
            raise review_decisions.Invalid("请提供有效的试算参数", field="decision")
        if not prepaid and decision.keys() - set(review_decisions.DURABLE_TERMS_FIELDS):
            raise review_decisions.Invalid("请提供有效的折旧试算参数", field="decision")
        edit = ({"prepaid": decision} if prepaid else
                {"durable": True, **review_decisions.clean_durable_terms(decision)})
        proposed, rows, txn = _purchase_draft(root, month, entry_id, edit, queries,
                                               source_operations, decision_overrides)
        if not prepaid:
            return _preview_durable(root, proposed, rows, txn, queries)
        kind, _ = decision_model.validate(proposed, rows, allow_legacy=False,
                                          allow_unpriced_durable=True, txn=txn)
        if kind != "prepaid":
            raise decision_model.DecisionError("这笔付款不能按月分摊。", "prepaid", "unsupported_action")
        summary = _prepaid_preview(proposed, rows, txn)
        if summary is None:
            raise decision_model.DecisionError("缺少可靠汇率，暂时无法试算。", "prepaid", "missing_rate")
        return prepayments.plan(summary, str(txn.date)[:7])
    except review_decisions.Invalid as exc:
        raise ViewError(str(exc), field=exc.field, code="invalid_decision") from exc
    except decision_model.DecisionError as exc:
        status = 404 if exc.code == "not_found" else 400
        raise ViewError(str(exc), field=exc.field, status=status, code=exc.code) from exc


def preview_durable(root, month, entry_id, decision, **kwargs):
    return preview_purchase(root, month, entry_id, decision, **kwargs)


def _purchase_draft(root, month, entry_id, edit, queries, source_operations, decision_overrides):
    from core.domain import decision_rules as decision_model

    doc = saved_review.saved_queue(root, month)
    if not doc:
        raise decision_model.DecisionError("本月没有可试算的审核队列", "entry_id", "not_found")
    projection = project_review(root, month, doc, business_ids=(entry_id,), queries=queries,
                                source_operations=source_operations)
    doc = projection["doc"]
    if source_operations and doc.get("_source_issues"):
        raise ViewError(doc["_source_issues"][0]["detail"], field="locator", status=409, code="source_correction_stale")
    item = next((row for row in doc.get("items", []) if row.get("id") == entry_id), None)
    if item is None:
        raise decision_model.DecisionError("本月审核队列找不到这笔购置", "entry_id", "not_found")
    if item.get("covered_by"):
        raise decision_model.DecisionError("这笔已与主笔关联，请在主笔试算", "entry_id", "covered")

    txns = projection["txns"]
    txn = dict(zip(queue_identity.txn_ids(txns), txns)).get(entry_id)
    model_rows = decision_catalog(root, month=month, doc=doc, refund_files=queries.refund_files)
    saved = item.get("decision")
    if decision_overrides and entry_id in decision_overrides:
        saved = merge_business_decision(entry_id, saved, decision_overrides[entry_id])
    draft = merge_business_decision(entry_id, saved, edit)
    return {**item, "decision": draft}, model_rows, txn


def _preview_durable(root, proposed, model_rows, txn, queries):
    from core.domain import decision_rules as decision_model

    try:
        kind, purchase = decision_model.validate(proposed, model_rows, allow_legacy=False, txn=txn)
    except decision_model.DecisionError as exc:
        if exc.code != "missing_rate":
            raise
        purchase = _durable_estimate(proposed, model_rows, txn)
        if purchase is None:
            raise
        kind = "durable"
    if kind != "durable":
        raise decision_model.DecisionError("本笔无法作为固定资产试算", "durable", "unsupported_action")
    result = _durable_preview(root, proposed, purchase, files=queries.report_files, include_periods=True)
    if result is None:
        raise decision_model.DecisionError("当前购置和折旧参数无法生成计提计划", "durable", "schedule_unavailable")
    return result


def _durable_estimate(item, rows, txn):
    from core.domain import decision_rules, durable_fx

    facts = decision_rules.durable_eligibility(item, rows, txn)
    return durable_fx.acquisition_estimate(facts, rows.durable_estimate, txn.date)


def _durable_preview(root, item, purchase, *, files, include_periods=False):
    """Use the same registered facts and schedule engine as formal depreciation."""
    from core.domain.durable_fx import fx_components_wire

    try:
        sched = files.asset_schedule(root, queue_business.durable_registration(item, purchase))
    except (ArithmeticError, FileNotFoundError, KeyError, TypeError, ValueError):
        return None
    periods = sched["periods"]
    if not periods:
        return None
    _, first_d, first_a = periods[0]
    _, last_d, last_a = periods[-1]
    return {
        "cost": float(sched["cost"]), "ccy": sched["ccy"],
        "monthly": float(first_a), "first_amount": float(first_a),
        "life_months": sched["life_months"],
        "residual_rate": float(sched["residual_rate"]),
        "residual": float(sched["cost"] - sched["dep_total"]),
        "dep_total": float(sched["dep_total"]),
        "method": sched["method"],
        "first_period": first_d.isoformat(),
        "last_period": last_d.isoformat(),
        "last_amount": float(last_a),
        "period_count": len(periods),
        "period_amounts_vary": any(amount != first_a for _, _, amount in periods[1:]),
        **({"estimated": True} if (purchase.get("fx_basis") == "estimate" or any(
            part["fx_basis"] == "estimate" for part in purchase.get("fx_components", ()))) else {}),
        **({"periods": [{"period": period, "date": day.isoformat(), "amount": float(amount)}
                        for period, day, amount in periods]} if include_periods else {}),
        **({"original_amount": format(purchase["original_amount"], "f"),
            "original_ccy": purchase["original_ccy"], "fx_rate": format(purchase["fx_rate"], "f"),
            "fx_date": purchase["fx_date"], "fx_basis": purchase["fx_basis"]}
           if purchase.get("fx_rate") is not None else {}),
        **({"original_amount": format(purchase["original_amount"], "f"),
            "original_ccy": purchase["original_ccy"], "fx_components": fx_components_wire(purchase)}
           if purchase.get("fx_components") else {}),
    }



def _prepaid_preview(item, rows, txn):
    from core.domain import decision_rules, durable_fx, prepayments

    try:
        basis, terms = decision_rules.prepaid_purchase(item, rows, txn)
    except decision_rules.DecisionError as exc:
        if exc.code != "missing_rate":
            return None
        facts = decision_rules.prepaid_eligibility(item, rows, txn)
        terms = decision_rules.prepaid_terms(item, rows, txn, facts)
        estimate = durable_fx.acquisition_estimate(facts, rows.durable_estimate, txn.date)
        return prepayments.preview(estimate, terms, estimated=True) if estimate else None
    return prepayments.preview(basis, terms)


def _pending_valuation(item, issue):
    return (bool(review_decisions.acquisition_intent(item.get("decision")))
            and (issue or {}).get("code") == "missing_rate")


def _identity_recheck_target(month, item, issue):
    from urllib.parse import urlencode

    group_id = item["id"]
    params = urlencode({"step": 2, "group": group_id})
    description = item.get("payee") or item.get("narration") or "账单记录"
    amount = item.get("amount")
    if isinstance(amount, str):
        parts = amount.split()
        if len(parts) == 2 and parts[1].isupper():
            try:
                value = Decimal(parts[0])
            except InvalidOperation:
                value = None
            if value is not None and value.is_finite():
                amount = f"{currency_amount(value, parts[1])} {parts[1]}"
    facts = []
    if item.get("date"):
        facts.append(f"交易日期 {item['date']}")
    if amount:
        facts.append(f"金额 {amount}")
    label = f"{description}（{'，'.join(facts)}）" if facts else description
    detail = "来源变化后无法核实旧用途是否适用于这笔记录，请重新确认。"
    if issue:
        detail += issue["detail"]
    elif item.get("rule_classification"):
        detail += "可确认当前建议科目，也可另选科目。"
    return dict(code="source_identity_recheck", group_id=group_id, label=label,
                detail=detail, href=f"/app/month/{month}?{params}#rv-head")


def unresolved_items(data, root=None, rows=None, txns=None, *, refund_files=None,
                     pending_valuation=None, identity_rechecks=None, decision_kinds=None):
    from core.refund_scope import read_scope
    from core.domain import decision_rules

    # Share source reads across all refunds in this validation phase. The
    # existing scope stays fresh on every call, including after any write.
    with read_scope():
        if root is not None:
            from core.queue_projection import project
            month = data.get("month") or ""
            source_doc = data
            projected = project(root, month, doc=data,policy_files=refund_files.policy_files, source_files=refund_files)
            data = projected["doc"]
            txns = dict(zip(queue_identity.txn_ids(projected["txns"]), projected["txns"]))
            if rows is None:
                rows = decision_catalog(
                    root, month=month, doc=source_doc, memoize_refunds=True, refund_files=refund_files)
        txns = txns or {}
        changes = review_decisions.overrides(data)
        unresolved = []
        for item in data.get("items") or []:
            identity = item.get("id")
            txn, override = txns.get(identity), changes.get(identity)
            kind = queue_business.decision_kind(item, rows, txn, override)
            if decision_kinds is not None:
                decision_kinds[identity] = kind
            if kind is not None:
                continue
            recheck = identity_rechecks is not None and item.get("identity_recheck")
            valuation = pending_valuation is not None and review_decisions.acquisition_intent(item.get("decision"))
            issue = decision_rules.issue(item, rows, txn, override) if recheck or valuation else None
            if valuation and _pending_valuation(item, issue):
                pending_valuation.append(item)
            else:
                unresolved.append(item)
                if recheck:
                    identity_rechecks.append(_identity_recheck_target(data.get("month") or "", item, issue))
        return unresolved


def unresolved_count(data, root=None, rows=None, txns=None, *, refund_files=None,
                     pending_valuation=None, identity_rechecks=None):
    return len(unresolved_items(data, root, rows, txns, refund_files=refund_files,
                                pending_valuation=pending_valuation, identity_rechecks=identity_rechecks))


def identity_recheck_targets(root, data, *, refund_files):
    """Blocking identity reviews, evaluated against the same facts as the queue."""
    targets = []
    if any(item.get("identity_recheck") for item in data.get("items") or ()):
        unresolved_items(data, root=root, refund_files=refund_files,
                         pending_valuation=[], identity_rechecks=targets)
    return targets


def require_identity_rechecks(root, data, *, refund_files):
    require_review_targets(identity_recheck_targets(root, data, refund_files=refund_files))


def require_review_targets(targets):
    from core.contracts.errors import CloseError

    if targets:
        examples = "；".join(f"{target['label']}（{target['group_id']}）：{target['detail']}"
                            for target in targets[:3])
        raise CloseError(f"{identity_recheck_message(targets)} {examples}")



def project_review(root, month, doc=None, *, business_ids=(), include_classified=False,
                   source_operations=(), queries):
    """Prepare validated draft-source records outside the ordinary queue projection."""
    from core.contracts.errors import CorrectionError
    from core.queue_projection import project, read_inputs

    if not source_operations:
        return project(root, month, doc, business_ids=business_ids, include_classified=include_classified,
                       policy_files=queries.report_files.policy_files, source_files=queries.correction_facts)
    inputs = read_inputs(root,month,doc,policy_files=queries.report_files.policy_files, source_reads=queries.source_reads)
    if inputs.parse_error:
        return project(root, month, business_ids=business_ids, policy_files=queries.report_files.policy_files, inputs=inputs, source_files=queries.correction_facts)
    from core.source_proposals import projection_records
    try:
        records = projection_records(root, month, source_operations, queries=queries)
    except CorrectionError as error:
        return project(root, month, business_ids=business_ids, policy_files=queries.report_files.policy_files, inputs=inputs, source_error=error, source_files=queries.correction_facts)
    return project(root, month, business_ids=business_ids, policy_files=queries.report_files.policy_files, inputs=inputs, source_records=records, source_files=queries.correction_facts)
