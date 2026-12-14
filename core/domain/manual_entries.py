"""Shape and editing rules for ordinary manual transactions."""
from core.domain import manual_double


KINDS = ("expense", "income", "transfer", manual_double.KIND)

MANUAL_FIELDS = ("kind", "date", "account_id", "sub_account", "amount", "currency", "category",
                 "to_account_id", "to_sub_account", "note", "payee", "prepaid")
ALL_MANUAL_FIELDS = (*MANUAL_FIELDS, "debit", "credit", "settlements", "preview_token")


class EntryError(Exception):
    """请求本身不合法（400）。`field` 指出是哪一项。"""

    def __init__(self, msg, field=None, options=None):
        self.field = field
        self.options = options
        super().__init__(msg)


def original_posting_side(txn, account):
    ""
    if txn is None:
        return None
    sides = {"debit" if p.units.number > 0 else "credit"
             for p in txn.postings if p.account == account and p.units and p.units.number}
    return next(iter(sides)) if len(sides) == 1 else None


def decompose(txn):
    """已落盘的手动分录 → 记账要素。改一笔时按它回填，只覆盖用户改的那几项。"""
    try:
        double = manual_double.record_of(txn)
    except ValueError as exc:
        raise EntryError(str(exc), "kind") from exc
    if double:
        from decimal import Decimal

        value = manual_double.edit_values(txn, double)
        return {**value, "amount": Decimal(value["amount"]), "account": value["debit"]["account"],
                "to_account": value["credit"]["account"], "category": None}
    legs = [p for p in txn.postings if p.units]
    if len(legs) != 2:
        raise EntryError("这一笔不是「一进一出」的简单分录，"
                         "改它请用专业面（直接编辑账本文件）")
    exp = [p for p in legs if p.account.startswith("Expenses:")]
    inc = [p for p in legs if p.account.startswith("Income:")]
    base = {"date": txn.date.isoformat(), "payee": txn.payee or "",
            "note": txn.narration or "",
            "currency": legs[0].units.currency,
            "category": None, "to_account": None}
    from core.domain import prepayments

    try:
        prepaid = prepayments.registration(txn)
    except ValueError as exc:
        raise EntryError(str(exc), field="prepaid") from exc
    if prepaid:
        funding = next(p for p in legs if p.account != prepayments.ACCOUNT)
        if funding.units.number >= 0:
            raise EntryError("预付凭证缺少实际付款腿。", field="prepaid")
        terms = {key: prepaid[key] for key in ("expense_account", "start_month", "months")}
        quote = prepaid.get("quotes", {}).get(funding.units.currency) or {}
        if quote.get("provider") == "manual_document":
            terms["base_amount"] = prepaid["cost"]
        return {**base, "kind":"expense", "account":funding.account, "amount":abs(funding.units.number),
                "currency":funding.units.currency, "category":prepaid["expense_account"], "prepaid":terms}
    selected = (txn.meta or {}).get("user_counter_account")
    if selected and selected in {p.account for p in legs}:
        funding, counter = sorted(legs, key=lambda p: p.account == selected)
        if (funding.account == counter.account or funding.units.currency != counter.units.currency
                or funding.units.number != -counter.units.number):
            raise EntryError("往来记录的资金金额和对方金额不匹配")
        return {**base, "kind": "expense" if funding.units.number < 0 else "income",
                "account": funding.account, "category": selected, "amount": abs(funding.units.number),
                "currency": funding.units.currency}
    if exp:
        other = [p for p in legs if p is not exp[0]][0]
        return {**base, "kind": "expense", "account": other.account,
                "category": exp[0].account, "amount": abs(exp[0].units.number),
                "currency": exp[0].units.currency}
    if inc:
        other = [p for p in legs if p is not inc[0]][0]
        return {**base, "kind": "income", "account": other.account,
                "category": inc[0].account, "amount": abs(inc[0].units.number),
                "currency": inc[0].units.currency}
    src = min(legs, key=lambda p: p.units.number)
    dst = max(legs, key=lambda p: p.units.number)
    return {**base, "kind": "transfer", "account": src.account,
            "to_account": dst.account, "amount": abs(src.units.number),
            "currency": src.units.currency, "note": txn.narration or ""}


def manual_replacement_body(txn, patch):
    """Prepare one complete two-leg business edit, without writing or changing IDs.

    The command/capability layer validates its permitted patch fields first.
    Keeping this preparation shared also lets correction previews use exactly
    the same kind transition as the eventual writer.
    """
    cur=decompose(txn)
    selected = patch.get("kind", cur["kind"])
    if selected == manual_double.KIND:
        shared = {"date", "note", "payee", "amount", "currency"}
        fields = manual_double.FIELDS if cur["kind"] == selected else shared
        body = {key: cur[key] for key in fields if key in cur and key != "preview_token"}
        body.update({key: value for key, value in patch.items() if key in manual_double.FIELDS})
        body["kind"] = selected
        body["amount"] = str(body.get("amount", ""))
        return body
    if cur["kind"] == manual_double.KIND:
        raise EntryError("这笔记录请在复式表单内修改。", "kind")
    body=dict(kind=cur['kind'],date=cur['date'],account_id=cur['account'],
              amount=str(cur['amount']),currency=cur['currency'],note=cur['note'],payee=cur['payee'])
    if cur['kind']=='transfer':body['to_account_id']=cur['to_account']
    else:body['category']=cur['category']
    if cur.get('prepaid'):
        body['prepaid'] = dict(cur['prepaid'])
        if 'prepaid' not in patch and any(k in patch and patch[k] != body.get(k)
                                         for k in ('date', 'currency', 'amount', 'account_id', 'sub_account')):
            body['prepaid'].pop('base_amount', None)
    body.update({k:v for k,v in patch.items() if k!='version'})
    kind=body['kind']
    if kind not in KINDS:raise EntryError('请选择收入、支出或转账。',field='kind')
    changed=kind!=cur['kind']
    if kind=='transfer':
        body.pop('category',None)
        body.pop('prepaid',None)
        if changed and not patch.get('to_account_id'):
            raise EntryError('改为转账时请选择转入账户。',field='to_account_id')
    else:
        body.pop('to_account_id',None);body.pop('to_sub_account',None)
        if kind == 'income':
            body.pop('prepaid',None)
        if changed and not (patch.get('category') or body.get('prepaid')):
            raise EntryError('切换收支种类后，请重新选择适用类别。',field='category')
    return body


def manual_fields(kind):
    """Writer fields for one final kind; options controls the selected-kind UI.

    A manual voucher may change kind, so its capability is the full supported
    union. Do not use the old kind's narrower writer set as permanent authority.
    """
    if kind not in KINDS:raise EntryError('请选择收入、支出或转账。',field='kind')
    if kind == manual_double.KIND:
        return manual_double.FIELDS
    common=("kind", "date", "account_id", "sub_account", "amount", "currency")
    if kind == "transfer":return (*common,"to_account_id","to_sub_account","note","payee")
    return (*common,"category","note","payee", *(("prepaid",) if kind == "expense" else ()))


def manual_patch_fields(txn,patch):
    current=decompose(txn)['kind'];selected=patch.get('kind',current)
    fields=manual_fields(selected)
    # A kind transition may carry stale values from the old form. The shared
    # replacement builder drops those inapplicable keys before validation.
    return ALL_MANUAL_FIELDS if selected!=current else fields


def manual_fields_for(txn):
    """Ordinary manual capability includes every supported kind transition."""
    try:parts=decompose(txn)
    except EntryError:return ()
    if parts["kind"] == manual_double.KIND:
        return manual_double.FIELDS
    return MANUAL_FIELDS
