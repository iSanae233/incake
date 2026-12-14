"""Cash feed rows and their ledger-scoped identities, capabilities and annotations."""
from core.domain.accounting_policy import base_of

from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

from core.journal.core.data import Transaction

from core import entry_records as ent, review_inputs
from core.application import month_status, saved_review
from core.application import account_setup as user_setup
from core.domain.account_vocabulary import cn_map
from core.domain.cashflow import cash_accounts, is_cash
from core.number_codec import num
from core.statement_payloads import FIRST_MONTH, cny_of, rates_at

PAGE_SIZE = 50


def classify_feed(counter_accts, cn):
    """feed 分类 chip：由对手科目的中文科目元数据驱动"""
    if not counter_accts:
        return "内部划转", "mut"
    acct = counter_accts[0]
    l1, l2 = cn.get(acct, ("", ""))
    root = acct.split(":")[0]
    if root == "Income":
        return (l2 or l1 or "收入"), "inc"
    if root == "Expenses":
        return (l2 or l1 or "支出"), "exp"
    if root == "Liabilities":
        if "借款" in l1:
            return "还款", "fin"
        return (l2 or l1 or "账款结算"), "mut"
    if root == "Assets":
        return (l1 or "资产变动"), "fin"
    return (l1 or "其他"), "mut"


def _to_cny(amount, ccy, rates):
    """原币金额 → 记账本位币 CNY（2 位）；折不动就 `None`（F-40 ②）。

    判据与乘法**都不在这里**：`report_json.cny_of()` 那一份（Decimal 域，
    「折不动发 null 不发 0」的唯一实现，`GET /api/balances` 的逐币种折算
    用的是同一个函数）。本函数只剩「收口成 2 位」这一层渲染决定——所以
    `rates` 仍然只能是 `rates_at()` 的返回值，也就是 `/api/summary` 每个
    `*_cny` 用的同一张表。
    """
    v = cny_of(amount, ccy, rates)
    return None if v is None else num(v)


def feed_cash_cny(txn,cash_accts,rates,*,owns=None):
    """The existing feed cash-value basis, also usable with period slice rates."""
    if owns is None:
        def owns(p, day):
            return p.account in cash_accts
    cash=[p for p in txn.postings if p.units and owns(p, txn.date)]
    if not cash:return None
    other=[p for p in txn.postings if p.units and not owns(p, txn.date)]
    if not other:
        big=max(cash,key=lambda p:abs(p.units.number))
        return cny_of(abs(big.units.number),big.units.currency,rates)
    net=defaultdict(Decimal)
    for p in cash:net[p.units.currency]+=p.units.number
    converted=[cny_of(v,c,rates) for c,v in net.items() if v]
    return None if any(v is None for v in converted) else sum(converted,Decimal(0))


def build_feed_all(entries, cn, ident=None, closed=(), overrides=None,
                   chan=None, rates=None, names=None, confirmation_groups=None,approved_records=None,approved_source_txns=None,
                   *,first_date=None,transaction_map=None,currencies=(),own_scope=None):
    ""















































    rows = []
    first = first_date if first_date is not None else date.fromisoformat(FIRST_MONTH + "-01")
    cash_accts = cash_accounts(entries) if own_scope is None else own_scope.formal

    def owns(posting, day):
        return is_cash(posting.account, cash_accts) if own_scope is None else own_scope.includes(posting, day)

    from core.transaction_view import designated_counter_account, transaction_kind, SECURITY_KINDS
    securities = {account for account, (l1, _) in cn.items()
                  if account.startswith('Assets:') and l1 == '交易性金融资产'}
    for e in entries:
        if not isinstance(e, Transaction) or e.flag == "P" or e.date < first:
            continue
        cash = [p for p in e.postings if p.units and owns(p, e.date)]
        if not cash:
            continue
        noncash = [p for p in e.postings
                   if p.units and not owns(p, e.date)]
        view_kind = transaction_kind(e, securities=securities, cash_accounts=cash_accts,
                                     currencies=currencies)
        counter = (noncash if view_kind in SECURITY_KINDS
                   else sorted(noncash, key=lambda p: -abs(p.units.number)))
        if not noncash:
            big = max(cash, key=lambda p: abs(p.units.number))
            amount, ccy, kind = abs(big.units.number), big.units.currency, "mut"
            chip = "内部划转"
        else:
            net = defaultdict(Decimal)
            for p in cash:
                net[p.units.currency] += p.units.number
            net = {c: v for c, v in net.items() if v}
            main_ccy = max(net, key=lambda c: abs(net[c])) if net else base_of(rates)
            amount, ccy = net.get(main_ccy, Decimal("0")), main_ccy
            if view_kind in SECURITY_KINDS:
                chip, kind = SECURITY_KINDS[view_kind], 'fin'
            else:
                chip, kind = classify_feed([p.account for p in counter], cn)
        repayment_mode = (e.meta or {}).get("repayment_mode")
        designated_account = designated_counter_account(e)
        if view_kind == "prepaid":
            kind, chip = "fin", "预付服务"
        elif designated_account:
            l1, l2 = cn.get(designated_account, ("", ""))
            kind, chip = "fin", l2 or l1 or chip
        elif (e.meta or {}).get("borrowing_liability"):
            kind,chip="fin","借入／往来"
        elif (e.meta or {}).get("user_refund_note"):
            kind,chip="exp","退回支出"
        elif repayment_mode:
            kind = "exp" if repayment_mode == "interest" else "fin"
            chip = {"principal":"还本金","interest":"付利息","mixed":"本息合并还款"}[repayment_mode]
        elif (e.meta or {}).get("legacy_liability_transfer"):
            kind = "fin"
            directions = {p.units.number < 0 for p in cash if p.units.number}
            chip = ("偿还负债（旧版）" if directions == {True} else
                    "负债资金转入（旧版）" if directions == {False} else "负债资金往来（旧版）")
        account_ids = sorted({p.account for p in cash if p.units.number})
        acct_name = "、".join(cn.get(key, ("", ""))[1] or key for key in account_ids)
        row = {
            "date": e.date.isoformat(), "ym": f"{e.date:%Y-%m}",
            "who": (e.payee or e.narration or chip)[:24],
            "sub": (e.narration if e.payee else "")[:32],
            "payee": e.payee or "", "narration":e.narration or "",
            "channel": e.meta.get("payment_method", ""),
            "channel_id": (chan or {}).get(account_ids[0]) if len(account_ids) == 1 else None,
            "account_ids": account_ids,
            "chip": chip, "kind": kind, "account": acct_name,
            "amt": num(amount), "ccy": ccy,
            "amt_cny": _to_cny(amount, ccy, rates),
            "tags": " ".join(sorted(e.tags)) if e.tags else "",
            **ent.category_facets(e, names),
        }
        converted=feed_cash_cny(e,cash_accts,rates,owns=owns)
        row['amt_cny']=None if converted is None else num(converted)
        from core.transaction_view import descriptive_fields, controls
        row.update(descriptive_fields(e, cash_accounts=cash_accts))
        row.update(controls(e, securities=securities, cash_accounts=cash_accts,
                            currencies=currencies))
        if ident is not None:
            info = ident.get(id(e)) or {"id": None, "source": "other",
                                        "month": row["ym"]}
            ov = (overrides or {}).get(info["month"], {}).get(info["id"] or "")
            fields = ()
            if info["id"]:
                fields = (ent.manual_fields_for(e) if info["source"] == "manual"
                          else ent.bill_fields_for(e))
            row.update(controls(e, info["id"], info["source"], info["month"],
                                (confirmation_groups or {}).get(info["month"], ()),
                                securities=securities, cash_accounts=cash_accts,
                                currencies=currencies))
            row["id"] = info["id"]
            row['voucher_ref']=info.get('voucher_ref')
            row["source"] = info["source"]
            row["version"] = ent.version_of(ent.content_of(e, ov))





            row["editable"] = bool(fields)
            row["editable_fields"] = list(fields)
            row["closed_month"] = info["month"] in (closed or ())
            record=(approved_records or {}).get(info['id'])
            if record is not None:
                from core import approved_financial_facts
                current=(approved_source_txns or {}).get(info['id']) if approved_source_txns is not None else e
                row['approved_purpose']=approved_financial_facts.current_purpose(record,current,names)
                row['note']=ent.effective_note(e,ov)
                row['chip']=row['approved_purpose']['label']
        rows.append(row)
        if transaction_map is not None:transaction_map[id(row)]=e
    rows.sort(key=lambda r: r["date"], reverse=True)
    return rows


def all_feed_rows(root, entries, cn=None, *, rate_cutoff, cached, queries, rates=None,
                  first_date=None, transaction_map=None, ident=None, own_scope=None):
    """Assemble feed facts for one ledger with the specified realtime rate cutoff."""
    if cn is None:
        cn = cn_map(entries)
    root = Path(root)
    # 每行的身份（id / 出身）随账本签名缓存；**能不能改**现算不缓存——
    # 结账只往 reports/ 写 xlsx，不动任何被签名盯着的文件，缓存下来的
    # editable 会在结账之后静默过期（坑 89 同族）。
    if ident is None:
        ident = cached(("entry_ident",), lambda: ent.classify(root, entries, entry_files=queries.entry_files))
    months = {info["month"] for info in ident.values()}
    closed = {m for m in months if month_status.is_closed(root, m, queries=queries)}
    overrides = {m: saved_review.read_overrides(root, m) for m in months}
    chan = user_setup.channel_by_account(root)
    from core.currency_coverage import reporting_currencies
    currencies = reporting_currencies(entries, queries.report_files.policy_files.currencies(root), rate_cutoff)
    if rates is None:
        rates = rates_at(entries, rate_cutoff, cached, currencies)
    from core import approved_financial_facts
    from core.application.extracted_transactions import raw_transactions
    approved=approved_financial_facts.records_for(root, read_approved=queries.correction_facts.approved_document)
    approved_txns={tid:t for m in {r['month'] for r in approved.values()}
                   for tid,t in raw_transactions(root,m,mode_of=queries.report_files.policy_files.matching_mode, source_reads=queries.source_reads).items() if tid in approved}
    rows = build_feed_all(entries, cn, ident, closed, overrides, chan, rates,
                          review_inputs.account_names(root),
                          {m:{it["id"] for it in saved_review.recorded_items(root, m)} for m in months},
                          approved,approved_txns,first_date=first_date,transaction_map=transaction_map,
                          currencies=currencies,own_scope=own_scope)
    from core import voucher_annotations
    annotation_doc=voucher_annotations.load(root, queries=queries)
    if annotation_doc['records']:
        by_locator={info['voucher_ref']['locator']:e for e in entries
                    if (info:=ident.get(id(e))) and info.get('voucher_ref')}
        decorated=[]
        for row in rows:
            updated=(voucher_annotations.apply_to_view(root,row,by_locator[row['voucher_ref']['locator']],
                (overrides or {}).get(row['voucher_ref'].get('source_month') or row['ym'],{}).get(row['id']),document=annotation_doc, queries=queries)
                if row.get('voucher_ref') and row['voucher_ref']['locator'] in by_locator else row)
            if transaction_map is not None and updated is not row:
                # Daily reconciliation follows the exact row object, not its
                # display fields. Transfer the original transaction binding
                # when an annotation creates an owned presentation dictionary.
                transaction_map[id(updated)]=transaction_map.pop(id(row))
            decorated.append(updated)
        rows=decorated
    return rows
