"""Manual blocks, entry normalization and authoritative transaction projections."""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
import secrets

from core.domain import policy_rules as policy
from core.application.saved_review import recorded_items
from core.contracts import operation_paths
from core import matching_rules as matching, review_inputs
from core.account_declarations import list_accounts
from core.application.account_availability import retired_accounts as deleted_accounts
from core.application.account_availability import funding_accounts, live_accounts
from core.application.extracted_transactions import raw_transactions
from core.domain.manual_block import (
    MANUAL_MARK_IN, MANUAL_MARK_OUT, META_ID, _block_body, _chunk_id, _marks, _parse_chunk,
)
from core.application.voucher_locator import voucher_ref
from core.contracts import queue_identity
from core.contracts.errors import CorrectionError
from core.contracts.identity import MANUAL_VOUCHER_ID as MANUAL_ID_RE
from core.domain import review_decisions
from core.domain.manual_entries import (
    EntryError, KINDS, MANUAL_FIELDS, decompose, manual_fields, manual_fields_for,
    manual_patch_fields, manual_replacement_body,
)




ID_PREFIX = "m-"

# 账单条目 id 的形状（`core/queue.txn_id` + 去塌陷后缀）。两条正则**互斥**
# 是 id 空间隔离的机器化断言（见模块文档串），tests/test_entries.py 钉死。
BILL_ID_RE = re.compile(r"^\d{4}-[0-9a-f]{6}(#\d+)?$")

# 分录 metadata 里的留痕键
META_SOURCE = "entry_source"
META_RECORDED = "recorded_at"
META_UPDATED = "updated_at"
META_NOTE = "note"
MANUAL_SOURCE = "manual"
MANUAL_TAG = "manual"

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
AMOUNT_RE = re.compile(r"^\d{1,15}(\.\d{1,8})?$")
CCY_RE = re.compile(r"^[A-Z][A-Z0-9'._-]{0,22}[A-Z0-9]$")


class Conflict(Exception):
    """「我看到的版本」对不上（409）：这一笔在编辑期间被别处改过。

    带上**当前内容**一起抛——契约 §1 的 `rev` 纪律：拒绝时要让人能重看
    再决定，而不是只说一句冲突。
    """

    def __init__(self, version, current):
        self.version = version
        self.current = current
        super().__init__("这一笔在你编辑期间被改过，请重看最新内容再决定")










def has_authored_entries(root,months,*,entry_files):
    """Find authored manual entries or professional adjustments for review."""
    return bool(entry_files.manual_index(root) or any(entry_files.read_adjustments(root,month) for month in months))


def content_of(txn, override=None):
    """一笔账**可寻址内容**的规范形态——版本哈希与 409 回传都用它。

    含 override 是刻意的：账单分录的改判写进队列文件之后分录本身还没变
    （要等重跑并账），若版本只算分录，第二个标签页拿着同一个版本号还能
    把改判覆盖掉，乐观锁就漏了。
    """
    from core.domain import manual_double
    from core.domain.prepayments import META as PREPAID_META

    prepaid = (txn.meta or {}).get(PREPAID_META)
    double = (txn.meta or {}).get(manual_double.META)
    return {
        "date": txn.date.isoformat(),
        "payee": txn.payee or "",
        "narration": txn.narration or "",
        "note": str((txn.meta or {}).get(META_NOTE) or ""),
        "postings": [[p.account, str(p.units.number), p.units.currency]
                     for p in txn.postings if p.units],
        "override": {k: v for k, v in sorted((override or {}).items())
                     if k in review_decisions.OVERRIDE_FIELDS},
        **({"prepaid": prepaid} if prepaid else {}),
        **({"double_entry": double} if double else {}),
    }


def effective_note(txn,override=None):
    """An explicit empty override clears the note; narration is not a note."""
    if override is not None and 'note' in override:return str(override['note'] or '')
    return str((txn.meta or {}).get(META_NOTE) or '')


def version_of(content):
    raw = json.dumps(content, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _check_version(seen, content):
    cur = version_of(content)
    if seen is not None and str(seen) != cur:
        raise Conflict(cur, content)
    return cur






def _mint_id(root,taken=None,*,entry_files):
    taken = set(taken if taken is not None else entry_files.manual_index(root))
    taken.update(entry_files.planned_manual_ids(root))
    for _ in range(64):
        mid = ID_PREFIX + secrets.token_hex(4)
        if mid not in taken:
            return mid
    raise EntryError("生成分录编号失败，请重试")


def _amount(raw, field="amount"):
    ""
    s = str(raw if raw is not None else "").strip()
    if isinstance(raw, float):
        raise EntryError("金额必须是字符串形式的十进制数（如 \"123.45\"），"
                         "不接受浮点数", field=field)
    if not AMOUNT_RE.fullmatch(s):
        raise EntryError(f"金额格式应为不带符号的十进制数，如 123.45：{s or '（空）'}",
                         field=field)
    try:
        v = Decimal(s)
    except InvalidOperation:
        raise EntryError(f"金额不是合法数字：{s}", field=field)
    if v <= 0:
        raise EntryError("金额必须大于 0。收/支/转账的方向由「记什么」决定，"
                         "不靠正负号", field=field)
    return v


def resolve_account(root, raw, field="account_id", sub=None, *, as_of=None):
    ""





    from core import accounts_registry

    s = str(raw or "").strip()
    if not s:
        raise EntryError("请选择账户", field=field)
    when = as_of
    live = {a["account"]: a for a in live_accounts(root, as_of=when)}

    if accounts_registry.ID_RE.fullmatch(s):
        rows = accounts_registry.ensure(root,write=when is None)
        row = accounts_registry.by_id(rows, s)
        if row is None:
            raise EntryError(f"没有这个账户：{s}", field=field)
        cands = [a for a in row["beancount_accounts"] if a in live]
        if not cands:
            raise EntryError(
                f"账户「{row['name']}」名下没有可记账的科目"
                "（可能已停用或已删除）", field=field)
        if len(cands) == 1:
            return cands[0]
        pick = str(sub or "").strip()
        if pick in cands:
            return pick
        # 文案里**不出现载荷键名**（F-52 ③）：`detail` 是给人看的一句话，
        # 「sub_account」是机器该读的事——机器要的那份就在 `field` 与
        # `options` 里，人这边只需要知道「下拉里挑一个」。
        raise EntryError(
            f"账户「{row['name']}」下有多个科目，请选择记在哪一个："
            f"{'、'.join(live[c]['cn_l2'] or c for c in cands)}",
            field=field,
            options=[{"account": c, "name": live[c]["cn_l2"] or c}
                     for c in cands])

    if s in live:
        return s
    raise EntryError(
        f"账户不在可记账范围（可能不存在、已停用或已删除）：{s}", field=field)


def category_rows(root, side=None, *, as_of=None):
    """收支类别白名单（`GET /api/accounts` 同一份实现）。"""
    when=as_of
    if when:
        gone=deleted_accounts(root)
        rows=[dict(r,side='exp' if r['root']=='Expenses' else 'inc') for r in list_accounts(root)
              if r['root'] in ('Expenses','Income') and r['date']<=str(when)
              and (not r['closed_date'] or str(when)<r['closed_date']) and r['account'] not in gone]
    else:
        rows = [r for g in review_inputs.accounts(root) for r in g["rows"]]
    return [r for r in rows if not r["account"].endswith(":Uncategorized")
            and (side is None or r["side"] == side)]


def manual_counter_scope(root, as_of, source, *, policy_files, retained_category=None):
    ""
    from core.domain.decision_rules import counter_account_leaf
    rows = review_inputs.account_catalog(root, policy_files=policy_files)
    if source:
        funding = rows.get(source)
        if not funding or not funding["available"] or not (funding.get("transfer_currencies") != [] or
                                  (funding["role"] == "liability" and funding.get("source_owned"))):
            return [], False
    return [r for r in rows.values() if counter_account_leaf(r, preserve_alias=r["account"] == retained_category)
            and r["date"] <= str(as_of) and r["account"] != source], True


def resolve_category(root, raw, side, field="category", *, as_of=None):
    """中文类别名（或科目名）→ 收支科目。白名单外一律拒。"""
    s = str(raw or "").strip()
    if not s:
        raise EntryError("请选择类别", field=field)
    rows = category_rows(root, side, as_of=as_of)
    exact = [r for r in rows if r["account"] == s]
    if exact:
        return exact[0]["account"]
    named = [r for r in rows if r["cn_l2"] == s]
    if len(named) == 1:
        return named[0]["account"]
    if len(named) > 1:
        raise EntryError(
            f"「{s}」对应多个科目，请直接给科目名：{'、'.join(r['account'] for r in named)}",
            field=field,
            options=[{"account": r["account"], "name": r["cn_l2"]} for r in named])
    raise EntryError(
        f"类别不在可选范围：{s}。可选类别见账户与类别清单（GET /api/accounts）",
        field=field)


def _currency(root, raw, account, field="currency", *, as_of=None, policy_files):
    s = str(raw or "").strip()
    if s:
        if not CCY_RE.fullmatch(s):
            raise EntryError(f"币种应为大写字母/数字，如 CNY：{s}", field=field)
        return s
    when = as_of
    live = {a["account"]: a for a in live_accounts(root, as_of=when)}
    ccys = (live.get(account) or {}).get("currencies") or []
    if len(ccys) == 1:
        return ccys[0]
    return policy.functional_currency(policy_files.projection(root))


def normalize(root, payload, *, policy_files, quote_lookup=None, prior=None):
    """产品语言载荷 → 记账所需的全部要素（**唯一实现**）。"""
    p = payload or {}
    kind = str(p.get("kind") or "").strip()
    if kind not in KINDS:
        raise EntryError(f"记账类型应为 {'/'.join(KINDS)} 之一：{kind or '（空）'}",
                         field="kind")
    date = str(p.get("date") or "").strip()
    if not DATE_RE.fullmatch(date):
        raise EntryError(f"日期格式应为 YYYY-MM-DD：{date or '（空）'}", field="date")
    try:
        as_of = datetime.strptime(date, "%Y-%m-%d").date()
    except ValueError:
        raise EntryError(f"没有这一天：{date}", field="date")

    # The transaction's date is authoritative for real Open/Close boundaries.
    # The configured onboarding month is not a lower bound on transactions.
    return _normalize_dated(root, p, kind, date, as_of=as_of, policy_files=policy_files,
                            quote_lookup=quote_lookup, prior=prior)


def _normalize_dated(root, p, kind, date, *, as_of, policy_files, quote_lookup=None, prior=None):
    account = resolve_account(root, p.get("account_id"),
                              sub=p.get("sub_account"), as_of=as_of)
    amount = _amount(p.get("amount"))
    currency = _currency(root, p.get("currency"), account, as_of=as_of, policy_files=policy_files)

    out = {"kind": kind, "date": date, "account": account,
           "amount": amount, "currency": currency,
           "note": str(p.get("note") or "").strip(),
           "payee": str(p.get("payee") or "").strip(),
           "category": None, "to_account": None, "label": ""}

    prepaid = p.get("prepaid")
    if prepaid is not None:
        if kind != "expense":
            raise EntryError("只有实际支付服务款的支出可以登记预付。", field="prepaid")
        out.update(_normalize_prepaid(root, prepaid, out, as_of, policy_files=policy_files,
                                      quote_lookup=quote_lookup, prior=prior))
    elif kind == "transfer":
        to = resolve_account(root, p.get("to_account_id"), field="to_account_id",
                             sub=p.get("to_sub_account"), as_of=as_of)
        if to == account:
            raise EntryError("转出与转入是同一个科目，这笔转账没有内容",
                             field="to_account_id")
        out["to_account"] = to
    else:
        choice = p.get("category")
        if isinstance(choice, str) and choice.startswith(("Assets:", "Liabilities:")):
            original = decompose(prior) if prior is not None else {}
            counters, _ = manual_counter_scope(root, as_of, account, policy_files=policy_files,
                retained_category=original.get("category") if original.get("kind") == kind else None)
            target = next((r for r in counters if r["account"] == choice), None)
            if not target:
                raise EntryError("请选择适用于此收付款的个人往来明细。", field="category")
            out["category"] = choice
            out["user_counter_account"] = choice
            if target["currencies"] and currency not in target["currencies"]:
                out["normalize_counter"] = choice
        else:
            out["category"] = resolve_category(
                root, choice, "exp" if kind == "expense" else "inc", as_of=as_of)



    cn = review_inputs.account_names(root)
    tgt = out["category"] or out["to_account"]
    out["label"] = cn.get(tgt, tgt) if tgt else ""
    return out


def _normalize_prepaid(root, value, parts, when, *, policy_files, quote_lookup, prior):
    from core.contracts.period import month_last_day
    from core.domain import accounting_policy, durable_fx, prepayments
    from core.domain.account_vocabulary import PREPAYMENT_CN_L1

    if not isinstance(value, dict) or set(value) - {"expense_account", "start_month", "months", "base_amount"}:
        raise EntryError("请填写完整的预付服务和实际付款资料。", field="prepaid")
    try:
        terms = prepayments.terms({key: supplied for key, supplied in value.items() if key != "base_amount"}, when)
    except ValueError as exc:
        raise EntryError(str(exc), field="prepaid") from exc
    pol = policy_files.optional_projection(root) or {}
    base = accounting_policy.functional_currency(pol)
    expense = terms["expense_account"]
    typed = {row['account']:row for row in list_accounts(root)}
    retired = deleted_accounts(root)
    destination = typed.get(expense)
    start = str(month_last_day(terms["start_month"]))
    if (not destination or expense in retired or destination['closed'] or destination['date'] > start
            or destination['cn_l1'] == '折旧费用' or (destination['currencies'] and base not in destination['currencies'])):
        raise EntryError("请选择摊销开始时可用的普通费用科目。", field="prepaid.expense_account")
    target = typed.get(prepayments.ACCOUNT)
    if (prepayments.ACCOUNT in retired or (target and (
            target['closed'] or target['date'] > str(when) or target['cn_l1'] != PREPAYMENT_CN_L1
            or target['currencies'] and base not in target['currencies']))):
        raise EntryError("预付账款明细与账本登记冲突，请先核对科目。", field="prepaid")

    paid, ccy = parts['amount'], parts['currency']
    actual = value.get('base_amount')
    price = None
    quotes = {}
    if ccy == base:
        if actual not in (None, ''):
            raise EntryError("本位币付款直接按实付金额入账。", field="prepaid.base_amount")
        cost = paid
    elif actual not in (None, ''):
        try:
            cost = _amount(actual)
        except EntryError as exc:
            raise EntryError(str(exc), field="prepaid.base_amount") from exc
        price = cost / paid
        quotes[ccy] = {'basis':'source','provider':'manual_document', 'requested_on':str(when),
                       'observed_on':str(when), 'currency':ccy, 'base':base, 'rate':format(price,'f')}
    else:
        facts = dict(account=prepayments.ACCOUNT,currency=base,original_amount=paid,original_ccy=ccy,source_rate=None)
        decision = {durable_fx.FIELD:{'basis':durable_fx.TRANSACTION_DATE}}
        request, = durable_fx.quote_requests(facts, decision, when)
        retained = _prior_prepaid_quote(prior, parts, base)
        if retained:
            decision[durable_fx.FIELD] = retained
        candidate = durable_fx.acquisition_cost(facts, decision, when,
            lambda request: quote_lookup(root, request) if quote_lookup else None)
        if candidate is None:
            raise MissingPrepaidQuote(request)
        cost, price = candidate['cost'], candidate['fx_rate']
        quotes[ccy] = retained or durable_fx.quote_record(request, candidate['fx_date'], price, 'historical_fiat')
    return {'category': expense, 'prepaid': terms, 'prepaid_cost': cost,
            'prepaid_currency': base, 'prepaid_price': price, 'prepaid_quotes': quotes}


class MissingPrepaidQuote(CorrectionError):
    def __init__(self, request):
        super().__init__("缺少交易日正式汇率。可重试保存，或按原始凭据填写本位币实付本金。",
                         "prepaid.base_amount", "historical_rate_unavailable", 400)
        self.request = request


def _prior_prepaid_quote(prior, parts, base):
    from core.domain.prepayments import registration

    reg = registration(prior) if prior is not None else None
    if not reg or prior.date.isoformat() != parts['date'] or reg['currency'] != base:
        return None
    actual = next((p.units for p in prior.postings if p.account == parts['account'] and p.units), None)
    if actual is None or actual.currency != parts['currency'] or actual.number != -parts['amount']:
        return None
    quote = reg.get('quotes', {}).get(actual.currency)
    return quote if quote and quote.get('basis') == 'transaction_date' else None


def postings_of(p):
    """借贷方向由 kind + 账户组合推导——**用户永不选借贷**。

        支出  资金账户 −金额 / 费用类别 +金额
        收入  资金账户 +金额 / 收入类别 −金额
        转账  转出账户 −金额 / 转入账户 +金额

    转账两腿同币种：跨币种转账要认汇兑损益，那是会计判断，不在「记一笔」
    里替用户做（产品说明书第九节）。
    """
    amt, ccy = p["amount"], p["currency"]
    if p["kind"] == "expense":
        return [(p["account"], -amt, ccy), (p["category"], amt, ccy)]
    if p["kind"] == "income":
        return [(p["account"], amt, ccy), (p["category"], -amt, ccy)]
    return [(p["account"], -amt, ccy), (p["to_account"], amt, ccy)]


def build_txn(p, manual_id, recorded_at, updated_at=None):
    from core.journal.core import amount as bamount
    from core.journal.core import data

    meta = {META_ID: manual_id, META_SOURCE: MANUAL_SOURCE,
            META_RECORDED: recorded_at}
    if p.get("user_counter_account"):
        meta["user_counter_account"] = p["user_counter_account"]
    if updated_at:
        meta[META_UPDATED] = updated_at
    tags = {MANUAL_TAG}
    if p.get("double_record"):
        from core.domain import manual_double

        record = p["double_record"]
        postings = manual_double.postings(record)
        meta[manual_double.META] = json.dumps(record, ensure_ascii=False, sort_keys=True)
    elif p.get('prepaid'):
        from core.domain import prepayments

        base, cost = p['prepaid_currency'], p['prepaid_cost']
        # Preserve exact receipt amount and ordinary minor-unit precision when
        # a documented cross-currency amount implies a repeating unit rate.
        amount = cost.quantize(Decimal('0.01')) if cost.as_tuple().exponent > -2 else cost
        price = bamount.Amount(p['prepaid_price'], base) if p['prepaid_price'] is not None else None
        postings = [data.Posting(p['account'], bamount.Amount(-p['amount'], p['currency']), None, price, None, None),
                    data.Posting(prepayments.ACCOUNT, bamount.Amount(amount, base), None, None, None, None)]
        meta[prepayments.META] = prepayments.encode(p['prepaid'], {'cost':cost, 'currency':base},
                                                      p['date'][:7], manual_id, p['prepaid_quotes'])
        tags.add(prepayments.PURCHASE_TAG)
    else:
        postings = [data.Posting(acct, bamount.Amount(num, ccy), None, None, None, None)
                    for acct, num, ccy in postings_of(p)]
    return data.Transaction(
        meta, datetime.strptime(p["date"], "%Y-%m-%d").date(), "*",
        p["payee"] or None, p["note"] or p["label"] or "手动记账",
        frozenset(tags), frozenset(), postings)


def render(txn):
    from core.journal.parser import printer
    return printer.format_entry(txn).rstrip("\n")




def category_facets(txn, names=None):
    ""
























    legs = [p for p in txn.postings if p.units]
    cats = [p for p in txn.postings
            if p.account.startswith(("Expenses:", "Income:"))]
    category = cats[0].account if len(cats) == 1 else None
    cn = names or {}
    from core.transaction_view import designated_counter_account, transaction_kind, SPECIAL_KINDS
    special = transaction_kind(txn) in SPECIAL_KINDS
    counter_account = designated_counter_account(txn)
    from core.domain import manual_double
    try:
        record = manual_double.record_of(txn)
    except ValueError:
        record = None
    party_postings = bool(record and record.get("counterparties"))
    return {
        # 这笔现在记在哪个类别（唯一收支腿）。`null` 有两种成因，由下面
        # 两个布尔字段分辨，前端零推理
        "category": category,
        "category_cn": cn.get(category, category) if category else None,
        # 多条收支腿：改类别/改划转都会拒（改成什么样不唯一），界面该直接
        # 把「改类别」按钮灰掉而不是等提交后吃一个 400
        "category_ambiguous": len(cats) > 1,
        # 两腿都是资金账户 = 这笔是自己账户间的划转，没有类别可显示。
        # `#transfer` 标签（确认流改判成划转时打的）与「一条收支腿都没有」
        # 都算——前者是人说的，后者是分录形状本身说的
        "is_transfer": not (special or counter_account or party_postings) and (
            matching.TRANSFER_TAG in (txn.tags or frozenset()) or (not cats and len(legs) >= 2)),
        **({"counter_account": counter_account, "counter_account_cn": cn.get(counter_account, counter_account)}
           if counter_account else {}),
    }


def view(root, entry_id, month, txn, source, override=None, editable_fields=(), *, queries):
    """一笔账的对外形态（三条指令的响应与 409 回传共用一份）。

    类别四件套见 `category_facets()`——那一份判据与
    `GET /api/transactions` 的每一行共用，本函数不自己挑腿。
    """
    content = content_of(txn, override)
    cn = review_inputs.account_names(root)
    legs = [p for p in txn.postings if p.units]
    from core.transaction_view import descriptive_fields, controls
    from core.matching_rules import cash_of
    cash=cash_of(root)
    securities={a['account'] for a in list_accounts(root)
                if a['account'].startswith('Assets:') and a['cn_l1']=='交易性金融资产'}
    noncash_bill=source=='bill' and not any(p.units and p.units.number and p.account in cash for p in txn.postings)
    source_month=(txn.meta or {}).get('source_month') or month
    groups = {it["id"] for it in recorded_items(root, source_month)} if source == "bill" else set()
    if source == "bill":
        editable_fields = bill_fields_for(txn)
    elif source==MANUAL_SOURCE:
        editable_fields=manual_fields_for(txn)
    from core import approved_financial_facts
    raw = (raw_transactions(root,month,mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads).get(entry_id)
           if source == 'bill' and (txn.meta or {}).get('approved_financial_fact') else None)
    purpose = approved_financial_facts.lookup(root,month,entry_id,txn,cn,raw_transaction=raw, read_approved=queries.correction_facts.approved_document) if source=='bill' else None
    result = {
        "id": entry_id,
        "month": month,
        "voucher_ref": voucher_ref(
            root,month,txn,entry_id,source,scopes=queries.scopes),
        "source": source,
        "date": txn.date.isoformat(),
        "payee": txn.payee or "",
        "narration": txn.narration or "",
        **descriptive_fields(txn, cash_accounts=cash),
        **controls(txn, entry_id, source, source_month, groups,
                   securities=securities, cash_accounts=cash, currencies=queries.report_files.policy_files.currencies(root)),
        "note": effective_note(txn,override) if purpose or noncash_bill else content["note"] or (txn.narration or ""),
        **({'approved_purpose':purpose} if purpose else {}),
        "postings": [{"account": p.account,
                      "account_cn": cn.get(p.account, p.account),
                      "amount": str(p.units.number),
                      "currency": p.units.currency} for p in legs],
        **category_facets(txn, cn),
        "version": version_of(content),
        "editable": bool(editable_fields),
        "editable_fields": list(editable_fields),
    }
    if source == MANUAL_SOURCE:
        from core.domain import manual_double
        if (txn.meta or {}).get(manual_double.META):
            try:
                result["double_entry"] = manual_double.edit_values(txn, manual_double.record_of(txn))
            except ValueError:
                pass  # Keep historic postings visible even if the authored shape is invalid.
        from core.domain import prepayments
        registered = prepayments.registration(txn)
        if registered:
            result['prepaid'] = decompose(txn)['prepaid']
            result['prepaid_preview'] = prepayments.preview(
                {'cost':Decimal(registered['cost']), 'currency':registered['currency']}, result['prepaid'])
    from core import voucher_annotations
    return voucher_annotations.apply_to_view(root,result,txn,override, queries=queries)






BILL_FIELDS = ("category", "note", "add_rule", "transfer_account_id")


def bill_fields_for(txn):
    from core.transaction_view import designated_counter_account, transaction_kind, SPECIAL_KINDS
    from core.domain.wise_funding_facts import META
    return ("note",) if (category_facets(txn)['category_ambiguous']
                         or designated_counter_account(txn)
                         or transaction_kind(txn) in SPECIAL_KINDS or META in (txn.meta or {})
                         or (txn.meta or {}).get('investment_contribution') in ('noncash_reward','opening_reward')) else BILL_FIELDS




def normalize_manual(root,payload,*,policy_files,quote_lookup=None,prior=None):
    try:return validate_daily(root,payload,policy_files=policy_files,quote_lookup=quote_lookup,prior=prior)
    except MissingPrepaidQuote:raise
    except CorrectionError as exc:
        raise EntryError(exc.detail,field=exc.field,options=exc.extra.get('options')) from exc



def read_override(root, month, tid, *, entry_files):
    from core.source_effective import owner_month
    month=owner_month(root,month,tid,source_files=entry_files)
    ov = review_inputs.read_overrides(root, month)
    return ov.get(tid) or ov.get(queue_identity.base_id(tid)) or {}


def locate(root, entry_id, *, queries):
    ""
    eid = str(entry_id or "").strip()
    if MANUAL_ID_RE.fullmatch(eid):
        hit = queries.entry_files.manual_index(root).get(eid)
        if hit is None:
            raise EntryError(f"没有这一笔：{eid}", field="id")
        return {**hit, "id": eid, "source": MANUAL_SOURCE}
    if not BILL_ID_RE.fullmatch(eid):
        raise EntryError(
            f"分录编号形状不对：{eid or '（空）'}。"
            "手动记的一笔形如 m-1a2b3c4d，账单进来的一笔形如 0801-abc123",
            field="id")
    idx = bill_index(root, queries=queries)
    hit = idx.get(eid)
    if hit is None:
        raise EntryError(
            f"账本里找不到这一笔：{eid}。它可能还没入账、或已随重新提取改号",
            field="id")
    return {**hit, "id": eid, "source": "bill"}



def classify(root,entries,*,issued_scope=None,entry_files,include_refs=True):
    ""













    from core.journal.core.data import Transaction

    spans = {}
    for m in entry_files.known_months(root):
        sp = entry_files.auto_block_span(root,m)
        if sp:
            spans[sp[0]] = (m, sp[1], sp[2])

    per_month = {}
    out = {}
    for e in entries:
        if not isinstance(e, Transaction):
            continue
        meta = e.meta or {}
        if meta.get('adjustment_id'):
            # A professional adjustment has its real id inside VoucherRef, but
            # is not editable through the legacy /entries two-leg API.
            out[id(e)]={'id':None,'source':'other','month':f'{e.date:%Y-%m}'}
            continue
        mid = meta.get(META_ID)
        if mid:
            out[id(e)] = {"id": str(mid), "source": MANUAL_SOURCE,
                          "month": f"{e.date:%Y-%m}"}
            continue
        month = entry_files.posted_block_month(spans,meta)
        if month is not None:
            per_month.setdefault(month, []).append(e)
        else:
            out[id(e)] = {"id": None, "source": "other",
                          "month": f"{e.date:%Y-%m}"}

    for m, txns in per_month.items():
        txns=sorted(txns,key=lambda e:(e.meta or {}).get('lineno',0))
        from core.source_effective import verify_posted
        for e in txns:verify_posted(root,e,m,source_files=entry_files)
        for tid, e in zip(queue_identity.txn_ids(txns), txns):
            out[id(e)] = {"id": tid, "source": "bill", "month": f'{e.date:%Y-%m}',"source_month":m}
    if not include_refs:
        return out
    occurrences={}
    for e in entries:
        item=out.get(id(e))
        if item:
            ref=voucher_ref(root,item['month'],e,item['id'],item['source'],issued_scope=issued_scope,scopes=entry_files)
            key=(item['month'],ref['content_revision'])
            ordinal=occurrences.get(key,0);occurrences[key]=ordinal+1
            if not item['id']:
                ref=voucher_ref(root,item['month'],e,None,item['source'],ordinal=ordinal,issued_scope=issued_scope,scopes=entry_files)
            item['voucher_ref']=ref
    return out


def bill_index(root, entries=None, *, queries):
    """`{条目 id: {"month","txn"}}`——账单分录按 id 反查（改判用）。"""
    if entries is None:
        entries = queries.load(root).entries
    idx = classify(root,entries,entry_files=queries.entry_files)
    out = {}
    for e in entries:
        info = idx.get(id(e))
        if info and info["source"] == "bill":
            out[info["id"]] = {"month": info["month"], "txn": e,"source_month":info.get('source_month',info['month'])}
    return out


def valid_date(value):
    try:
        when = date.fromisoformat(value)
        if not isinstance(value, str) or when.isoformat() != value or when > date.today():
            raise ValueError()
        return when
    except (TypeError, ValueError):
        raise CorrectionError('请选择有效的记账日期', 'date') from None


def account_choices(root, when, *, pol, retained_accounts=()):
    from core.domain.account_vocabulary import counterparty_identities

    ccys=policy.currencies(pol)
    unit=policy.get('fair_value.unit_cost',{},pol) or {}
    denied=set(unit)
    denied.update(v[1] for v in unit.values() if isinstance(v,(list,tuple)) and len(v)>1)
    for key in ('fx.technical_equity','fair_value.pnl_account','fx.pnl_account','fixed_assets.cost_account'):
        value=policy.get(key,None,pol)
        if value:denied.add(value)
    gone=deleted_accounts(root)
    allowed_l1={'库存现金','银行存款','其他货币资金','其他应收款','其他应付款','长期借款',
                '生活费用','文教娱乐','社交往来','金融与投资费用','工资收入','投资收益','其他收入'}
    result=[]
    rows = {row["account"]: row for row in list_accounts(root)}
    identities = counterparty_identities(rows)
    for row in rows.values():
        account=row['account'];reason=None
        currencies=[c for c in ccys if not row['currencies'] or c in row['currencies']]
        if account in gone:reason='该账户已删除，不能新增记账'
        elif date.fromisoformat(row['date'])>when or (row['closed_date'] and date.fromisoformat(row['closed_date'])<=when):
            reason='该科目在所选日期尚未启用或已经停用'
        elif account in denied or row['cn_l1'] not in allowed_l1 or not currencies:
            reason='该科目由原始来源、持仓或自动计量处理，不能手工调整'
        counter = identities.get(account)
        if reason is None and counter and counter.get("counter_primary") and account not in retained_accounts:
            reason = '历史往来科目只供查看，不能用于新的记账'
        result.append(dict(account=account,name=row['cn_l2'] or row['cn_l1'] or account,
                           root=row['root'],currencies=currencies,allowed=reason is None,reason=reason,
                           **({key: counter[key] for key in ("counter_label", "counter_primary") if key in counter}
                              if counter else {})))
    return result


def validate_daily(root,entry,*,policy_files,quote_lookup=None,prior=None):
    try:
        when=valid_date(entry.get('date'))
        normalized=normalize(root,entry,policy_files=policy_files,quote_lookup=quote_lookup,prior=prior)
        pol=policy_files.optional_projection(root) or {}
        declared={r['account']:r for r in list_accounts(root)}
        if normalized['currency'] not in policy.currencies(pol) or any(
                declared[a]['currencies'] and normalized['currency'] not in declared[a]['currencies']
                for a in (normalized['account'],normalized['to_account'],normalized['category'])
                if a and a != normalized.get('normalize_counter')
                and (not normalized.get('prepaid') or a != normalized['category'])):
            raise CorrectionError('所选币种不属于这个账户的记账范围','currency')
        previous = decompose(prior) if prior is not None else {}
        retained = {previous.get("account"), previous.get("to_account")}
        eligible = {r['account']: r for r in account_choices(root, when, pol=pol, retained_accounts=retained) if r['allowed']}
        funding = {row["account"] for row in funding_accounts(root, as_of=when)}
        from core.domain.manual_entries import original_posting_side

        for leg in ("account", "to_account"):
            account = normalized[leg]
            if account and (account not in eligible or account not in funding and account != previous.get(leg)):
                raise CorrectionError('请选择可用于此收付款的现金或信用账户。', leg + "_id")
            if (eligible.get(account) or {}).get("counter_primary"):
                side = "debit" if leg == "to_account" or normalized["kind"] == "income" else "credit"
                if original_posting_side(prior, account) != side:
                    raise CorrectionError("历史往来科目只能保留在原来的借贷方向。", leg + "_id")
        return normalized
    except EntryError as exc:
        raise CorrectionError(str(exc),exc.field,**({'options':exc.options} if exc.options else {})) from exc
