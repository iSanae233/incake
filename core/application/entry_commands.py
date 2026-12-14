""














































from core.application.saved_review import recorded_items
from core.domain import review_decisions
from core.contracts import queue_identity
from core.application.voucher_locator import voucher_ref

import hashlib
import json
import re
import secrets
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from core import review_inputs
from core.application import review_commands
from core.application import month_status as month_state
from core.application.account_availability import live_accounts
from core.contracts import request_memo
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import correction_digest
from core.entry_records import (
    AMOUNT_RE, BILL_FIELDS, BILL_ID_RE, CCY_RE, Conflict, DATE_RE, EntryError, ID_PREFIX, KINDS,
    MANUAL_FIELDS, MANUAL_ID_RE, MANUAL_MARK_IN, MANUAL_MARK_OUT, MANUAL_SOURCE, MANUAL_TAG,
    META_ID, META_NOTE, META_RECORDED, META_SOURCE, META_UPDATED,
    _amount, _block_body, _check_version, _chunk_id, _currency, _marks, _mint_id, _normalize_dated,
    _parse_chunk, bill_fields_for, bill_index, build_txn,
    category_facets, category_rows, classify, content_of, decompose, effective_note, locate,
    manual_fields, manual_fields_for, manual_patch_fields, manual_replacement_body,
    normalize, normalize_manual, postings_of, read_override, render, resolve_account,
    resolve_category, version_of, view,
)



























_NEEDS_KEY = {"reapply": "needs_reapply", "reclose": "needs_reclose"}


def _closed_notice(root, months, kind, *, queries):
    """已结账月放行之后的**提示位**；涉及的月份都未结账时返回空字典。

    空字典是刻意的：未结账月的响应因此逐字节不变（既有前端零破坏），
    `closed_month` 这个键的**出现本身**就是「你刚改的是一个已结账月」。

    `kind`：
      `reapply`  改动落在**队列**里（改判），要重新入账才写进账本；
      `reclose`  改动已经落在**月文件**里，只差重出报表。
    """
    root = Path(root)
    hit = [m for m in dict.fromkeys(months)
           if m and month_state.is_closed(root, m, queries=queries)]
    if not hit:
        return {}
    return {
        "closed_month": True,
        # 改日期跨月时两个月都可能已结账——各自都要重结，别只报一个
        "closed_months": hit,
        _NEEDS_KEY[kind]: True,
        # **改完之后现算**：状态机看的是刚写下去的那些 mtime，
        # 算早了会拿到「改动还没发生」时的下一步
        "next_action": month_state.month_state(root, hit[0], queries=queries).get("next_action"),
    }


BILL_UNDO = "undo"






# ── 指令：记一笔 ────────────────────────────────────────────────

def _create_request(payload):
    if not isinstance(payload, dict):
        raise EntryError('请核对记账请求。', field='kind')
    # A lookup is deliberately not a valid legacy create body.
    lookup = 'receipt_only' in payload
    if lookup:
        entry = payload.get('entry')
        # The HTTP guard uses the top-level prepaid object to admit only this
        # publication's recovery path. Never let it override the original input.
        if (payload['receipt_only'] is not True or not isinstance(entry, dict)
                or set(payload) - {'prepaid'} != {'receipt_only', 'entry', 'idempotency_key'}
                or ('prepaid' in payload and payload['prepaid'] != entry.get('prepaid'))):
            raise EntryError('请核对记账回执请求。', field='receipt_only')
    elif 'idempotency_key' in payload:
        entry = {k: v for k, v in payload.items() if k != 'idempotency_key'}
    else:
        return payload, None, False
    key = payload['idempotency_key']
    if not isinstance(key, str) or not key.strip() or len(key) > 200:
        raise EntryError('请提供有效的记账操作标识。', field='idempotency_key')
    return entry, correction_digest(key), lookup


def _receipt_missing():
    raise CorrectionError('暂未查到完整的记账回执，请用原提交重试。', 'idempotency_key', 'entry_receipt_missing', 409)


def _prior_create(root, payload, key, lookup, *, queries, manual_moves):
    record = manual_moves.read_create(root, key)
    if record is None:
        if lookup:
            _receipt_missing()
        return None, None
    if record['request'] != correction_digest(payload):
        raise CorrectionError('同一次记账的内容已改变，请核对原提交。', 'idempotency_key', 'conflict', 409)
    mid = record['entry_id']
    previous = queries.entry_files.manual_index(root).get(mid)
    if previous is None and not record['complete'] and mid not in queries.entry_files.planned_manual_ids(root):
        if lookup:
            _receipt_missing()
        return mid, None  # reserved before an interrupted write
    if not previous or correction_digest(previous['chunk']) != record['voucher_hash']:
        raise CorrectionError('原凭证已有变化或已撤销，请先核对账本。', 'idempotency_key', 'entry_receipt_stale', 409)
    month = previous['month']
    if not manual_moves.month_included(root, month):
        if record['complete']:
            raise CorrectionError('原凭证所在月份未纳入账本，请先核对。', 'idempotency_key', 'entry_receipt_stale', 409)
        if lookup:
            _receipt_missing()
        # The month block was installed but its include was interrupted.
        from core.application.corrections import guard_closed
        guard_closed(root, [month], queries=queries)
        manual_moves.finish_include(root, month)
    if not record['complete'] and not lookup:
        manual_moves.save_create(root, dict(record, complete=True))
    return mid, previous


def create(root, payload, now=None, *, queries, protection, write_chunks, prepare_counter,
           manual_moves=None, quote_lookup=None):
    payload, key, lookup = _create_request(payload or {})
    prepaid = payload.get('prepaid') is not None
    scope = protection.manual_update_scope(root) if prepaid else protection.write_scope(root)
    with scope as physical, request_memo.fresh():
        root = Path(root)
        from core.application.corrections import guard_closed
        if prepaid:
            root = physical
            intent = correction_digest({'manual_prepaid': payload, **({'key': key} if key else {})})
            if lookup and manual_moves.pending_new_prepaid(root, intent):
                _receipt_missing()
            resumed = None if lookup else manual_moves.resume_new_prepaid(root, intent)
            if resumed is not None:
                queries.invalidate(root)
                if not key:
                    return _resume_manual_move(root, resumed, queries=queries)
        protection.require(root,write=True)
        intended_id = None
        if key:
            # Read the original posted voucher before validating a *new* write:
            # the month may now be closed or the preview may have expired.
            intended_id, previous = _prior_create(root, payload, key, lookup, queries=queries, manual_moves=manual_moves)
            if previous:
                return view(root, intended_id, previous['month'], previous['txn'], MANUAL_SOURCE, queries=queries)
        guard_closed(root,[str((payload or {}).get('date') or '')[:7]],
                     {'type':'manual_create','entry':payload}, queries=queries)
        if (payload or {}).get('kind') == 'double_entry':
            from core.application.manual_double import create_intent
            preview_id, previous = create_intent(root, payload, queries=queries)
            intended_id = preview_id or intended_id
            if previous:
                if key:
                    manual_moves.save_create(root, dict(key=key, request=correction_digest(payload), entry_id=intended_id,
                                                        voucher_hash=correction_digest(previous['chunk']), complete=True))
                return view(root, intended_id, previous["month"], previous["txn"], MANUAL_SOURCE, queries=queries)
        p = _normalize_for_write(root, payload, queries=queries, quote_lookup=quote_lookup)
        month = p["date"][:7]
        stamp = (now or datetime.now()).replace(microsecond=0).isoformat()
        mid = intended_id or _mint_id(root,entry_files=queries.entry_files)
        txn = build_txn(p, mid, stamp)
        text = render(txn)
        if key:
            # Bind before publishing so a lost response or an interrupted
            # acknowledgement can be resolved from the same physical chunk.
            record = dict(key=key, request=correction_digest(payload), entry_id=mid,
                          voucher_hash=correction_digest(text), complete=False)
            manual_moves.save_create(root, record)
        if p.get("normalize_counter"):
            prepare_counter(root, p["normalize_counter"])
        for account in sorted(p.get("normalize_counters", ())):
            prepare_counter(root, account)
        if prepaid:
            manual_moves.publish_prepaid(root, mid, month, month, None, text, intent,
                                         _prepaid_opening(root, txn))
            queries.invalidate(root)
        else:
            write_chunks(root, month, queries.entry_files.read_chunks(root, month) + [text])
        if key:
            if not manual_moves.month_included(root, month):
                _receipt_missing()
            manual_moves.save_create(root, dict(record, complete=True))
        out = view(root, mid, month, _parse_chunk(text), MANUAL_SOURCE,
                   editable_fields=manual_fields(p["kind"]), queries=queries)
        out.update(_closed_notice(root, [month], "reclose", queries=queries))
        return out


def _prepaid_opening(root, txn):
    from core.application.account_booking import BookingError, prepaid_account_bytes

    try:
        return prepaid_account_bytes(root, [txn])
    except (BookingError, OSError) as exc:
        raise EntryError(str(exc), field='prepaid') from exc


# ── 指令：改一笔 ────────────────────────────────────────────────

def _normalize_for_write(root, payload, *, queries, quote_lookup=None, prior=None, settlement_evidence=None):
    from core.application import manual_double
    from core.domain.manual_double import KIND

    if payload.get("kind") == KIND:
        return manual_double.prepare(root, payload, queries=queries, prior=prior, frozen=settlement_evidence)
    return normalize_manual(root, payload, policy_files=queries.report_files.policy_files, quote_lookup=quote_lookup, prior=prior)


def _patch_manual(root, hit, patch, seen, now, *, queries, intent, manual_moves, write_chunks, prepare_counter, quote_lookup,
                  settlement_evidence=None):
    month, txn = hit["month"], hit["txn"]
    _check_version(seen, content_of(txn))

    cur = decompose(txn)
    fields = manual_patch_fields(txn,patch)
    unknown = [k for k in patch if k not in fields and k != "version"]
    if unknown:
        k0 = sorted(unknown)[0]
        if k0 == "to_account_id":
            raise EntryError("这一笔不是转账，请先选择转账业务再填写转入账户。", field=k0)
        if k0 == "category":
            raise EntryError("转账不使用收支类别，请先选择收入或支出业务。", field=k0)
        raise EntryError('这笔手工记录不支持修改所选项目。',field=k0)
    body = manual_replacement_body(txn,patch)
    p = _normalize_for_write(root, body, queries=queries, quote_lookup=quote_lookup, prior=txn,
                             settlement_evidence=settlement_evidence)
    new_month = p["date"][:7]

    meta = txn.meta or {}
    stamp = (now or datetime.now()).replace(microsecond=0).isoformat()
    new_txn = build_txn(p, hit["id"], str(meta.get(META_RECORDED) or stamp),
                        stamp)
    text = render(new_txn)
    if p.get("normalize_counter"):
        prepare_counter(root, p["normalize_counter"])
    for account in sorted(p.get("normalize_counters", ())):
        prepare_counter(root, account)

    if p.get('prepaid'):
        manual_moves.publish_prepaid(root, hit['id'], month, new_month, hit['chunk'], text, intent,
                                     _prepaid_opening(root, new_txn))
        queries.invalidate(root)
    elif new_month == month:
        chunks = queries.entry_files.read_chunks(root, month)
        chunks[hit["idx"]] = text
        write_chunks(root, month, chunks)
    else:
        manual_moves.publish(root,hit['id'],month,new_month,hit['chunk'],text,intent)
        queries.invalidate(root)
    out = view(root, _chunk_id(text), new_month, _parse_chunk(text),
               MANUAL_SOURCE, editable_fields=manual_fields(p["kind"]), queries=queries)
    # 改日期跨月时**两个月**的月文件都动了，两边都要重结
    out.update(_closed_notice(root, [new_month, month], "reclose", queries=queries))
    return out


BILL_IMMUTABLE = {
    "amount": "金额来自账单，改不了——改它等于否定原始件。"
              "金额记错了：记一笔手动调整分录把差额补上；"
              "这笔本就不该进这本账：走账户页的「毁史」向导（删原始件+重放）。",
    "date": "日期来自账单，改不了——它和金额一样是原始件上的事实。",
    "currency": "币种来自账单，改不了。",
    "payee": "商户来自账单，改不了；要加说明请改备注（note）。",
    "to_account_id": "账单分录的科目走向由规则与你的确认决定，"
                     "不在「改一笔」里改；要改分类请用 category。",
}







BILL_SPLIT_REFUSAL = ("这一笔有多条收支腿（组合分录），{what}会改成什么样"
                      "不唯一。请记一笔手动调整分录把它拆开")
#: 改判自己把这笔判成了划转：撤销改判就回到有类别的样子，与「撤销的两阶段
#: 边界」（契约 §4：已入账之后走改判/撤销改判）同一条语义
BILL_TRANSFER_NO_CATEGORY = ("这笔已标为账户间划转，没有类别可改；"
                             "先撤销改判（undo）再改类别")
#: 确认卡划转可以改目标；改类别仍须先撤回队列上的划转决定。
BILL_QUEUE_TRANSFER = ("这笔是在确认卡上判成账户间划转的，没有类别可改。"
                       "请回待确认队列撤销划转决定，再重新并账")
BILL_TRANSFER_SOURCE_REFUSAL = ("这笔划转的原资金腿与对方腿无法唯一核对，"
                                "请回待确认队列核对原始账单后再改目标")
BILL_NO_CATEGORY_LEG = ("这一笔没有收支腿，{what}无从改起。"
                        "请记一笔手动调整分录")


def _bill_shape_guard(facets, transfer_editable, field, what):
    """改判能不能作用在这一笔上——**只看形态，不自己挑腿**。

    `facets` 是 `category_facets(txn)` 的四件套：前端用它决定按不按得下去，
    后端用同一份决定收不收——两边分叉的症状就是「按钮亮着、点了报一句
    对不上的错话」。
    """
    if facets["category_ambiguous"]:
        raise EntryError(BILL_SPLIT_REFUSAL.format(what=what), field=field)
    if facets["is_transfer"] and not transfer_editable:
        raise EntryError(BILL_QUEUE_TRANSFER, field=field)
    if not facets["is_transfer"] and not facets["category"]:
        raise EntryError(BILL_NO_CATEGORY_LEG.format(what=what), field=field)


def _queue_transfer_source(root, month, tid, item, txn, *, mode_of, source_reads):
    """以队列与提取事实证明唯一资金腿；不从转入/转出符号猜方向。"""
    txns = review_inputs.extracted_txns(root, month, mode_of=mode_of, source_reads=source_reads)
    raw = dict(zip(queue_identity.txn_ids(txns), txns)).get(tid)
    source, counter = item.get("account"), item.get("counter_account")
    if (raw is None or not source or not counter or source == counter
            or not source.startswith(("Assets:", "Liabilities:"))
            or len(raw.postings) != 2 or len(txn.postings) != 2):
        return None
    cash = [p for p in raw.postings if p.account == source]
    other = [p for p in raw.postings if p.account == counter]
    booked_cash = [p for p in txn.postings if p.account == source]
    if (len(cash) != 1 or len(other) != 1 or len(booked_cash) != 1
            or cash[0].units != booked_cash[0].units):
        return None
    return source


def _patch_bill(root, hit, patch, seen, now, *, review_files, queries):
    month, txn, tid = hit["month"], hit["txn"], hit["id"]
    month=hit.get('source_month') or month
    ov = read_override(root, month, tid, entry_files=queries.entry_files)
    _check_version(seen, content_of(txn, ov))
    from core import approved_financial_facts
    protected=tid in approved_financial_facts.records_for(root,month, read_approved=queries.correction_facts.approved_document)
    if protected and set(patch)-{'version','note'}:
        raise EntryError('这笔已按确认的往来结算依据更正，此处只可改备注；用途或撤销请先核对该次更正。',field='approved_purpose')

    if patch.get(BILL_UNDO):
        return _undo_bill(root, hit, patch, ov, review_files=review_files, queries=queries)

    facets = category_facets(txn)
    for k in patch:
        if facets['category_ambiguous'] and k in ('category','transfer_account_id'):
            _bill_shape_guard(facets,False,k,'改类别' if k=='category' else '改成划转')
        if facets['category_ambiguous'] and k=='add_rule':
            raise EntryError('这一笔有多条收支腿，不能按整笔账单学习单一类别规则；请分别核对具体用途',field=k)
        if k in ("category", "transfer_account_id", "add_rule", "repayment", "external_purpose") and k not in bill_fields_for(txn):
            if (txn.meta or {}).get('investment_contribution') in ('noncash_reward','opening_reward'):
                raise EntryError('这笔是已核实的非现金奖励，此处只能改备注；来源变更请核对后重新识别',field=k)
            from core.domain.wise_funding_facts import META
            if META in (txn.meta or {}):
                raise EntryError("这笔付款包含已核实的多币种出资或手续费，此处只能改备注；资金明细请核对来源后重新识别", field=k)
            raise EntryError("这笔还款或用途分录请返回原确认卡修改记账性质；此处可改备注或撤销改判", field=k)
        if k in BILL_IMMUTABLE:
            raise EntryError(BILL_IMMUTABLE[k], field=k)
        if k not in BILL_FIELDS and k not in ("version", BILL_UNDO,
                                              "transfer_sub_account"):
            raise EntryError(f"账单分录不支持改这一项：{k}", field=k)





    ov_made_transfer = bool((ov.get("transfer_account") or "").strip())
    qitems = {it["id"]: it for it in recorded_items(root, month)}
    qitem = qitems.get(tid) or qitems.get(queue_identity.base_id(tid)) or {}
    queue_made_transfer = bool(str(
        (qitem.get("decision") or {}).get("transfer_account") or "").strip())

    values = {}
    if "category" in patch:
        _bill_shape_guard(facets, ov_made_transfer and not queue_made_transfer,
                          "category", "改类别")
        if facets["is_transfer"]:
            raise EntryError(BILL_TRANSFER_NO_CATEGORY, field="category")
        # 先不按收/支过滤地解析，再判方向：过滤掉再报「不在可选范围」，
        # 用户只会以为是自己打错了类别名，而真正的原因是「那不是改分类」
        target = resolve_category(root, patch["category"], None)
        if target.split(":")[0] != facets["category"].split(":")[0]:
            raise EntryError(
                "支出不能改成收入类别（反之亦然）——那不是改分类，是改这笔钱的"
                "方向。请记一笔手动调整分录", field="category")
        values["account"] = target


        values["prev_account"] = facets["category"]
    if "transfer_account_id" in patch:




        source = None
        if queue_made_transfer:
            source = _queue_transfer_source(
                root, month, tid, qitem, txn,
                mode_of=queries.report_files.policy_files.matching_mode,
                source_reads=queries.source_reads,
            )
            if source is None:
                raise EntryError(BILL_TRANSFER_SOURCE_REFUSAL,
                                 field="transfer_account_id")
        _bill_shape_guard(facets, ov_made_transfer or source is not None, "transfer_account_id",
                          "改成划转")
        target = resolve_account(root, patch["transfer_account_id"],
                                 field="transfer_account_id",
                                 sub=patch.get("transfer_sub_account"))
        # 「这笔钱现在所在的账户」= 既不是收支腿、也不是**上一次改判换上去
        # 的那条划转腿**。后者不排掉的话，把目标原样再提交一次（幂等重放、
        # 界面重复提交）会被报成「转给自己」——又是一句反着说的话。
        held = ({source} if source is not None else
                {p.account for p in txn.postings if p.units} - {
                    facets["category"], (ov.get("transfer_account") or "").strip()})
        if target in held:
            raise EntryError(
                "划转目标就是这笔钱现在所在的账户——转给自己不是一笔账",
                field="transfer_account_id")
        values["transfer_account"] = target
        # 已经是划转的那些笔没有收支腿可留痕——上一次改判存下的 `prev_account`
        # （原来那条收支科目）才是真的「改前值」，不覆盖它
        if facets["category"]:
            values["prev_account"] = facets["category"]
        elif source is not None and not ov.get("prev_account"):
            values["prev_account"] = qitem["counter_account"]
        # 改成划转就不再是收支：把可能残留的类别改判一并清掉，免得写入端
        # 的互斥闸（`queue_api._check_decision`）拿着上一次的 account 当场拒
        values["account"] = ""
    if "note" in patch:
        # 备注写进 metadata，不动摘要：摘要是账单给的，且 txn_id 指纹算它
        values["note"] = str(patch["note"] or "")
    if "add_rule" in patch:
        # 「以后碰到这些词都这么记」。**不校验有没有同时改类别**：
        # 「确认这笔现在就是对的、以后照此办理」是正当用法，与确认卡上的
        # 「确认无误 + 学规则」同义（B1 断点①修的正是它在确认卡那半边的
        # 静默失效）。学到的科目在 apply 时取「这笔最终的收支腿」。
        kws = patch["add_rule"] or []
        if not isinstance(kws, list):
            raise EntryError("add_rule 必须是关键词数组", field="add_rule")
        values["add_rule"] = [s for s in (str(k).strip() for k in kws) if s]
    if not any(k in values for k in ("account", "transfer_account", "note",
                                     "add_rule")):
        raise EntryError("没有要改的项（账单分录可改：类别、划转目标、"
                         "备注、学规则；撤销上一次改判传 undo:true）")
    values["decided_on"] = (now or datetime.now()).replace(
        microsecond=0).isoformat()

    try:
        rec = review_commands.set_override(root, month, tid, values, files=review_files, queries=queries)
    except review_commands.Invalid as e:
        raise EntryError(str(e), field=e.field)
    out = view(root, tid, hit['month'], txn, "bill", rec, editable_fields=BILL_FIELDS, queries=queries)
    # 改判要经并账才落到账本上——**不自动跑结账脚本**（与政策变更同一条
    # 纪律：预览/写入与执行分离）。月度状态机随即把该月标成「队列比月文件
    # 新」，流程页的下一步自然变成重新并账。
    out["needs_reapply"] = True
    out["pending"] = {k: v for k, v in rec.items()
                      if k not in ("decided_on", "prev_account")}
    if protected:out['pending']={'note':rec['note']} if 'note' in rec else {}
    out["prev_account"] = rec.get("prev_account") or None
    out.update(_closed_notice(root, [month], "reapply", queries=queries))
    return out


def _undo_bill(root, hit, patch, ov, *, review_files, queries):
    ""















    month, txn, tid = hit.get('source_month') or hit["month"], hit["txn"], hit["id"]
    extra = [k for k in patch if k not in (BILL_UNDO, "version")]
    if extra:
        raise EntryError(
            f"撤销改判不能和别的改动同传：{sorted(extra)}。"
            "先撤销，再作新的改判", field=sorted(extra)[0])
    if not ov:
        out = view(root, tid, hit['month'], txn, "bill", {},
                   editable_fields=BILL_FIELDS, queries=queries)
        out.update({"needs_reapply": False, "pending": {},
                    "prev_account": None, "cleared": False})
        return out
    res = review_commands.clear_override(root, month, tid, files=review_files, queries=queries)
    out = view(root, tid, hit['month'], txn, "bill", {}, editable_fields=BILL_FIELDS, queries=queries)
    # 撤销与改判同为「经并账才生效」：账本上那笔此刻还带着上一次改判的
    # 结果，要跑一次 apply 才还原成队列决定给的样子
    out["needs_reapply"] = True
    out["pending"] = {}
    out["prev_account"] = None
    out["cleared"] = bool(res.get("cleared"))
    out.update(_closed_notice(root, [month], "reapply", queries=queries))
    return out



def update(root, entry_id, patch, version=None, now=None, *, queries, manual_moves, review_files, protection, write_chunks,
           prepare_counter, quote_lookup=None, settlement_evidence=None):
    root = Path(root)
    if not MANUAL_ID_RE.fullmatch(str(entry_id).strip()):
        with protection.write_scope(root):
            return _update(root,entry_id,patch,version,now,queries=queries,review_files=review_files,protection=protection,write_chunks=write_chunks,prepare_counter=prepare_counter)
    with protection.manual_update_scope(root) as physical, request_memo.fresh():
        intent = correction_digest(dict(entry_id=str(entry_id).strip(),version=version,patch=patch or {}))
        receipt = manual_moves.resume(physical,intent)
        if receipt is not None:
            queries.invalidate(physical)
            return _resume_manual_move(physical,receipt,queries=queries)
        return _update(physical,entry_id,patch,version,now,queries=queries,intent=intent,manual_moves=manual_moves,protection=protection,
                       write_chunks=write_chunks,prepare_counter=prepare_counter,quote_lookup=quote_lookup,
                       settlement_evidence=settlement_evidence)


def _resume_manual_move(root,receipt,*,queries):
    hit = locate(root,receipt['entry_id'],queries=queries)
    txn = hit['txn']
    fingerprint = hashlib.sha256(hit['chunk'].encode('utf-8')).hexdigest()
    if hit['month']!=receipt['new_month'] or fingerprint!=receipt['voucher_hash']:
        raise Conflict(version_of(content_of(txn)),content_of(txn))
    result = view(root,receipt['entry_id'],hit['month'],txn,MANUAL_SOURCE,editable_fields=manual_fields_for(txn), queries=queries)
    result.update(_closed_notice(root,[receipt['new_month'],receipt['old_month']], 'reclose',queries=queries))
    return result


def _update(root, entry_id, patch, version, now, *, queries, review_files=None, intent=None, manual_moves=None, protection,
            write_chunks, prepare_counter, quote_lookup=None, settlement_evidence=None):
    hit = locate(root, entry_id, queries=queries)
    from core.application.corrections import guard_closed
    protection.require(root,write=True)
    current=content_of(hit['txn'],read_override(root,hit['month'],entry_id, entry_files=queries.entry_files) if hit['source']=='bill' else {})
    _check_version(version,current)
    proposed={'type':'manual_update' if hit['source']==MANUAL_SOURCE else 'bill_undo' if (patch or {}).get('undo') is True else 'bill_override',
              'target':voucher_ref(root,hit['month'],hit['txn'],entry_id,hit['source'],scopes=queries.scopes),
              'version':version_of(current)}
    from core import voucher_annotations
    voucher_annotations.guard_legacy_patch(root,proposed['target'],hit['txn'],patch or {},
        read_override(root,hit.get('source_month') or hit['month'],entry_id, entry_files=queries.entry_files) if hit['source']=='bill' else {}, queries=queries)
    if proposed['type']!='bill_undo':proposed['patch']=patch
    guard_closed(root,[hit['month'],hit.get('source_month') or hit['month'],str((patch or {}).get('date') or '')[:7]],proposed, queries=queries)
    if hit["source"] == MANUAL_SOURCE:
        return _patch_manual(root, hit, patch or {}, version, now, queries=queries, intent=intent,
                             manual_moves=manual_moves,write_chunks=write_chunks,prepare_counter=prepare_counter,
                             quote_lookup=quote_lookup, settlement_evidence=settlement_evidence)
    return _patch_bill(root, hit, patch or {}, version, now, review_files=review_files, queries=queries)


# ── 指令：删一笔 ────────────────────────────────────────────────

BILL_DELETE_REFUSAL = (
    "这一笔是账单确认进来的，删不了——删掉等于当作这份账单上没有它。"
    "重复记账请走跨源去重/合并（提取阶段自动认）；"
    "记错了请记一笔手动调整分录把它冲销；"
    "这笔数据本就不该进这本账，走账户页的「毁史」向导（删原始件+重放）。")


def delete(root, entry_id, version=None, *, queries, protection, write_chunks):
    with protection.write_scope(root):
        root = Path(root)
        hit = locate(root, entry_id, queries=queries)
        from core.application.corrections import guard_closed
        protection.require(root,write=True)
        if hit["source"] != MANUAL_SOURCE:
            raise EntryError(BILL_DELETE_REFUSAL, field="id")
        _check_version(version,content_of(hit['txn']))
        guard_closed(root,[hit['month']],{'type':'manual_void','target':voucher_ref(root,hit['month'],hit['txn'],entry_id,hit['source'],scopes=queries.scopes),
                                        'version':version_of(content_of(hit['txn']))}, queries=queries)
        month = hit["month"]
        _check_version(version, content_of(hit["txn"]))
        chunks = queries.entry_files.read_chunks(root, month)
        del chunks[hit["idx"]]
        write_chunks(root, month, chunks)
        return {"id": entry_id, "month": month, "deleted": True,
                **_closed_notice(root, [month], "reclose", queries=queries)}


# ── 定位：id → 那一笔 ──────────────────────────────────────────


# ── 读侧：给每一行发 id / source / editable / version ──────────
