"""Match N26 statement receipts and compare their EUR balances with the posted book."""
from collections import Counter
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from core.journal.core.data import Balance, Transaction
from core.journal.parser import parser

from core.contracts.errors import CloseError
from core.contracts.source_formats import window
from core.account_declarations import cash_of
from core.matching_facts import UNCATEGORIZED, cash_leg, TRANSFER_WINDOW_DAYS

ZERO = Decimal("0")


def bank_row(txn):
    return (txn.meta or {}).get("payment_method") == "N26"


def transfer_row(txn):
    return bank_row(txn) and (txn.meta or {}).get("n26_transaction_type") == "transfer"


def statement_balance(entry):
    return "n26_statement_side" in (entry.meta or {})


def amount_on(txn, account, currency):
    """Original currency units; infer a single empty counter-leg only in plain EUR transactions."""
    selected = [p for p in txn.postings if p.account == account]
    if not selected:
        return ZERO
    total = ZERO
    for p in selected:
        n = getattr(p.units, "number", None)
        if isinstance(n, Decimal):
            if p.units.currency == currency:
                total += n
            continue
        others = [q for q in txn.postings if q is not p]
        if (any(q.cost is not None or q.price is not None for q in txn.postings)
                or any(not isinstance(getattr(q.units, "number", None), Decimal)
                       or q.units.currency != currency for q in others)):
            raise CloseError("N26 资金分录缺少可核实的原币金额，请核对后重试。")
        total -= sum((q.units.number for q in others), ZERO)
    return total


def transfer_counter(txn, account, currency, own_accounts):
    """A recorded owner transfer must already name the other owned funding account."""
    if (len(txn.postings) != 2 or any(p.cost is not None or p.price is not None for p in txn.postings)
            or sum(p.account == account for p in txn.postings) != 1):
        return None
    other = next(p.account for p in txn.postings if p.account != account)
    if other not in own_accounts:
        return None
    value = amount_on(txn, account, currency)
    return other if value and amount_on(txn, other, currency) == -value else None


def compatible_receipts(row, other):
    """Only compare identifiers issued for the same object; bank references differ by provider."""
    bank, peer = row.meta or {}, other.meta or {}
    for left, right in (("sepa_end_to_end_id", "sepa_end_to_end_id"),
                        ("n26_counterparty_iban_digest", "own_iban_digest")):
        if bank.get(left) and peer.get(right) and bank[left] != peer[right]:
            return False
    return True


def unclassified_bank_transfer(row):
    cash = cash_leg(row)
    return (transfer_row(row) and cash is not None and len(row.postings) == 2
            and all(p.account in UNCATEGORIZED for p in row.postings if p is not cash))


def transfer_candidates(bank, others, account, own_accounts, days):
    """Compare signed original units on the same bank leg of an already known transfer."""
    candidates = {}
    for i, row in enumerate(bank):
        if not unclassified_bank_transfer(row):
            continue
        amount = amount_on(row, account, "EUR")
        candidates[i] = [k for k, other in enumerate(others)
                         if (not bank_row(other) or (other.meta or {}).get("merged_round") == "transfer")
                         and compatible_receipts(row, other) and abs((row.date - other.date).days) <= days
                         and transfer_counter(other, account, "EUR", own_accounts)
                         and amount_on(other, account, "EUR") == amount]
    return candidates


def unique_transfers(candidates):
    claims = Counter(k for matches in candidates.values() for k in matches)
    return {i: picks[0] for i, picks in candidates.items()
            if len(picks) == 1 and claims[picks[0]] == 1}


def other_owned_accounts(root, cash, reads):
    assets = reads.source_assets(root)
    return set(cash) | {account for channel in ("wise", "kraken")
                        if (account := reads.primary_source_account(assets, channel))}


def reconcile_authored(root, month, pairs, decisions, ids, *, cash, reads, days, reserved=()):
    """An existing, independent manual transfer stays posted outside the rebuilt monthly block."""
    bank = [txn for _, txn in pairs if transfer_row(txn)]
    if not bank:
        return pairs
    accounts = {cash_leg(t).account for t in bank}
    if len(accounts) != 1:
        raise CloseError("N26 结单对应多个资金账户，请核对绑定。")
    account, = accounts
    authored, errors = reads.authored_month(root, month)
    if errors:
        raise CloseError("已有手工凭证无法完整读取，暂不能核对 N26 划转。")
    from core.domain.review_decisions import has_decision
    all_other = [t for _, t in pairs if not bank_row(t)] + list(authored)
    owned = other_owned_accounts(root, cash, reads)
    matches = unique_transfers(transfer_candidates(bank, all_other, account, owned, days))
    authored_ids = {id(t) for t in authored}
    omitted = {id(bank[i]) for i, k in matches.items() if id(all_other[k]) in authored_ids and unclassified_bank_transfer(bank[i])}
    return [(source, txn) for (source, txn), tid in zip(pairs, ids, strict=True)
            if id(txn) not in omitted or id(txn) in reserved or has_decision(decisions.get(tid) or {})]


@dataclass(frozen=True)
class Statement:
    opening: Balance
    closing: Balance
    rows: tuple

    @property
    def account(self):
        return self.opening.account


def read_statement(path, month):
    parsed, errors, _ = parser.parse_file(str(path))
    proof = [e for e in parsed if isinstance(e, Balance) and statement_balance(e)]
    if not proof:
        raise CloseError("已采用的 N26 来源缺少银行首尾余额，请重新识别。")
    sides = {e.meta["n26_statement_side"]: e for e in proof}
    if errors or len(proof) != 2 or sides.keys() != {"opening", "closing"}:
        raise CloseError("N26 结单首尾余额不完整，请重新识别。")
    opening, closing = sides["opening"], sides["closing"]
    if ((opening.date, closing.date) != window(month)
            or opening.account != closing.account or opening.amount.currency != "EUR"
            or closing.amount.currency != "EUR"
            or not opening.meta.get("n26_iban_digest")
            or any(opening.meta.get(k) != closing.meta.get(k) for k in ("source_account_id", "n26_iban_digest", "n26_iban_tail"))):
        raise CloseError("N26 余额的账户、币种或期间不一致，请重新识别。")
    rows = tuple(e for e in parsed if isinstance(e, Transaction) and bank_row(e))
    if any(not opening.date <= t.date < closing.date or cash_leg(t) is None
           or cash_leg(t).account != opening.account or cash_leg(t).units.currency != "EUR" for t in rows):
        raise CloseError("N26 资金行不属于本账户期间，请重新识别。")
    if opening.amount.number + sum((amount_on(t, opening.account, "EUR") for t in rows), ZERO) != closing.amount.number:
        raise CloseError("N26 结单首尾余额与银行流水不符，请重新识别。")
    return Statement(opening, closing, rows)


def _opening_equity(txn, statement, equity):
    if txn.flag == 'P' and (txn.meta or {}).get('managed_opening') == statement.account:
        equity = next((p.account for p in txn.postings if p.account.startswith('Equity:')), equity)
    return (txn.date == statement.opening.date and len(txn.postings) == 2
            and {p.account for p in txn.postings} == {statement.account, equity}
            and all(p.cost is None and p.price is None for p in txn.postings)
            and amount_on(txn, equity, "EUR") == -amount_on(txn, statement.account, "EUR"))


def check(statement, entries, binding, equity):
    account = statement.account
    posted = [e for e in entries if isinstance(e, Transaction) and e.date < statement.closing.date
              and any(p.account == account for p in e.postings)]
    carried = sum((amount_on(t, account, "EUR") for t in posted if t.date < statement.opening.date), ZERO)
    current = [t for t in posted if t.date >= statement.opening.date]
    adjustments = [t for t in current if _opening_equity(t, statement, equity)]
    adjustment = sum((amount_on(t, account, "EUR") for t in adjustments), ZERO)
    adjustment_ids = {id(t) for t in adjustments}
    booked = [amount_on(t, account, "EUR") for t in current if id(t) not in adjustment_ids]
    actual = [amount_on(t, account, "EUR") for t in statement.rows]
    opening = carried + adjustment
    closing = opening + sum(booked, ZERO)
    bank_open, bank_close = statement.opening.amount.number, statement.closing.amount.number
    digest = statement.opening.meta["n26_iban_digest"]
    matched_binding = bool(binding and binding["account"] == account and
                           binding["account_id"] == statement.opening.meta.get("source_account_id") and
                           binding["start_month"] <= statement.opening.date.strftime("%Y-%m")
                           and binding.get("iban_digest") == digest)
    return dict(account=account, account_id=(binding or {}).get("account_id"), currency="EUR",
                iban_digest=digest, iban_tail=statement.opening.meta["n26_iban_tail"], iban_confirmed=matched_binding,
                opening_date=str(statement.opening.date), closing_date=str(statement.closing.date - timedelta(days=1)),
                bank_opening=str(bank_open), book_opening=str(opening), opening_difference=str(bank_open - opening),
                prior_book_closing=str(carried), opening_equity_adjustment=str(adjustment),
                bank_closing=str(bank_close), book_closing=str(closing), closing_difference=str(bank_close - closing),
                incoming=str(sum((n for n in actual if n > 0), ZERO)),
                outgoing=str(sum((n for n in actual if n < 0), ZERO)),
                transaction_count=len(actual), movements_agree=Counter(n for n in booked if n) == Counter(n for n in actual if n))


def ready(view):
    return (view["iban_confirmed"] and not view.get("cross_month_pending") and view["movements_agree"] and
            not Decimal(view["opening_difference"]) and not Decimal(view["closing_difference"]))


def issue_reason(view):
    if not view["iban_confirmed"]:
        return "请先在 N26 核对栏确认本户 IBAN，并核实已采用的结单属于该账户。"
    if view.get("cross_month_pending"):
        return "N26 在相邻月份已有同额本人划转，请核对原凭证和在途归属后再入账。"
    if not view["movements_agree"]:
        return "N26 本月逐笔收付与账单不一致，请核对匹配、用途及跨月到账后重新入账。"
    if not ready(view):
        return "N26 账银余额有差额，请在核对页检查期初结转和期末余额。"
    return None


def projected_movements(projection):
    """Preview only funding legs. Apply itself still executes and validates all decisions."""
    from core.contracts.queue_identity import txn_ids
    from core.domain.review_decisions import overrides

    document = projection["doc"]
    rows = {it["id"]: it for it in document.get("items", ())}
    adjustments = overrides(document)
    paired = projection.get("reciprocal_transfers", {})
    transactions = projection["txns"]
    result = []
    for tid, txn in zip(txn_ids(transactions), transactions):
        if tid in paired and paired[tid]["primary"] != tid:
            continue
        item = rows.get(tid, {})
        decision = {**(item.get("decision") or {}), **(adjustments.get(tid) or {})}
        target = decision.get("transfer_account")
        if target:
            counter = item.get("counter_account")
            if not counter:
                categories = [p.account for p in txn.postings if p.account.startswith(("Expenses:", "Income:"))]
                counter = categories[0] if len(categories) == 1 else None
            txn = txn._replace(postings=[p._replace(account=target) if p.account == counter else p for p in txn.postings])
        result.append(txn)
    return result


def external_transfers(statement, entries, own_accounts, days):
    """A direct prior-month transfer already posted on N26 cannot acquire a second cash movement."""
    adjacent = [t for t in entries if isinstance(t, Transaction)
                and statement.opening.date - timedelta(days=days) <= t.date < statement.opening.date]
    candidates = [t for t in adjacent if transfer_counter(t, statement.account, "EUR", own_accounts)]
    return [row for row in statement.rows if transfer_row(row)
            and any(compatible_receipts(row, t) and abs((row.date - t.date).days) <= days and
                    amount_on(t, statement.account, "EUR") == amount_on(row, statement.account, "EUR")
                    for t in candidates)]


def statement_view(root, month, statement, entries, *, queries, projection=None):
    from core import n26_binding
    from core.domain.policy_rules import equity_account

    book = entries
    if projection is not None:
        span = queries.entry_files.auto_block_span(root, month)
        spans = {span[0]: (month, *span[1:])} if span else {}
        book = [t for t in entries if not isinstance(t, Transaction)
                or not queries.entry_files.posted_block_month(spans, t.meta or {})] + projected_movements(projection)
    binding = n26_binding.get_binding(root)
    equity = equity_account(queries.report_files.policy_files.optional_projection(root))
    view = check(statement, book, binding, equity)
    own = other_owned_accounts(root, cash_of(root), queries.source_reads)
    view["cross_month_pending"] = bool(external_transfers(statement, entries, own, TRANSFER_WINDOW_DAYS))
    return view


def guard_neighbor_transfers(root, month, current, booked, *, reads):
    """Keep a late peer from duplicating a full N26 movement booked in the adjacent month."""
    from core import n26_binding
    start, stop = window(month)
    days = TRANSFER_WINDOW_DAYS
    near = [t for t in current if (t.date - start).days < days or (stop - t.date).days <= days]
    if not near:
        return
    binding = n26_binding.get_binding(root)
    if not binding or binding["start_month"] > month:
        return
    account = binding["account"]
    near = [t for t in near if not bank_row(t) and any(p.account == account for p in t.postings)]
    if not near:
        return
    own = other_owned_accounts(root, cash_of(root), reads)
    nearby = [t for t in booked if isinstance(t, Transaction) and transfer_row(t)
              and (start - timedelta(days=days) <= t.date < start or stop <= t.date < stop + timedelta(days=days))]
    for txn in near:
        peer = transfer_counter(txn, account, "EUR", own)
        if peer and any(abs((row.date - txn.date).days) <= days and compatible_receipts(row, txn)
                        and transfer_counter(row, account, "EUR", own) == peer
                        and amount_on(row, account, "EUR") == amount_on(txn, account, "EUR") for row in nearby):
            raise CloseError("相邻月份的 N26 凭证已记入这笔本人划转。请核对两侧的到账日期和在途分录后重新入账。")


def authored_dependencies(root, month, *, reads):
    """A late edit to a matching manual voucher invalidates only this adopted bank month."""
    from core import n26_binding
    from core.contracts.source_evidence import digest
    binding = n26_binding.get_binding(root)
    if not binding or month < binding["start_month"]:
        return {}
    authored, errors = reads.authored_month(root, month)
    if errors:
        raise ValueError("N26 对侧的手工凭证无法核验。")
    own = other_owned_accounts(root, cash_of(root), reads)
    records = [t for t in authored if transfer_counter(t, binding["account"], "EUR", own)]
    # Financial transactions may include dates/Decimals in metadata. The native
    # Beancount printer is already the stable representation used for source records.
    if records:
        from core.contracts.source_bindings import transaction_revision
        return {"@n26/manually-booked-transfers": digest(sorted(transaction_revision(t) for t in records))}
    return {}
