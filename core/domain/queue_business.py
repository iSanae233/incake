"""Build review items and resolve their business status from provided facts."""
from core.domain import decision_rules as decision_model
from core.contracts import queue_identity
from core.domain.review_decisions import _DURABLE_COST, blank_decision, has_decision


def decision_kind(item, rows=None, txn=None, override=None):
    """队列完成判据与 apply 的执行优先级共用；划转覆盖耐用品判断。"""
    purpose=decision_model.approved_purpose(item,rows,txn)
    if purpose is not None:return 'approved_financial_fact' if purpose['source_valid'] else None
    d = item.get("decision") or {}
    if item.get("covered_by") and not has_decision(d) and not has_decision(override):
        return "covered"
    if decision_model.issue(item, rows, txn, override):
        return None
    if (item.get("_reciprocal_transfer") or {}).get("statement_target"):
        return "transfer"
    if d.get("repayment"):
        return "repayment"
    if d.get("external_purpose"):
        return "external_purpose"
    if d.get("refund"):
        return "refund"
    if d.get("borrowing"):
        return "borrowing"
    if d.get("prepaid"):
        return "prepaid"
    # 划转决定对三种 reason 一律算已决：用户已经说了「这是我自己账户之间的
    # 移动」，那就是一个完整的判断，没有第二个问题要问他
    if str(d.get("transfer_account") or "").strip():
        return "transfer"
    if str(d.get("account") or "").strip():
        return "account"
    if d.get("durable") is True:
        return "durable"
    if item.get("reason") == "durable-confirm":
        if d.get("durable") is False:
            return "expense"
        return None
    # A current rule can suggest a category after an identity change, but
    # it cannot stand in for a lost decision on this individual record.
    if (item.get("rule_classification") and not item.get("identity_recheck")
            and not has_decision(d) and not has_decision(override)):
        return "rule"
    # confirm 类多为「确认无误、维持原分类」——不该逼用户把已在那儿的科目
    # 重打一遍才能解锁流程，故 confirmed=true 亦视为已决。
    if d.get("confirmed") is True:
        return "confirmed"
    return None


def is_resolved(item, rows=None, txn=None, override=None):
    """该条目是否已作出可执行的人工决定。"""
    return decision_kind(item, rows, txn, override) is not None


def durable_registration(item, basis=None):
    """该耐用品决定的登记身份；供 apply 与旧登记清理使用。"""
    from core.journal.core.amount import from_string

    d = item.get("decision") or {}
    cash = from_string(item["amount"])
    registered = {
        "name": d.get("durable_name") or item.get("payee")
        or item.get("narration", "")[:20],
        "date": str(item["date"]),
        "cost": float(abs(cash.number)),
        "currency": cash.currency,
    }
    if basis is None:
        return registered

    if item.get("reason") != "durable-confirm" or basis.get("fx_rate") is not None or basis.get("fx_components"):
        registered.update(cost=format(basis["cost"], "f"), currency=basis["currency"])
        if basis.get("fx_rate") is not None:
            registered.update(original_amount=format(basis["original_amount"], "f"),
                              original_ccy=basis["original_ccy"], fx_rate=format(basis["fx_rate"], "f"),
                              fx_date=basis["fx_date"], fx_basis=basis["fx_basis"])
    if basis.get("fx_components"):
        from core.domain.durable_fx import fx_components_wire

        registered.update(original_amount=format(basis["original_amount"], "f"),
                          original_ccy=basis["original_ccy"], fx_components=fx_components_wire(basis))
    for field, coerce in (("life_months", int), ("residual_rate", float), ("method", str)):
        value = d.get(f"durable_{field}")
        if value is not None:
            registered[field] = coerce(value)
    return registered


def is_classified_refund(txn):
    """A simple, already categorized expense refund still needs confirmation.

    Evidence comes from original narration/tags, never the merchant name.
    Direction and two-leg/cost safety use the shared decision model.
    """
    facts = decision_model.item_of(txn)
    context = decision_model.context(facts, txn)
    tags, meta = txn.tags or (), txn.meta or {}
    return bool(context["safe_counter"] and context["direction"] == "in"
                and context["source_role"] in ("asset", "liability")
                and facts["counter_account"].startswith("Expenses:")
                and facts["counter_account"] != "Expenses:Uncategorized"
                and not {"transfer", "reversal", "durable"}.intersection(tags)
                and meta.get("merged_round") in (None, "", "serial")
                and (not meta.get("merged_sources") or meta.get("merged_round") == "serial")
                and not meta.get("reversal_pair")
                and decision_model._has_refund_evidence(facts, txn))


def scan_items(txns):
    """扫描待人工定夺项：未分类 / 耐用品确认 / 其他 confirmation-needed

    id 由 `txn_ids(txns)` 统一发放（去塌陷 v2）——**必须对全部交易
    编号再挑出待决的那些**，不能只给待决项编号：`apply_decisions` 那边看到
    的是同一批全量交易，两边的「第几笔」必须是同一个数。
    """
    from core import matching_facts as matching
    from core.domain.wise_funding_facts import purchase_evidence
    items = []
    ids = queue_identity.txn_ids(txns)
    for tid, e in zip(ids, txns):
        tags = e.tags or frozenset()
        if matching.REVERSAL_TAG in tags:






            continue
        flagged = None
        for p in e.postings:
            if p.account in matching.UNCATEGORIZED:
                flagged, reason = p, "uncategorized"
                break
            if p.account == _DURABLE_COST and "confirmation-needed" in tags:
                flagged, reason = p, "durable-confirm"
                break
        if flagged is None and "confirmation-needed" in tags:
            if purchase_evidence(e):
                principal = e.meta["wise_funding_purchase_account"]
                flagged = next(p for p in e.postings if p.account == principal)
            else:
                fee_components = decision_model.bank_fee_components(e)
                flagged = fee_components[1] if fee_components else e.postings[-1]
            reason = "confirm"
        if flagged is None and is_classified_refund(e):
            cash = matching.cash_leg(e)
            flagged = next(p for p in e.postings if p is not cash)
            reason = "confirm"
        if flagged is None:
            continue
        cash = next((p for p in e.postings if p is not flagged and p.units), None)
        item = {
            "id": tid,
            "date": e.date.isoformat(),
            "payee": e.payee or "",
            "narration": e.narration or "",
            "amount": str(cash.units) if cash else "",
            "account": cash.account if cash else "",
            "counter_account": flagged.account,
            "reason": reason,
            # 空白决定的模板住 `core/queue.py`（撤销一笔决定时要摊开同一
            # 份，两处各写一遍字面量必然分叉）
            "decision": blank_decision(),
        }
        # 跨源同笔合并的标记随条目落进队列文件——「这是两边账单合并的一笔」
        # 必须在用户确认之前就看得见。标记的真相源是分录 metadata
        # （`core.matching` 写的 merged_sources/merged_round），这里只是转抄：
        # 队列文件与分录不会各说各话，重跑提取也不会漂移。
        srcs = str((e.meta or {}).get(matching.MERGE_SOURCES_KEY, "") or "")
        if srcs:
            item["merge"] = {
                "sources": [s.strip() for s in srcs.split("+") if s.strip()],
                "round": str((e.meta or {}).get(matching.MERGE_ROUND_KEY, "")
                             or ""),
            }
        # 辅助单据贴合标记（importers/enrich.py 写的 enriched_from/enrich_ref）
        # 同理转抄：「商户名是从截图贴来的」要在确认之前就看得见。没贴过的
        # 条目不写这个键，既有队列文件逐字节不变
        from core.matching_facts import ENRICH_REF_META, ENRICHED_FROM_META
        efrom = (e.meta or {}).get(ENRICHED_FROM_META)
        if efrom:
            item["enrich"] = {"from": str(efrom),
                              "ref": str((e.meta or {}).get(ENRICH_REF_META) or "")}
        items.append(item)
    return items



def refresh_item_facts(document, txns):
    """Keep independent human decisions while refreshing source facts."""
    mapping = dict(zip(queue_identity.txn_ids(txns), txns))
    for item in document.get('items', []):
        txn = mapping.get(item.get('id'))
        if txn is not None:
            item.update(decision_model.item_of(txn), date=str(txn.date),
                        payee=txn.payee or '', narration=txn.narration or '')
    return document
