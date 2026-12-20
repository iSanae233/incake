"""Reconcile adopted account evidence without creating a balancing transaction."""
from collections import defaultdict
from decimal import Decimal
from fractions import Fraction

from core.application import extraction_versions
from core.contracts.channel_schema import statement_identity
from core.contracts.errors import CloseError
from core.contracts.source_formats import window
from core.contracts.statement_csv import StatementError
from core.domain.policy_rules import equity_account
from core.journal.core.data import Transaction
from core.matching_facts import TRANSFER_WINDOW_DAYS, statement_card_credit


def _csv_owner(source, txn, month, bindings, product):
    """Require the same physical source, owner, currency and format as the active binding."""
    meta = txn.meta or {}
    owner = meta.get("source_account_id")
    binding = bindings.get(owner)
    leg = txn.postings[0]
    return bool(binding and source and source.lower().endswith(".csv") and hasattr(leg.units, "currency")
                and statement_identity(source) == (binding["provider"], owner, month)
                and meta.get("source_provider") == binding["provider"]
                and meta.get("source_format_id") == binding["format_id"]
                and binding.get("product", "deposit") == product
                and binding["account"] == leg.account and leg.units.currency in binding.get("currencies", [binding["currency"]])
                and txn.date.strftime("%Y-%m") == month and meta.get("source_row"))


def _receipt(root, source, txn):
    from core.contracts.source_evidence import digest
    from core.source_membership import members

    meta = txn.meta
    leg = txn.postings[0]
    number = int(meta["source_row"])
    token = digest([str(root.resolve()), source, meta["source_account_id"], meta["source_format_id"],
                    number, members(txn), str(txn.date),
                    leg.account, str(leg.units), txn.narration])
    return dict(id=token, date=str(txn.date), account=leg.account, amount=str(leg.units.number),
                currency=leg.units.currency, row=number, description=txn.narration or "")


def card_repayments(root, month, pairs, ids, decisions, protected, catalog):
    ""




    from core.domain import decision_rules, review_decisions
    from core.domain.account_vocabulary import credit_card

    def card_target(value):
        return (isinstance(value, dict) and isinstance(value.get("liability_account"), str)
                and value.get("mode") in ("principal", "mixed")
                and (value.get("card_entry_id") or credit_card(catalog.get(value.get("liability_account")) or {})))

    if not any(statement_card_credit(txn) for _, txn in pairs) and not any(
            card_target(value.get("repayment")) for value in decisions.values()):
        return {}, {}
    from core import community_statements, instance_config, n26_reconciliation
    from core.wise_topup_transfers import funding_row

    bindings = {b["account_id"]: b for b in community_statements.bindings(root, month)}
    active = {b["account"] for b in bindings.values() if b.get("product") == "credit_card"}
    events = dict(zip(ids, pairs, strict=True))
    cards = defaultdict(list)
    debits = {}
    waiting = {}
    owners = None
    for tid, (source, txn) in events.items():
        choice = decisions.get(tid) or {}
        terms = choice.get("repayment")
        credit = statement_card_credit(txn)
        if credit:
            if choice.get("transfer_account"):
                waiting[tid] = "transfer_account"
            elif review_decisions.has_purpose(choice):
                continue
        elif card_target(terms) and (terms.get("liability_account") in active or terms.get("card_entry_id")):
            waiting[tid] = "repayment"
        else:
            continue
        if (tid in protected or not source or not txn.postings or txn.date.strftime("%Y-%m") != month
                or {"transfer", "reversal", "merged", "refund"}.intersection(txn.tags or ())
                or any((txn.meta or {}).get(key) for key in ("merged_round", "manual_source_link", "wallet_source_account_id"))
                or funding_row(txn)):
            continue
        facts = decision_rules.item_of(txn)
        context = decision_rules.context(facts, txn)
        if not context["safe_counter"]:
            continue
        leg = txn.postings[0]
        if credit:
            if (not _csv_owner(source, txn, month, bindings, "credit_card")
                    or not decision_rules._card_payment_source(context, txn, catalog)):
                continue
            cards[leg.account, leg.units.currency, leg.units.number].append(tid)
            continue
        try:
            payment = decision_rules.repayment(facts, terms, catalog, txn)
        except decision_rules.DecisionError:
            continue
        if (txn.meta or {}).get("source_provider"):
            if not _csv_owner(source, txn, month, bindings, "deposit"):
                continue
        elif n26_reconciliation.bank_row(txn):
            if not n26_reconciliation.transfer_row(txn):
                continue
        else:
            if owners is None:
                owners = instance_config.statement_owners(root)
            if not owners or not instance_config.bank_statement(source, txn, owners):
                continue
        debits[tid] = payment

    peers = defaultdict(list)
    claims = defaultdict(list)
    pinned = defaultdict(list)
    choices = defaultdict(list)
    for bid, payment in debits.items():
        source, bank = events[bid]
        leg = bank.postings[0]
        route = payment["liability_account"], leg.units.currency, Decimal(payment["principal"])
        for cid in cards.get(route, ()):
            other, card = events[cid]
            if source == other or abs((bank.date - card.date).days) > TRANSFER_WINDOW_DAYS:
                continue
            target = (decisions.get(cid) or {}).get("transfer_account")
            if target and target != leg.account:
                continue
            candidate = _receipt(root, other, card)
            choices[bid].append(candidate)
            if target != leg.account or payment.get("card_entry_id", candidate["id"]) != candidate["id"]:
                continue
            peers[bid].append(cid)
            claims[cid].append(bid)
            if payment.get("card_entry_id"):
                pinned[cid].append(bid)
    matched = {}
    for bid, available in peers.items():
        # A unique, explicitly selected receipt retires its anonymous edges.
        # Competing explicit claims remain unresolved regardless of order.
        receipts = [cid for cid in available if not pinned[cid] or bid in pinned[cid]]
        if len(receipts) != 1 or (pinned[receipts[0]] or claims[receipts[0]]) != [bid]:
            continue
        cid, = receipts
        sources = sorted((events[bid][0], events[cid][0]))
        for tid, other in ((bid, cid), (cid, bid)):
            matched[tid] = dict(primary=bid, other=other, sources=sources, card_payment=True)

    pending = {}
    for tid, field in waiting.items():
        if tid in matched:
            continue
        candidates = choices[tid]
        detail = ("存在多笔同额到账，请核对信用卡原行和付款账户，逐笔确认。" if len(candidates) > 1 else
                  "请核对两侧流水，在银行支出中选择还款，在信用卡到账中选择对应付款账户。")
        pending[tid] = (dict(code="card_payment_unconfirmed", field=field, detail=detail), candidates)
    return matched, pending


def _book_opening(entries, start, account, currency, equity):
    """Opening is the prior balance plus explicit opening equity on day one."""
    total = Fraction()
    for txn in entries:
        if not isinstance(txn, Transaction) or txn.date > start:
            continue
        if txn.date == start:
            # A first-day purchase or deposit is movement, not opening equity.
            is_opening = (txn.flag == 'P' and (txn.meta or {}).get('managed_opening') == account
                          and any(p.account.startswith('Equity:') for p in txn.postings))
            if (len(txn.postings) != 2 or (not is_opening and {p.account for p in txn.postings} != {account, equity})
                    or any(p.cost or p.price or p.units.currency != currency for p in txn.postings)
                    or txn.postings[0].units.number != -txn.postings[1].units.number):
                continue
        total += sum((Fraction(p.units.number) for p in txn.postings
                      if p.account == account and p.units.currency == currency), Fraction())
    return total


def require_opening(root, month, entries, *, policy_files):
    """Verify only adopted files, not unused bindings or pending uploads.

    Both full-month and scoped extraction store the same source manifest.
    Revalidate its original and receipt to avoid trusting cached summary text.
    """
    manifest = extraction_versions.read_manifest(root / 'ledger' / f'extracted-{month}.bean')
    for name, provider in (manifest or {}).get('sources', {}).items():
        if not provider.startswith('csv_'):
            continue
        from core.community_statements import read_statement

        identity = statement_identity(name)
        if not identity or identity[0] != provider or identity[2] != month:
            raise CloseError('无法核实 CSV 账单的账户与期间，请重新识别。')
        try:
            binding, _, summary = read_statement(root, month, provider, identity[1],
                                                 root / 'imports' / month / name)
        except StatementError as exc:
            raise CloseError(str(exc)) from None
        if not summary['complete'] or summary['opening'] is None:
            continue
        start, _ = window(month)
        equity = equity_account(policy_files.optional_projection(root))
        actual = _book_opening(entries, start, binding['account'], binding['currency'], equity)
        if actual != Decimal(summary['opening']):
            raise CloseError(f"「{binding['name']}」{month} 的 CSV 期初余额与账本不符，"
                             "请核对上期余额和期初登记后再试。")
