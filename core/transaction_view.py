"""Shared description evidence for queue and feed; no money or role inference."""
from core.domain.account_vocabulary import designated_counter_account as designated_counter_account


def recorded_cash_components(txn, cash_accounts):
    """Expose existing compound expense cash; never invent unrecorded fees."""
    from decimal import Decimal
    postings = getattr(txn, 'postings', ())
    if not postings or not cash_accounts:
        return {}
    cash, other = {}, {}
    for posting in postings:
        units = posting.units
        if (not getattr(units, 'currency', None) or posting.cost is not None
                or posting.price is not None):
            return {}
        if posting.account in cash_accounts:
            if units.number >= 0:
                return {}
            cash[units.currency] = cash.get(units.currency, Decimal(0)) + units.number
        else:
            if not posting.account.startswith('Expenses:') or units.number < 0:
                return {}
            other[units.currency] = other.get(units.currency, Decimal(0)) + units.number
    if len(cash) < 2 or set(cash) != set(other) or any(-v != other[c] for c,v in cash.items()):
        return {}
    return {'cash_components': [{'currency': c, 'amount': float(v), 'fee': None,
                                'purchase': None} for c,v in sorted(cash.items())],
            'merchant_money': None}


def descriptive_fields(txn, source=None, cash_accounts=None):
    from core.domain.wise_funding_facts import projection as funding_projection
    meta = txn.meta or {}
    enriched = meta.get("enriched_from")
    kind = {"wechat_bill": "wechat_bill", "alipay_bill":"alipay_bill", "wechathk_shot": "wechat_hk_shot"}.get(enriched, "source")
    # payee_raw is the bank's identity anchor, including an intentional empty name.
    raw_name = meta.get("payee_raw", txn.payee)
    account = str(meta.get("payee_account") or "").strip()
    sources = [meta.get("description_source_bank") or meta.get("source_file") or source,
               meta.get("description_source_wallet") or meta.get("enrich_ref")]
    sources = list(dict.fromkeys(str(s) for s in sources if s))
    display_narration = str(meta.get("display_narration") or txn.narration or "")

    def usable(value):
        text = str(value or "").strip()
        return text if text and set(text) != {"/"} else ""

    payee_text = usable(txn.payee)
    if payee_text.casefold() == "unknown":
        payee_text = ""
    title = payee_text or usable(meta.get("display_narration")) or usable(txn.narration)
    title = title or "未命名交易"
    keywords = []
    if title != "未命名交易":
        from config.rules import generic_refund_keyword
        if title.casefold() != "unknown" and not generic_refund_keyword(title):
            keywords = [title]
    group = None
    if meta.get("wallet_match") == "group_equivalent":
        import json
        try:
            saved = json.loads(meta.get("enrich_group") or "null")
            if (isinstance(saved, dict) and saved.get("id") == meta.get("enrich_group_id")
                    and saved.get("level") == "set" and saved.get("assignment") == "stable_display"):
                group = saved
        except (ValueError, TypeError):
            pass
    return {
        **(funding_projection(txn) or recorded_cash_components(txn, cash_accounts)),
        "display_narration": display_narration,
        "display_title": title,
        "suggested_keywords": keywords,
        "counterparty": {"name": str(raw_name) if raw_name else None,
                         "bank": str(meta["payee_branch"]) if meta.get("payee_branch") else None,
                         "account_tail": account[-4:] if account else None},
        **({"bank_narration":str(meta["bank_narration"])} if "bank_narration" in meta else {}),
        "description_evidence": {"kind": kind, "sources": sources,
                                 **({"primary_kind":meta["cash_primary"]} if meta.get("cash_primary") in ("bank","wallet") else {}),
                                 "match": ("group_equivalent" if meta.get("wallet_match") == "group_equivalent"
                                           else "unique" if enriched else str(meta.get("wallet_match") or "source")),
                                 **({"group": group} if group is not None else {})},
    }


SECURITY_KINDS = {"security_buy": "证券买入", "security_sell": "证券卖出"}


def security_trade_kind(txn, securities=(), cash_accounts=(), currencies=()):
    """Prove a stock trade from declared accounts and booked legs, never sizes.

    Context comes from the selected ledger. No broker names, narration tokens,
    cross-currency comparisons, or rounded monetary weights identify a trade.
    """
    if not securities or not cash_accounts or not currencies:
        return None
    positions = []
    cash = []
    fiat = set(currencies)
    for posting in txn.postings:
        units = posting.units
        if units is None or not units.number:
            continue
        if posting.account in cash_accounts and units.currency in fiat:
            cash.append(units.number)
        elif (posting.account in securities and units.currency not in fiat
              and posting.cost is not None
              and posting.cost.currency in fiat):
            positions.append(units.number)
        elif not posting.account.startswith(("Income:", "Expenses:")):
            return None
    if not positions or not cash:
        return None
    if all(quantity > 0 for quantity in positions) and any(value < 0 for value in cash):
        # Cash-fee-funded rewards/reinvested dividends are not ordinary buys.
        if any(p.account.startswith("Income:") and p.units and p.units.number
               for p in txn.postings):
            return None
        return "security_buy"
    if all(quantity < 0 for quantity in positions) and any(value > 0 for value in cash):
        return "security_sell"
    return None


def transaction_kind(txn, *, securities=(), cash_accounts=(), currencies=()):
    meta = txn.meta or {}
    if meta.get("prepaid_service"):
        return "prepaid"
    if meta.get('approved_financial_fact'):return 'approved_financial_fact'
    if meta.get("user_refund_note"):
        return "refund"
    if meta.get("borrowing_liability"):
        return "borrowing"
    if meta.get("repayment_mode"):
        return "repayment"
    if meta.get("purpose_scope") == "untracked_account":
        return "external_purpose"
    if meta.get("legacy_liability_transfer"):
        return "legacy_liability_transfer"
    if "transfer" in (txn.tags or ()) and all(p.account.startswith("Assets:") for p in txn.postings):
        return "asset_transfer"
    return security_trade_kind(txn, securities, cash_accounts, currencies) or "ordinary"


SPECIAL_KINDS = frozenset(("repayment", "external_purpose", "legacy_liability_transfer", "refund", "borrowing", "prepaid",'approved_financial_fact'))


def controls(txn, entry_id=None, source="other", month=None, group_ids=(), *,
             securities=(), cash_accounts=(), currencies=()):
    """Shared feed/entry capabilities; only a real original card can be opened."""
    kind = transaction_kind(txn, securities=securities, cash_accounts=cash_accounts,
                            currencies=currencies)
    target = ({"month": month, "group_id": entry_id}
              if source == "bill" and kind in SPECIAL_KINDS and entry_id in group_ids else None)
    actions = []
    if entry_id:
        actions = ["edit_note"] if source == "bill" and kind in SPECIAL_KINDS else ["edit"]
        if target:
            actions.append("return_to_confirmation")
    meta = txn.meta or {}
    repayment = ({"mode":meta["repayment_mode"],"principal":meta["repayment_principal"],
                  "interest":meta["repayment_interest"],"currency":meta["repayment_currency"],
                  "liability_account":meta["repayment_liability"]}
                 if kind == "repayment" else None)
    return {"transaction_kind":kind,"allowed_actions":actions,"confirmation_target":target,
            "repayment_breakdown":repayment}
