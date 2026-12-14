""




from core.domain import review_decisions
from core.domain.account_vocabulary import counter_account_option, ordinary_counter_leaf, credit_card
from core.domain.approved_purpose import current_purpose
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import re

from core.journal.core.amount import from_string


from core.matching_facts import BANK_FEE_ACCOUNT, bank_fee_components, statement_card_credit


class DecisionError(ValueError):
    def __init__(self, detail, field, code="invalid_decision"):
        super().__init__(detail)
        self.field, self.code = field, code


class Catalog(dict):
    """Explicit request/apply context; account iteration remains compatible."""

    def __init__(self, *args, approved_records=None, find_original=None, memoize_refunds=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.approved_records = {} if approved_records is None else approved_records
        self.find_original = find_original
        self.refund_results = {} if memoize_refunds else None


def approved_purpose(item,rows,txn=None,names=None):
    record=getattr(rows,'approved_records',{}).get(item.get('id'))
    if record is None:return None
    return current_purpose(record,txn,names)


def context(item, txn=None):
    source = item.get("account") or ""
    role = {"Assets": "asset", "Liabilities": "liability"}.get(source.split(":")[0], "other")
    try:
        cash = from_string(str(item.get("amount") or ""))
        if not cash.number.is_finite():
            raise ValueError("nonfinite")
    except (ValueError, TypeError, InvalidOperation, AssertionError):
        return {"source_account": source or None, "source_role": role,
                "direction": "unknown", "currency": None, "amount": None,
                "safe_counter": False}
    safe = False
    funded = False
    separate_fee = False
    priced_currency = None
    if txn is not None:
        from core.journal.core.number import MISSING
        from core.matching_facts import cash_leg
        leg = cash_leg(txn)
        others = [p for p in txn.postings if p is not leg]
        safe = bool(leg is not None and len(txn.postings) == 2 and len(others) == 1
                    and leg.account == source and leg.units == cash
                    and others[0].account == item.get("counter_account")
                    and others[0].account != source
                    and all(p.cost is None and p.price is None for p in txn.postings))
        if safe and others[0].units is not None and others[0].units is not MISSING:
            safe = (others[0].units.currency == cash.currency
                    and others[0].units.number == cash.number.copy_negate())
        fee_components = bank_fee_components(txn)
        if fee_components:
            funding, purchase, _fee = fee_components
            separate_fee = (funding.account == source and funding.units == cash
                            and purchase.account == item.get("counter_account"))
        from core.domain.wise_funding_facts import purchase_evidence, META
        if META in (txn.meta or {}):
            funded = bool(purchase_evidence(txn) and leg is not None and leg.account == source and leg.units == cash
                          and item.get('counter_account') == txn.meta.get('wise_funding_purchase_account'))
            safe = funded
        if (leg is not None and leg.price is not None and leg.account == source and leg.units == cash
                and cash.number < 0 and (item.get('counter_account') or '').startswith('Expenses:')
                and not {'transfer', 'reversal', 'refund', 'repayment', 'borrow', 'external-purpose'}.intersection(txn.tags or ())
                and not (txn.meta or {}).get('manual_source_link')
                and (txn.meta or {}).get('merged_round') != 'transfer'
                and not _has_refund_evidence(item, txn)):
            base = getattr(leg.price, 'currency', None)
            if base and _durable_actual_rate(txn, leg, item['counter_account'], base) is not None:
                priced_currency = base
    from core.domain.merchant_rules import cash_direction
    return {"source_account": source, "source_role": role,
            "direction": cash_direction(cash.number),
            "currency": cash.currency, "amount": str(cash.number.copy_abs()), "safe_counter": safe,
            **({"_separate_fee": True} if separate_fee else {}),
            **({"_priced_purchase_currency": priced_currency} if priced_currency else {}),
            **({'_funded':True} if funded else {})}


def _has_refund_evidence(item, txn):
    labels = [item.get(k) for k in ("type", "transaction_type")]
    tags = item.get("tags") or ()
    labels.extend(tags if isinstance(tags, (list, tuple, set, frozenset)) else [tags])
    summary = [item.get("narration")]
    if txn is not None:
        meta = txn.meta or {}
        labels.extend((meta.get("type"), meta.get("transaction_type")))
        tags = txn.tags or ()
        labels.extend(tags if isinstance(tags, (list, tuple, set, frozenset)) else [tags])
        summary.append(txn.narration)
    markers = {"refund", "refunded", "reversal", "reversed"}
    for value in labels:
        words = re.findall(r"[a-z]+|退款|冲正", str(value or "").casefold())
        if markers.intersection(words) or {"退款", "冲正"}.intersection(words):
            return True
    text = " ".join(str(v or "") for v in summary).casefold()
    if "退款" in text or "冲正" in text:
        return True
    return bool(re.search(r"(?<![a-z0-9])(?:refund(?:ed)?|reversal|reversed)(?![a-z0-9])", text))


def category_sides(item, txn=None, rows=None):
    """Category roots allowed for this card's direction, with explicit refund evidence."""
    c = context(item, txn)
    try:
        _category_source(c, "category", rows, allow_separate_fee=True, allow_priced_purchase=True)
    except DecisionError:
        return []
    refund = _has_refund_evidence(item, txn)
    if c["source_role"] == "liability":
        if c["direction"] == "out":
            return ["exp"]
        return ["exp"] if c["direction"] == "in" and refund else []
    if c["source_role"] != "asset":
        return []
    if c["direction"] == "out":
        return ["exp"]
    if c["direction"] != "in":
        return []
    return ["inc", "exp"] if refund else ["inc"]


def _validate_category(account, item, rows, txn, field="account"):
    c = context(item, txn)
    _category_source(c, field, rows, allow_separate_fee=True, allow_priced_purchase=True)
    return _category_target(account, rows, txn, field, c, category_sides(item, txn, rows))


def _category_target(account, rows, txn, field, c, sides):
    if ((c.get("_separate_fee") and account == BANK_FEE_ACCOUNT)
            or (c.get('_funded') and account == (txn.meta or {}).get('wise_funding_fee_account'))):
        raise DecisionError('消费类别不能与已单列的手续费科目合并，请选择其他费用类别',
                            field, 'unsupported_action')
    root_to_side = {"Income": "inc", "Expenses": "exp"}
    root = account.split(":", 1)[0] if isinstance(account, str) else ""
    side = root_to_side.get(root)
    if not side or side not in sides:
        raise DecisionError("此笔方向不允许选择该收入或费用类别", field, "wrong_direction")
    if rows is not None:
        target = rows.get(account)
        if (not target or not target["available"] or target["root"] != root
                or target.get("structural") or target.get("technical")):
            raise DecisionError("请选择可用的收入或费用类别", field, "unavailable_target")
        if target.get("currencies"):
            if c.get("_funded"):
                from core.domain.wise_funding_facts import number, purchase_evidence
                if any(r["currency"] not in target["currencies"] for r in purchase_evidence(txn)["rows"]
                       if number(r["purchase_component"]) > 0):
                    raise DecisionError("此类别不能承载全部消费本金币种", field, "currency_mismatch")
            elif (c.get("_priced_purchase_currency") or c["currency"]) not in target["currencies"]:
                raise DecisionError("此类别不接受本笔原币", field, "currency_mismatch")
    return side


def counter_account_leaf(row, *, preserve_alias=False):
    ""
    return (row["available"] and ordinary_counter_leaf(row)
            and (preserve_alias or not row.get("counter_primary")))


def counter_alias_targets(decision, rows):
    ""
    decision = decision or {}
    for key, subkey in (("account", None), ("transfer_account", None),
                        ("repayment", "liability_account"), ("borrowing", "liability_account")):
        value = decision.get(key)
        if subkey:
            value = value.get(subkey) if isinstance(value, dict) else None
        if isinstance(value, str) and (rows.get(value.strip()) or {}).get("counter_primary"):
            yield (f"{key}.{subkey}" if subkey else key), value.strip()


def _guard_counter_alias(item, rows, txn):
    if rows is None:
        return
    requested = dict(counter_alias_targets(item.get("decision"), rows))
    if not requested:
        return
    from core.contracts.queue_identity import base_id, txn_id

    gid = item.get("id")
    saved = getattr(rows, "saved_counter_item", lambda gid: None)(gid) if gid else None
    if saved and txn is not None and not (item.get("identity_recheck") or saved.get("identity_recheck")):
        retained = (txn.meta or {}).get("source_entry_id")
        if ((retained == gid if retained else txn_id(txn) == base_id(gid))
                and (not saved.get("account") or saved["account"] == item_of(txn)["account"])):
            previous = dict(counter_alias_targets(saved.get("decision"), rows))
            if requested == previous:
                return
    field = next(iter(requested))
    raise DecisionError("这是历史往来科目，只能保留在原记录中。请选择当前往来对象。", field, "unavailable_target")


def _counter_source(item, c, rows, txn):
    # Reassign the identified business postings, leaving the funding instrument
    # and any separately evidenced fee untouched. Transfers change different legs.
    _category_source(c, "account", rows, allow_separate_fee=True, allow_priced_purchase=True)
    if c["source_role"] == "asset":
        _cash_source(c, rows, "account")
        if c.get("_funded"):
            for posting in txn.postings:
                if posting.account == c["source_account"] and posting.units.currency != c["currency"]:
                    _cash_source({**c, "currency": posting.units.currency}, rows, "account")
    elif rows is None or not rows[c["source_account"]].get("source_owned"):
        raise DecisionError("只有已登记的付款工具可以改记消费往来", "account", "unsupported_source")
    elif c["direction"] != "out" and not _has_refund_evidence(item, txn):
        raise DecisionError("负债户只有实际消费或有原件依据的消费退回可改记往来", "account", "unsupported_source")
    else:
        declared = rows[c["source_account"]].get("currencies")
        if declared and c["currency"] not in declared:
            raise DecisionError("此付款账户不接受本笔原币", "account", "currency_mismatch")
    source_counter = item.get("counter_account") or ""
    if (not source_counter.startswith(("Income:", "Expenses:"))
            and not (item.get("reason") == "durable-confirm"
                     and source_counter == review_decisions._DURABLE_COST)):
        raise DecisionError("这笔原始分录的对方科目不能改为个人往来", "account", "unsupported_source")
    if ({"transfer", "reversal", "repayment", "borrow", "external-purpose"}.intersection(txn.tags or ())
            or (txn.meta or {}).get("manual_source_link")):
        raise DecisionError("这笔已与其他资金记录关联，不能直接改对方科目", "account", "unsupported_source")


def _counter_target(account, rows, txn):
    if rows is None:
        return
    target = rows.get(account)
    if target is not None and not target["available"]:
        detail = ("此科目已销户，请选择仍可用的科目" if target.get("closed")
                  else "此科目已停用或删除，请选择仍可用的科目")
        raise DecisionError(detail, "account", "unavailable_target")
    if not target or not counter_account_leaf(target, preserve_alias=True):
        raise DecisionError("请选择可用的普通应收款或个人应付款明细科目", "account", "unavailable_target")
    if target.get("date") and target["date"] > str(txn.date):
        raise DecisionError("此科目在本笔凭证日期尚未启用", "account", "unavailable_target")



def item_of(txn):
    from core.matching_facts import cash_leg
    leg = cash_leg(txn)
    other = [p for p in txn.postings if p is not leg]
    from core.domain.wise_funding_facts import projection
    fee_components = bank_fee_components(txn)
    counter=(txn.meta.get('wise_funding_purchase_account') if projection(txn)
             else fee_components[1].account if fee_components
             else other[0].account if len(other)==1 else '')
    return {"account": leg.account if leg else "", "amount": str(leg.units) if leg else "",
            "counter_account": counter}


def _source(c, field, rows):
    if (not c["source_account"] or c["source_role"] != "asset"
            or c["direction"] not in ("out", "in") or not c["safe_counter"] or c.get('_funded')):
        raise DecisionError("缺少可安全替换的原始资金事实，复杂／计价分录请保持原结构", field, "unsupported_source")
    if rows is not None:
        r = rows.get(c["source_account"])
        if not r or not r["available"] or r["structural"] or r["technical"]:
            raise DecisionError("本笔来源不是可用的资产账户", field, "unsupported_source")


def _card_payment_source(c, txn, rows):
    """An explicit funding choice for an unclassified credit on a card statement."""
    if (not statement_card_credit(txn) or not c["safe_counter"] or c["direction"] != "in"
            or {"refund", "reversal", "transfer", "merged"}.intersection(txn.tags or ())
            or (txn.meta or {}).get("wallet_source_account_id")
            or (txn.meta or {}).get("manual_source_link")):
        return False
    card = (rows or {}).get(c["source_account"]) or {}
    return (credit_card(card) and card.get("available") and not card.get("structural")
            and not card.get("technical") and c["currency"] in card.get("currencies", ())
            and (not card.get("date") or card["date"] <= str(txn.date)))


def _category_source(c, field, rows, *, allow_separate_fee=False, allow_priced_purchase=False):
    if (not c["source_account"] or c["source_role"] not in ("asset", "liability")
            or c["direction"] not in ("out", "in")
            or not (c["safe_counter"] or (allow_separate_fee and c.get("_separate_fee"))
                    or (allow_priced_purchase and c.get("_priced_purchase_currency")))):
        raise DecisionError("缺少可唯一替换的原始对方分录", field, "unsupported_source")
    if rows is not None:
        r = rows.get(c["source_account"])
        if (not r or not r["available"] or r["structural"] or r["technical"]
                or r["role"] != c["source_role"]):
            raise DecisionError("本笔来源不是可用的资产或负债账户", field, "unsupported_source")
    if c["source_role"] == "asset" and ((allow_separate_fee and c.get("_separate_fee"))
                                       or (allow_priced_purchase and c.get("_priced_purchase_currency"))):
        _cash_source(c, rows, field)


def _target(account, role, c, rows, field, interest=False):
    if not isinstance(account, str) or not account.strip():
        raise DecisionError("请选择记入的账户或类别", field)
    account = account.strip()
    expected = {"asset": "Assets:", "liability": "Liabilities:", "expense": "Expenses:"}[role]
    if not account.startswith(expected):
        raise DecisionError("此处账户的资产、负债或费用角色不合适", field, "wrong_role")
    if role == "asset" and account == c["source_account"]:
        raise DecisionError("对方账户不能就是本笔资金所在账户", field, "self_transfer")
    if rows is not None:
        r = rows.get(account)
        if not r or not r["available"] or r["structural"] or r["technical"]:
            raise DecisionError("此账户已停用、删除，或仅供汇总／计量，不能作为目标", field, "unavailable_target")
        if role == "asset" and r.get("transfer_currencies", []) == []:
            raise DecisionError("目标不是可转账的现金科目", field, "non_cash_target")
        if c["currency"] and r.get("currencies") and c["currency"] not in r["currencies"]:
            raise DecisionError("此目标不接受本笔原币，不能在确认时猜测换汇金额", field, "currency_mismatch")
        if role == "asset":
            transfer_currencies = r.get("transfer_currencies", [])
            if (transfer_currencies is not None and c["currency"]
                    and c["currency"] not in transfer_currencies):
                raise DecisionError("此现金目标不接受本笔币种", field, "currency_mismatch")
        if interest and r.get("cn_l1") != "金融与投资费用":
            raise DecisionError("利息请选择金融与投资费用下的类别", field, "wrong_interest_category")
    return account


def _cash_source(c, rows, field):
    if rows is None:
        return
    r = rows.get(c["source_account"])
    if not r:
        raise DecisionError("本笔来源不是可用的现金科目", field, "unsupported_source")
    currencies = r.get("transfer_currencies", [])
    if currencies == []:
        raise DecisionError("本笔来源不是可转账的现金科目", field, "non_cash_source")
    if c["currency"] and currencies is not None and c["currency"] not in currencies:
        raise DecisionError("本笔来源不支持该现金币种", field, "currency_mismatch")
    if c["currency"] and r.get("currencies") and c["currency"] not in r["currencies"]:
        raise DecisionError("本笔来源不接受原币", field, "currency_mismatch")


def _decimal(value, field):
    if not isinstance(value, str):
        raise DecisionError("金额请使用十进制字符串", field, "invalid_amount")
    try:
        d = Decimal(value.strip())
    except (InvalidOperation, ValueError):
        raise DecisionError("请输入有效金额", field, "invalid_amount") from None
    if not d.is_finite() or d < 0:
        raise DecisionError("金额必须是非负有限数", field, "invalid_amount")
    return d


def repayment(item, value, rows=None, txn=None):
    c = context(item, txn)
    _source(c, "repayment", rows)
    _cash_source(c, rows, "repayment")
    if c["source_role"] != "asset" or c["direction"] != "out":
        raise DecisionError("还款须从本笔资产支出中分配", "repayment", "wrong_direction")
    if not isinstance(value, dict):
        raise DecisionError("请提供完整的还款选择", "repayment")
    allowed = {"mode", "liability_account", "interest_account", "principal", "interest", "card_entry_id"}
    if set(value) - allowed:
        raise DecisionError("还款选择含不支持的项目", "repayment")
    mode = value.get("mode")
    if mode not in ("principal", "interest", "mixed"):
        raise DecisionError("请选择还本金、付利息或本息合并", "repayment.mode")
    liability = _target(value.get("liability_account"), "liability", c, rows, "repayment.liability_account")
    total = Decimal(c["amount"])
    if mode == "mixed":
        principal = _decimal(value.get("principal"), "repayment.principal")
        interest = _decimal(value.get("interest"), "repayment.interest")
        if principal <= 0 or interest <= 0:
            raise DecisionError("本息合并的本金和利息都应大于零", "repayment", "invalid_amount")
    else:
        principal, interest = (total, Decimal("0")) if mode == "principal" else (Decimal("0"), total)
        for key, want in (("principal", principal), ("interest", interest)):
            if key in value and _decimal(value[key], "repayment." + key) != want:
                raise DecisionError("单独还本金或付利息须使用原支出全额", "repayment." + key, "amount_mismatch")
    if Fraction(principal) + Fraction(interest) != Fraction(total):
        raise DecisionError("本金与利息合计必须等于原支出，银行金额不会被改动", "repayment", "amount_mismatch")
    interest_account = ""
    if interest:
        interest_account = _target(value.get("interest_account"), "expense", c, rows,
                                   "repayment.interest_account", interest=True)
    elif value.get("interest_account"):
        raise DecisionError("只还本金时无需选择利息类别", "repayment.interest_account")
    matched = value.get("card_entry_id")
    if "card_entry_id" in value and (not isinstance(matched, str) or not re.fullmatch("[a-f0-9]{64}", matched)
            or not principal or not credit_card((rows or {}).get(liability) or {})):
        raise DecisionError("请重新核对还款对应的信用卡流水。", "repayment.card_entry_id", "card_entry_invalid")
    return {"mode": mode, "liability_account": liability, "principal": str(principal),
            "interest": str(interest), "interest_account": interest_account,
            **({"card_entry_id": matched} if matched else {})}


def external_purpose(item, value, rows=None, txn=None):
    c = context(item, txn)
    _source(c, "external_purpose", rows)
    _cash_source(c, rows, "external_purpose")
    if c["source_role"] != "asset" or c["direction"] != "out":
        raise DecisionError("按外部账户最终用途记账只适用于本笔资产支出", "external_purpose", "wrong_direction")
    if not isinstance(value, dict) or set(value) - {"account", "note"}:
        raise DecisionError("请提供费用类别与用途说明", "external_purpose")
    target = _target(value.get("account"), "expense", c, rows, "external_purpose.account")
    note = str(value.get("note") or "").strip()
    if not note:
        raise DecisionError("请说明不维护对方账户时采用的最终用途", "external_purpose.note")
    return {"account": target, "note": note}


def refund(item, value, rows=None, txn=None):
    c = context(item, txn)
    _category_source(c, "refund", rows)
    if c["direction"] != "in":
        raise DecisionError("退款须为本笔资金流入", "refund", "wrong_direction")
    if not isinstance(value, dict) or set(value) - {"account", "note", "original"}:
        raise DecisionError("请提供费用类别与退款说明", "refund")
    resolved = None
    if "original" in value:
        resolved = resolve_refund(item, value["original"], rows, txn)
        if value.get("account") and value["account"] != resolved["account"]:
            raise DecisionError("退款类别须与所选原支出的有效费用类别一致", "refund.account", "category_mismatch")
    account = _target(resolved["account"] if resolved else value.get("account"), "expense", c, rows, "refund.account")
    if account == "Expenses:Uncategorized":
        raise DecisionError("请选择具体费用类别", "refund.account", "unavailable_target")
    note = value.get("note")
    note = note.strip() if isinstance(note, str) else ""
    if not note:
        raise DecisionError("请填写退款说明", "refund.note")
    result = {"account": account, "note": note}
    if resolved:
        result["original"] = resolved["original"]
    return result


def resolve_refund(item, original, rows, txn=None):
    if not isinstance(rows, Catalog) or rows.find_original is None:
        raise DecisionError("退款关联缺少显式账本上下文", "refund.original", "unsupported_source")
    key = None
    cache = rows.refund_results
    if (isinstance(original, dict) and set(original) == {"month", "entry_id", "basis_revision"}
            and all(isinstance(original.get(k), str) for k in ("month", "entry_id", "basis_revision"))):
        key = (item.get("id"), original["month"], original["entry_id"], original["basis_revision"])
    if cache is not None and key is not None and key in cache:
        cached = cache[key]
        if isinstance(cached, DecisionError):
            raise cached
        return cached
    try:
        result = rows.find_original(item, original, txn)
    except DecisionError as error:
        if cache is not None and key is not None:
            cache[key] = error
        raise
    if cache is not None and key is not None:
        cache[key] = result
    return result


def rule_learning_target(item):
    """The effective category, shared by capabilities, saving and replay."""
    d = item.get("decision") or {}
    if d.get("durable") is True or any(d.get(k) for k in
            ("transfer_account", "repayment", "external_purpose", "refund", "borrowing", "prepaid")):
        return None
    account = d.get("account") or ("Expenses:Shopping" if d.get("durable") is False
                                  else item.get("counter_account"))
    return account if str(account or "").startswith(("Income:", "Expenses:")) else None


def warnings(item, txn=None, override=None):
    from core.domain import merchant_rules as R
    d = item.get("decision") or {}
    keywords = list(d.get("add_rule") or [])
    keywords.extend((override or {}).get("add_rule") or [])
    keywords.append((item.get("rule_classification") or {}).get("keyword") or "")
    text = " ".join(str(v or "") for v in
                    (item.get("narration"), getattr(txn, "narration", ""),
                     (getattr(txn, "meta", None) or {}).get("display_narration")))
    payee = getattr(txn, "payee", None) or item.get("payee") or ""
    generic = (any(R.generic_refund_keyword(k) for k in keywords)
               or R.generic_refund_keyword(text + " " + payee))
    result = ([{"code": "generic_refund_rule", "detail": R.GENERIC_REFUND_DETAIL}]
              if generic or item.get("generic_refund_rule") else [])
    if item.get("unverified_rule_direction"):
        result.append({"code": "rule_direction_conflict",
                       "detail": "现有类别保留；同名规则不能证明原分类来源，请重新识别核对，跨方向规则不会传播。"})
    target = (override or {}).get("account") or rule_learning_target(item)
    if (target and (d.get("add_rule") or (override or {}).get("add_rule"))
            and not R.direction_allows({"account": target}, context(item, txn)["direction"])):
        result.append({"code": "rule_direction_conflict",
                       "detail": "原人工分类保留；该商户规则与资金方向不符，不会学习或传播。"})
    return result


def description_group_basis(txn):
    if txn is None or (txn.meta or {}).get("wallet_match") != "group_equivalent":
        return None
    import json
    meta = txn.meta or {}
    try:
        group = json.loads(meta.get("enrich_group") or "null")
        if (not isinstance(group, dict) or group.get("id") != meta.get("enrich_group_id")
                or group.get("assignment") != "stable_display" or group.get("unique") is not False):
            return None
        bank_id = meta.get("enrich_group_bank_member_id")
        wallet_id = group.get("selected_wallet_member_id")
        if (not any(m.get("member_id") == bank_id for m in group.get("bank_members") or [])
                or not any(m.get("member_id") == wallet_id for m in group.get("wallet_members") or [])):
            return None
        return {"id": group["id"], "bank_member_id": bank_id, "selected_wallet_member_id": wallet_id}
    except (ValueError, TypeError):
        return None


def guard_description_group(item, txn, override=None):
    if statement_card_credit(txn) and any((override or {}).get(key) for key in ("account", "transfer_account", "add_rule")):
        raise DecisionError("请在信用卡原流水上确认退款或还款来源。", "decision", "card_credit_review")
    for basis in (item.get("description_group_basis"), (override or {}).get("description_group_basis")):
        if basis is not None and basis != description_group_basis(txn):
            raise DecisionError("整组来源或商户展示分配已变化，请核对完整来源后重新确认", "description_group_basis", "group_source_stale")


def saved_original(item, rows, txn=None):
    value = (item.get("decision") or {}).get("refund") or {}
    if not isinstance(value, dict) or "original" not in value:
        return None
    original = value["original"]
    try:
        result = resolve_refund(item, original, rows, txn)
    except DecisionError as exc:
        snapshot = item.get("refund_original_snapshot") or {}
        return {"original": original,
                "summary": snapshot.get("summary") if snapshot.get("original") == original else None,
                "valid": False, "issue": {"code": exc.code, "detail": str(exc)}}
    return {"original": original, "summary": result["summary"], "valid": True, "issue": None}


def borrowing(item, value, rows=None, txn=None):
    c = context(item, txn)
    _source(c, "borrowing", rows)
    _cash_source(c, rows, "borrowing")
    if c["direction"] != "in":
        raise DecisionError("借款须为本笔现金流入", "borrowing", "wrong_direction")
    if not isinstance(value, dict) or set(value) - {"liability_account", "note"}:
        raise DecisionError("请提供负债科目与借款说明", "borrowing")
    liability = _target(value.get("liability_account"), "liability", c, rows,
                        "borrowing.liability_account")
    note = value.get("note")
    note = note.strip() if isinstance(note, str) else ""
    if not note:
        raise DecisionError("请填写借款说明", "borrowing.note")
    return {"liability_account": liability, "note": note}


def purchase_facts(item, rows, txn, account, base, *, field, legacy_counter=None):
    """Extract the service or equipment principal from the same funding evidence."""
    from core.matching_facts import cash_leg

    counter = item.get("counter_account") or ""
    tags, meta = txn.tags or (), txn.meta or {}
    excluded_tags = {"transfer", "reversal", "refund", "repayment", "borrow", "external-purpose"}
    if (not (counter.startswith("Expenses:") or (legacy_counter and counter == legacy_counter))
            or excluded_tags.intersection(tags) or (not legacy_counter and "durable" in tags)
            or meta.get("merged_round") == "transfer" or meta.get("reversal_pair")
            or _has_refund_evidence(item, txn)):
        raise DecisionError("只有普通购置支出，且原始支付依据明确时，才可以选择此用途", field, "unsupported_action")
    c = context(item, txn)
    cash = cash_leg(txn)
    actual_rate = _durable_actual_rate(txn, cash, counter, base)
    if actual_rate is not None and cash.account == c["source_account"] and str(cash.units) == item.get("amount"):
        c["safe_counter"] = True
    _category_source(c, field, rows, allow_separate_fee=True)
    if c["direction"] != "out":
        raise DecisionError("只有可核实的购置支出可以选择此用途", field, "unsupported_action")
    from core.domain import wise_funding_facts
    funding = wise_funding_facts.purchase_evidence(txn) if c.get("_funded") else None
    cash_currencies = funding['currencies'] if funding else (cash.units.currency,)
    source = rows.get(cash.account) if rows is not None else None
    for cash_currency in cash_currencies:
        if c["source_role"] == "asset":
            _cash_source({**c, "currency": cash_currency}, rows, field)
        if source and source.get("currencies") and cash_currency not in source["currencies"]:
            raise DecisionError("资金账户不接受本笔原币", field, "currency_mismatch")
    purchase = bank_fee_components(txn)
    original = purchase[1].units.number if purchase else abs(cash.units.number)
    original_ccy = cash.units.currency
    facts = {"account": account, "currency": base, "original_amount": original,
             "original_ccy": original_ccy, "source_rate": actual_rate}
    if funding:
        parts = {row['currency']: wise_funding_facts.number(row['purchase_component']) for row in funding['rows']
                 if wise_funding_facts.number(row['purchase_component']) > 0}
        original = wise_funding_facts.number(funding['merchant']['amount'])
        original_ccy = funding['merchant']['currency']
        source_costs = wise_funding_facts.base_consideration(txn, funding, base)
        if original_ccy == base and (set(parts) - {base} != set(source_costs)
                                     or parts.get(base, Decimal(0)) + sum(source_costs.values()) != original):
            raise DecisionError("本位币实付总价与各出资本金的分配尚不能核对，请补原始付款明细", field,
                                "unproven_consideration")
        facts.update(original_amount=original, original_ccy=original_ccy, principal_parts=parts,
                     source_costs=source_costs)
    return facts


def durable_eligibility(item, rows, txn):
    """Validate the purchase facts and policy independently of market pricing."""
    from core.domain import accounting_policy as policy

    field = "durable"
    reason = item.get("reason")
    hinted = reason == "durable-confirm"
    get_policy = getattr(rows, "durable_policy", None)
    if txn is None or (not hinted and (reason not in ("confirm", "uncategorized") or get_policy is None)):
        raise DecisionError("缺少可确认的原始购置记录", field, "unsupported_action")
    month = str(txn.date)[:7]
    effective = get_policy(month) if get_policy is not None else {}
    account = policy.cost_account(effective)
    base = policy.functional_currency(effective)
    facts = purchase_facts(item, rows, txn, account, base, field=field,
                           legacy_counter=account if hinted else None)
    start = getattr(rows, "durable_start", None) or policy.setting(effective, "fx.first_month")
    if not hinted and start and month < start:
        raise DecisionError("开账前购置须按期初固定资产登记", field, "before_opening")
    if policy.treatment(effective) != "capitalize":
        raise DecisionError("本期会计政策将购置计入当期费用", field, "capitalization_disabled")
    if not hinted:
        original, original_ccy = facts["original_amount"], facts["original_ccy"]
        parts = facts.get("principal_parts")
        thresholds = policy.capitalize_min(effective)
        threshold = thresholds.get(original_ccy)
        if threshold is None and parts and len(parts) == 1:
            principal_currency, principal_amount = next(iter(parts.items()))
            if principal_currency in thresholds:
                original_ccy, original = principal_currency, principal_amount
                threshold = thresholds[principal_currency]
        if threshold is None:
            if base not in thresholds:
                raise DecisionError(f"本期政策未设置适用的购置金额门槛", field, "capitalization_threshold")
            facts["minimum_base"] = thresholds[base]
        elif original < threshold:
            raise DecisionError(f"低于本期资本化门槛 {threshold} {original_ccy}", field, "capitalization_threshold")
    target = rows.get(account) if rows is not None else None
    if (not target or not target["available"] or target["role"] != "asset" or target["structural"]
            or target.get("cn_l1") != "固定资产" or account == item.get("account")
            or (target.get("date") and str(txn.date) < target["date"])):
        raise DecisionError("本期没有可用的固定资产原值科目", field, "unavailable_target")
    if target.get("currencies") and base not in target["currencies"]:
        raise DecisionError("固定资产原值科目不接受本位币", field, "currency_mismatch")
    return facts


def durable_purchase(item, rows, txn):
    """Resolve the same reliable cost for preview and posting."""
    from core.domain import durable_fx

    facts = durable_eligibility(item, rows, txn)
    decision = item.get("decision") or {}
    lookup = getattr(rows, "durable_rate", lambda *args: None)
    basis = durable_fx.acquisition_cost(facts, decision, txn.date,
                                        lambda request: lookup(item, facts, txn, request))
    if basis is None:
        requests = durable_fx.quote_requests(facts, decision, txn.date)
        first = requests[0]
        label = "交易日" if first.basis == durable_fx.TRANSACTION_DATE else "月末"
        currencies = "、".join(req.currency for req in requests)
        raise DecisionError(
            f"缺少 {first.requested_on} 的 {currencies} 兑 {first.base} {label}汇率。"
            "可保存固定资产决定，正式结账时会自动重试。",
            "durable", "missing_rate")
    minimum = facts.get("minimum_base")
    if minimum is not None and basis["cost"] < minimum:
        raise DecisionError(f"已核实的购置成本低于本期资本化门槛 {minimum} {basis['currency']}",
                            "durable", "capitalization_threshold")
    return basis


def prepaid_eligibility(item, rows, txn):
    from core.domain import accounting_policy as policy, prepayments
    from core.domain.account_vocabulary import PREPAYMENT_CN_L1

    get_policy = getattr(rows, "durable_policy", None)
    if txn is None or get_policy is None:
        raise DecisionError("缺少可核实的服务付款。", "prepaid", "unsupported_action")
    effective = get_policy(txn.date.strftime("%Y-%m"))
    base = policy.functional_currency(effective)
    source = rows.get(item.get("account")) or {}
    if source.get("role") == "liability" and not source.get("source_owned"):
        raise DecisionError("请选择实际付款工具的账单记录。", "prepaid", "unsupported_source")
    target = rows.get(prepayments.ACCOUNT)
    if target and (not target["available"] or target["structural"] or target["technical"]
                   or target.get("source_owned") or target["cn_l1"] != PREPAYMENT_CN_L1
                   or target.get("date", "") > str(txn.date)
                   or target["currencies"] and base not in target["currencies"]):
        raise DecisionError("预付账款明细与账本登记冲突，请先核对科目。", "prepaid", "unavailable_target")
    return purchase_facts(item, rows, txn, prepayments.ACCOUNT, base, field="prepaid",
                          legacy_counter=policy.cost_account(effective) if item.get("reason") == "durable-confirm" else None)


def prepaid_terms(item, rows, txn, facts):
    from core.contracts.period import month_last_day
    from core.domain import prepayments

    try:
        terms = prepayments.terms(item["decision"]["prepaid"], txn.date)
    except ValueError as exc:
        raise DecisionError(str(exc), "prepaid", "invalid_terms") from exc
    target = _target(terms["expense_account"], "expense", {"currency": facts["currency"]},
                     rows, "prepaid.expense_account")
    if rows[target]["cn_l1"] == "折旧费用" or rows[target].get("date", "") > str(
            month_last_day(terms["start_month"])):
        raise DecisionError("请选择摊销开始时可用的普通费用科目。", "prepaid.expense_account", "unavailable_target")
    return terms


def prepaid_purchase(item, rows, txn):
    from core.domain import durable_fx

    facts = prepaid_eligibility(item, rows, txn)
    terms = prepaid_terms(item, rows, txn, facts)
    lookup = getattr(rows, "durable_rate", lambda *args: None)
    decision = item["decision"]
    basis = durable_fx.acquisition_cost(facts, decision, txn.date,
                                        lambda request: lookup(item, facts, txn, request))
    if basis is None:
        missing = durable_fx.quote_requests(facts, decision, txn.date)
        raise DecisionError(f"缺少 {txn.date} 的{'、'.join(req.currency for req in missing)}正式汇率。"
                            "用途可先保存，入账时会重试。", "prepaid", "missing_rate")
    return basis, terms


def _durable_actual_rate(txn, cash, counter, base):
    """Accept an existing, exactly balanced and explicitly priced purchase."""
    rate = getattr(getattr(cash, "price", None), "number", None)
    if (cash is None or len(txn.postings) != 2 or cash.cost is not None
            or cash.units.currency == base or not isinstance(rate, Decimal)
            or cash.price.currency != base or not rate.is_finite() or rate <= 0):
        return None
    other = next(p for p in txn.postings if p is not cash)
    if (other.account == counter and other.cost is None and other.price is None
            and getattr(other.units, "currency", None) == base
            and other.units.number == -cash.units.number * rate):
        return rate
    return None


def validate(item, rows=None, *, allow_legacy=True, allow_unpriced_durable=False, txn=None):
    """Validate a complete merged decision. Existing correct liability legs survive."""
    purpose=approved_purpose(item,rows,txn)
    if purpose is not None:
        if not purpose['source_valid']:raise DecisionError(purpose['read_only_reason'],'approved_purpose','approved_purpose_source_changed')
        return 'approved_financial_fact',purpose
    d = item.get("decision") or {}
    if context(item,txn).get('_funded') and any(d.get(k) for k in
            ('transfer_account','repayment','external_purpose','refund','borrowing')):
        raise DecisionError('此付款只能调整可核实的消费本金用途，付款和手续费沿用原记录',
                            'decision','unsupported_action')
    if d:
        guard_description_group(item, txn)
    for key in ("repayment", "external_purpose", "refund", "borrowing", "prepaid"):
        if d.get(key) is not None and (not isinstance(d[key],dict) or not d[key]):
            raise DecisionError("请提供完整的记账性质选择，清除时请使用空值", key, "invalid_decision")
    if d.get("durable") is not None and item.get("reason") != "durable-confirm" and (
            d.get("durable") is False or getattr(rows, "durable_policy", None) is None):
        raise DecisionError("此条目不是耐用品确认，请选择实际记账性质", "durable", "unsupported_action")
    selected = [k for k in ("account", "transfer_account", "repayment", "external_purpose",
                            "refund", "borrowing", "prepaid") if d.get(k)]
    if len(selected) > 1 or (selected and d.get("durable") is True):
        raise DecisionError("同一笔只能选择一种记账性质，请清除之前的选择", selected[-1] if selected else "durable", "conflicting_actions")
    if any(d.get(k) for k in ("transfer_account", "repayment", "external_purpose", "refund", "borrowing")) and d.get("add_rule"):
        raise DecisionError("此记账性质不能自动学习商户分类规则，请清除关键词", "add_rule", "conflicting_actions")
    if d.get("durable") is True:
        if item.get("reason") != "durable-confirm" and d.get("add_rule"):
            raise DecisionError("固定资产登记只适用于本笔购置，请清除商户规则关键词", "add_rule", "conflicting_actions")
        resolve = durable_eligibility if allow_unpriced_durable else durable_purchase
        return "durable", resolve(item, rows, txn)
    if d.get("prepaid"):
        if d.get("add_rule"):
            raise DecisionError("预付服务须逐笔确认，请清除规则关键词。", "add_rule", "conflicting_actions")
        if allow_unpriced_durable:
            facts = prepaid_eligibility(item, rows, txn)
            return "prepaid", prepaid_terms(item, rows, txn, facts)
        return "prepaid", prepaid_purchase(item, rows, txn)[1]
    _guard_counter_alias(item, rows, txn)
    if d.get("account"):
        account = d["account"].strip() if isinstance(d["account"], str) else d["account"]
        if str(account).startswith(("Assets:", "Liabilities:")):
            c = context(item, txn)
            _counter_source(item, c, rows, txn)
            _counter_target(account, rows, txn)
            if d.get("add_rule"):
                raise DecisionError("对方科目只能逐笔指定，请移除商户规则关键词", "add_rule", "conflicting_actions")
        else:
            _validate_category(account, item, rows, txn)
            if d.get("durable") is False:
                _target(account, "expense", context(item, txn), rows, "account")
    elif d.get("durable") is False and not selected:
        # Declining capitalization uses the same expense fallback as apply.
        # It still needs valid original facts, direction and a usable category.
        _validate_category(rule_learning_target(item), item, rows, txn, "durable")
    if d.get("repayment"):
        return "repayment", repayment(item, d["repayment"], rows, txn)
    if d.get("external_purpose"):
        return "external_purpose", external_purpose(item, d["external_purpose"], rows, txn)
    if d.get("refund"):
        return "refund", refund(item, d["refund"], rows, txn)
    if d.get("borrowing"):
        return "borrowing", borrowing(item, d["borrowing"], rows, txn)
    transfer = str(d.get("transfer_account") or "").strip()
    if transfer:
        c = context(item, txn)
        # Self-target has its own stable diagnostic, even before structure checks.
        if transfer == c["source_account"]:
            raise DecisionError("对方账户不能就是本笔资金所在账户", "transfer_account", "self_transfer")
        if _card_payment_source(c, txn, rows):
            _target(transfer, "asset", c, rows, "transfer_account")
            if rows[transfer].get("date") and rows[transfer]["date"] > str(txn.date):
                raise DecisionError("还款账户在该日尚未启用。", "transfer_account", "unavailable_target")
            return "asset_transfer", transfer
        _source(c, "transfer_account", rows)
        if transfer.startswith("Liabilities:"):
            if not allow_legacy:
                raise DecisionError("负债款项请选择独立还款入口", "transfer_account", "use_repayment")
            _target(transfer, "liability", c, rows, "transfer_account")
            return "legacy_liability_transfer", transfer
        _cash_source(c, rows, "transfer_account")
        _target(transfer, "asset", c, rows, "transfer_account")
        return "asset_transfer", transfer
    if d.get("confirmed") is True and not d.get("account") and d.get("durable") is None:
        if not can_confirm(item, rows, txn):
            raise DecisionError("这笔尚未有可维持的记账类别，请先选择怎么记", "confirmed", "unclassified_confirmation")
    return None, None


def can_confirm(item, rows=None, txn=None):
    """Keeping a classification is valid only when an original classification exists."""
    counter = item.get("counter_account") or ""
    if (txn is None or item.get("reason") == "durable-confirm"
            or counter in ("Expenses:Uncategorized", "Income:Uncategorized")
            or not any(p.account == counter for p in txn.postings)):
        return False
    c = context(item, txn)
    from core.matching_facts import cash_leg
    funding = cash_leg(txn)
    if c["direction"] not in ("in", "out") or funding is None:
        return False
    if counter.startswith("Assets:"):
        try:
            _source(c, "counter_account", rows)
            _cash_source(c, rows, "counter_account")
            _target(counter, "asset", c, rows, "counter_account")
        except DecisionError:
            return False
        return (funding.account == c["source_account"]
                and abs(funding.units.number) == Decimal(c["amount"])
                and funding.units.currency == c["currency"])
    try:
        _validate_category(counter, item, rows, txn)
    except DecisionError:
        return False
    return (funding is not None
            and funding.account == c["source_account"]
            and abs(funding.units.number) == Decimal(c["amount"])
            and funding.units.currency == c["currency"])


def guard_override(item, override):
    """A later classification override must not silently undo a new queue nature."""
    d = item.get("decision") or {}
    special = (any(d.get(k) for k in ("repayment", "external_purpose", "refund", "borrowing", "prepaid"))
               or str(d.get("transfer_account") or "").startswith("Liabilities:")
               or str(d.get("account") or "").startswith(("Assets:", "Liabilities:")))
    if special and any((override or {}).get(k) for k in ("account", "transfer_account", "add_rule")):
        raise DecisionError("请先撤销这笔原有的类别或划转改判，再回确认卡选择记账性质", "decision", "conflicting_override")


def issue(item, rows=None, txn=None, override=None):
    purpose=approved_purpose(item,rows,txn)
    if purpose is not None:
        return None if purpose['source_valid'] else {'code':'approved_purpose_source_changed','field':'approved_purpose','detail':purpose['read_only_reason']}
    try:
        guard_description_group(item, txn, override)
        guard_override(item, override)
        d = item.get("decision") or {}
        original_category = item.get("counter_account") or ""
        if (not d.get("account") and d.get("durable") is not True
                and not any(d.get(k) for k in ("transfer_account", "repayment", "external_purpose", "refund", "borrowing", "prepaid"))
                and original_category not in ("Income:Uncategorized", "Expenses:Uncategorized")
                and original_category.startswith(("Income:", "Expenses:"))):
            _validate_category(original_category, item, rows, txn, "counter_account")
        validate(item, rows, txn=txn)
        if pending := item.get("_card_payment_issue"):
            return pending
    except DecisionError as e:
        return {"code": e.code, "field": e.field, "detail": str(e)}
    return None


def _option(r):
    return {k: r[k] for k in ("account", "root", "name", "currencies", "cn_l1")}


def actions(item, rows, txn=None, override=None):
    c = context(item, txn)
    purpose=approved_purpose(item,rows,txn)
    if purpose is not None:
        return {**{k:v for k,v in c.items() if k not in ('safe_counter','_funded','_separate_fee','_priced_purchase_currency')},
                'rule_learning':{'allowed':False,'reason':purpose['read_only_reason']},
                'category_sides':[],'category_accounts':[],'can_create_category':False,'prepaid_accounts':[],
                'can_create_party_liability':False,'can_create_counter_account':False,'counter_accounts':[],'allowed':[],
                **{k:[] for k in ('transfer_accounts','repayment_accounts','interest_accounts','refund_accounts','borrowing_accounts')}}
    warning = warnings(item, txn, override)
    targets = {"transfer_accounts": [], "repayment_accounts": [], "interest_accounts": [],
               "refund_accounts": [], "borrowing_accounts": []}
    category_options = []
    sides = category_sides(item, txn, rows)
    try:
        _counter_source(item, c, rows, txn)
    except DecisionError:
        counter_supported = False
    else:
        counter_supported = True
    counter_options = []
    for r in rows.values():
        if not r["available"] or r["structural"] or r["technical"]:
            continue
        if (r["account"] not in ("Expenses:Uncategorized", "Income:Uncategorized")
                and r.get("category_side") in sides):
            try:
                _category_target(r["account"], rows, txn, "account", c, sides)
            except DecisionError:
                pass
            else:
                category_options.append({**_option(r), "side": r["category_side"]})
        if counter_supported and counter_account_leaf(r):
            try:
                _counter_target(r["account"], rows, txn)
            except DecisionError:
                pass
            else:
                counter_options.append(counter_account_option(r))
        if r.get("counter_primary") or (c["currency"] and r["currencies"] and c["currency"] not in r["currencies"]):
            continue
        if r["role"] == "expense" and r["account"] != "Expenses:Uncategorized":
            try:
                _target(r["account"], "expense", c, rows, "refund.account")
            except DecisionError:
                pass
            else:
                targets["refund_accounts"].append(_option(r))
        elif r["role"] == "liability":
            try:
                _target(r["account"], "liability", c, rows, "borrowing.liability_account")
            except DecisionError:
                pass
            else:
                targets["borrowing_accounts"].append(_option(r))
        if r["role"] == "asset" and r["account"] != c["source_account"]:
            try:
                _target(r["account"], "asset", c, rows, "transfer_account")
            except DecisionError:
                continue
            targets["transfer_accounts"].append(_option(r))
        elif r["role"] == "liability":
            targets["repayment_accounts"].append(_option(r))
        elif r["root"] == "Expenses" and r["cn_l1"] == "金融与投资费用":
            targets["interest_accounts"].append(_option(r))
    for options in targets.values():
        options.sort(key=lambda r: (r["cn_l1"], r["account"]))
    category_options.sort(key=lambda r: (r["cn_l1"], r["account"]))
    counter_options.sort(key=lambda r: (r["name"], r["account"]))
    allowed = ["category"] if sides or counter_supported else []
    prepaid_accounts = []
    prepaid_issue = None
    try:
        prepaid_facts = prepaid_eligibility(item, rows, txn)
    except DecisionError:
        pass
    else:
        prepaid_accounts = [_option(row) for row in rows.values()
                            if row["role"] == "expense" and row["available"]
                            and not (row["structural"] or row["technical"])
                            and row["account"] != "Expenses:Uncategorized" and row["cn_l1"] != "折旧费用"
                            and (not row["currencies"] or prepaid_facts["currency"] in row["currencies"])]
        prepaid_accounts.sort(key=lambda row: (row["cn_l1"], row["name"], row["account"]))
        if prepaid_accounts:
            allowed.append("prepaid")
        if (item.get("decision") or {}).get("prepaid"):
            try:
                prepaid_purchase(item, rows, txn)
            except DecisionError as exc:
                prepaid_issue = {"code": exc.code, "field": exc.field, "detail": str(exc)}
    if can_confirm(item, rows, txn):
        allowed.append("confirm")
    durable_issue = None
    try:
        durable_purchase(item, rows, txn)
    except DecisionError as exc:
        if (exc.code in ("capitalization_disabled", "capitalization_threshold", "missing_rate", "unproven_consideration")
                or item.get("reason") == "durable-confirm"):
            durable_issue = {"code": exc.code, "field": exc.field, "detail": str(exc)}
    else:
        allowed.append("durable")
    if durable_issue and (durable_issue["code"] == "missing_rate" or item.get("reason") == "durable-confirm"):
        # Missing pricing permits intent. A legacy suggestion can always be declined.
        allowed.append("durable")
    try:
        _source(c, "actions", rows)
        _cash_source(c, rows, "actions")
        supported = True
    except DecisionError:
        supported = False
    if supported:
        allowed.append("asset_transfer")
        if c["direction"] == "out":
            allowed += ["repayment", "external_purpose"]
    try:
        _category_source(c, "refund", rows)
        refund_source = True
    except DecisionError:
        refund_source = False
    if refund_source and c["direction"] == "in":
        allowed.append("refund")
    if supported and c["direction"] == "in":
        allowed.append("borrowing")
    if not supported:
        if _card_payment_source(c, txn, rows):
            targets["transfer_accounts"] = [r for r in targets["transfer_accounts"]
                                            if not rows[r["account"]].get("date")
                                            or rows[r["account"]]["date"] <= str(txn.date)]
            if targets["transfer_accounts"]:
                allowed.append("asset_transfer")
        else:
            targets["transfer_accounts"] = []
        targets["repayment_accounts"] = []
        targets["interest_accounts"] = []
    d = item.get("decision") or {}
    special = any(d.get(k) for k in ("transfer_account", "repayment", "external_purpose", "refund", "borrowing", "prepaid")) or d.get("durable") is True
    learning = (bool(sides) and not warning and not special
                and not str(d.get("account") or "").startswith(("Assets:", "Liabilities:")))
    from core.domain import merchant_rules as R
    target = rule_learning_target(item)
    incompatible_rule = target and not R.direction_allows({"account": target}, c["direction"])
    learning = learning and not incompatible_rule
    learning_reason = (warning[0]["detail"] if warning else
                       "商户规则不能跨资金方向；退款费用请逐笔确认或关联原支出" if incompatible_rule else
                       "当前记账性质不支持自动学习商户分类规则" if not learning else None)
    return {**{k:v for k,v in c.items() if k not in ("safe_counter", "_funded", "_separate_fee", "_priced_purchase_currency")},
            "rule_learning": {"allowed": learning, "reason": learning_reason},
            **({"durable_issue": durable_issue} if durable_issue else {}),
            **({"prepaid_issue": prepaid_issue} if prepaid_issue else {}),
            "category_sides": sides,
            "category_accounts": category_options,
            "prepaid_accounts": prepaid_accounts,
            "counter_accounts": counter_options,
            "can_create_counter_account": counter_supported,
            "can_create_category": bool(sides),
            "can_create_party_liability": bool(supported and c["direction"] == "in"),
            "allowed": allowed, **targets}


def _transfer_conflict_detail(conflict, rows):
    def describe(fact):
        account = (rows or {}).get(fact["account"]) or {}
        name = account.get("name") or "账户"
        return f"{fact['date']} {name} {fact['amount']} {fact['currency']}"

    sides = [describe(conflict["current"]), *(describe(fact) for fact in conflict["counterparts"])]
    difference = conflict.get("difference")
    detail = ("，差额 " + difference + " " + conflict["current"]["currency"]) if difference else "，对侧无法唯一对应"
    return "可能相关的账单：" + "；".join(sides) + detail + "。不会自动合并或计算手续费，请核对两笔的实际对方账户。"


def transfer_evidence(item, txn, rows, transactions=(), sources=None, decisions=None):
    """Suggestions require a target already named by the original bank entry."""
    base = {"state":"unselected","counterpart_present":False,"suggested_account":None,"detail":None}
    if pending := item.get("_card_payment_issue"):
        peers = item.get("_card_payment_candidates", [])
        return {**base, "state": "ambiguous" if peers else "user_declared",
                "counterpart_present": bool(peers), "detail": pending["detail"], "candidates": peers}
    if item.get("_transfer_conflict"):
        return {**base, "state": "ambiguous", "counterpart_present": True,
                "detail": _transfer_conflict_detail(item["_transfer_conflict"], rows)}
    if item.get("_reciprocal_transfer"):
        if item["_reciprocal_transfer"].get("card_payment"):
            return {**base, "state": "paired", "counterpart_present": True,
                    "detail": "银行还款本金与信用卡入账已核对，只记一次。"}
        if item["_reciprocal_transfer"].get('bridge_receipt'):
            return {**base, 'state': 'paired', 'counterpart_present': True,
                    'detail': '已明确关联 N26 对侧凭据，原划转只入账一次。'}
        if item["_reciprocal_transfer"].get("statement_target"):
            return {**base, "state": "paired", "counterpart_present": True,
                    "detail": "银行扣款与 Wise 充值已核对，只记一次。"}
        return {**base, "state": "paired", "counterpart_present": True, "detail": "两侧互指且等额，入账只记一次"}
    if txn is not None and (txn.meta or {}).get("merged_round") == "transfer":
        return {**base,"state":"paired","counterpart_present":True}
    declared = (item.get("decision") or {}).get("transfer_account")
    if declared and not issue(item, rows, txn) and str(declared).startswith("Assets:"):
        return {**base,"state":"user_declared","detail":"单边已声明，未取得对侧凭证"}
    if txn is None or review_decisions.has_decision(item.get("decision")):
        return base
    c = context(item, txn)
    target = item.get("counter_account")
    try:
        _source(c, "actions", rows)
        _cash_source(c, rows, "actions")
        _target(target, "asset", c, rows, "transfer_account")
    except DecisionError:
        return base
    from core.matching_facts import cash_leg
    leg = cash_leg(txn)
    sources = sources or {}
    decisions = decisions or {}
    source = sources.get(id(txn))
    if not source:
        return base
    candidates = [other for other in transactions if other is not txn
                  and sources.get(id(other)) and sources[id(other)] != source
                  and not review_decisions.has_decision(decisions.get(id(other)))
                  and len(other.postings) == 2
                  and all(p.cost is None and p.price is None for p in other.postings)
                  and cash_leg(other) is not None and cash_leg(other).account == target
                  and all(p.account in ("Income:Uncategorized", "Expenses:Uncategorized")
                          for p in other.postings if p is not cash_leg(other))
                  and cash_leg(other).units.currency == leg.units.currency
                  and cash_leg(other).units.number == -leg.units.number
                  and abs((other.date-txn.date).days) <= 3]
    if len(candidates) > 1:
        return {**base,"state":"ambiguous","detail":"对侧存在多笔候选，请核对原始凭证"}
    if not candidates:
        return base
    mate = candidates[0]
    reverse = [other for other in transactions if cash_leg(other) is not None
               and cash_leg(other).account == leg.account and cash_leg(other).units == leg.units
               and sources.get(id(other)) and sources[id(other)] != sources[id(mate)]
               and any(p.account == target for p in other.postings if p is not cash_leg(other))
               and abs((other.date-mate.date).days) <= 3]
    if len(reverse) != 1:
        return {**base,"state":"ambiguous","detail":"对侧凭证可对应多笔转账，请核对原始凭证"}
    return {**base,"state":"suggested","suggested_account":target,
            "counterpart_present":True,"detail":"原分录账户与对侧凭证唯一对应，请确认是否为自己账户互转"}


def apply_special(txn, item, rows=None):
    """Replace only the single counter leg. Bank date/units/narration stay exact."""
    from core.journal.core import data
    kind, value = validate(item, rows, txn=txn)
    if kind not in ("repayment", "external_purpose", "refund", "borrowing"):
        return txn
    source = item.get("account")
    counters = [i for i,p in enumerate(txn.postings) if p.account == item.get("counter_account") and p.account != source]
    if len(counters) != 1 or len(txn.postings) != 2:
        raise DecisionError("此组合分录不能用单笔还款或最终用途替换", kind, "unsupported_shape")
    c = context(item, txn); ccy = c["currency"]
    def posting(account, amount):
        return data.Posting(account, data.Amount(Decimal(amount), ccy), None, None, None, None)
    meta = dict(txn.meta or {})
    if kind == "repayment":
        parts = []
        if Decimal(value["principal"]):
            parts.append(posting(value["liability_account"], value["principal"]))
        if Decimal(value["interest"]):
            parts.append(posting(value["interest_account"], value["interest"]))
        meta.update(repayment_mode=value["mode"], repayment_liability=value["liability_account"],
                    repayment_principal=value["principal"], repayment_interest=value["interest"], repayment_currency=ccy)
    elif kind == "external_purpose":
        parts = [posting(value["account"], c["amount"])]
        meta.update(user_purpose=value["note"], purpose_scope="untracked_account")
    elif kind == "refund":
        parts = [posting(value["account"], "-" + c["amount"])]
        meta["user_refund_note"] = value["note"]
        if value.get("original"):
            for key, val in value["original"].items():
                meta["refund_original_" + key] = val
    else:
        parts = [posting(value["liability_account"], "-" + c["amount"])]
        meta.update(borrowing_liability=value["liability_account"], borrowing_note=value["note"])
    result = list(txn.postings)
    result[counters[0]:counters[0]+1] = parts
    tags = set(txn.tags or ()) - {"confirmation-needed", "durable", "transfer"}
    if kind == "refund":
        tags.add("refund")
    return txn._replace(meta=meta, postings=result, tags=frozenset(tags))
