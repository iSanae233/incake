"""Pair explicit bank transfer receipts with Wise deposits at review time."""
from collections import defaultdict
from decimal import Decimal

from core.journal.core.number import MISSING

from core.contracts.source_formats import API_FILES, wise_statement_period
from core.domain import review_decisions
from core.domain.cashflow import CASH_CN_L1
from core.matching_facts import TRANSFER_WINDOW_DAYS, UNCATEGORIZED


def is_bank_debit(txn):
    meta = txn.meta or {}
    return (meta.get("transfer_recipient") == "wise" or
            (meta.get("payment_method") == "ZA Bank" and meta.get("za_transfer_payee") == "Wise Payments Limited"))


def is_wallet_credit(txn):
    meta = txn.meta or {}
    return meta.get("payment_method") == "Wise" and meta.get("wise_funding_event") == "topup"


def funding_row(txn):
    # Neither one-sided nor reciprocal generic transfers may bypass receipt checks.
    return is_bank_debit(txn) or is_wallet_credit(txn)


def plain_leg(txn, credit):
    if len(txn.postings) != 2 or any(p.price is not None or p.cost is not None for p in txn.postings):
        return None
    leg, other = txn.postings
    amount = getattr(leg.units, "number", None)
    if (not isinstance(amount, Decimal) or not amount.is_finite() or not amount or (amount > 0) != credit
            or not isinstance(leg.units.currency, str) or not leg.units.currency
            or not leg.account.startswith("Assets:") or other.account == leg.account):
        return None
    if other.units is not None and other.units is not MISSING and (
            other.units.currency != leg.units.currency or other.units.number != amount.copy_negate()):
        return None
    return leg


def _compatible(txn, choice, target):
    selected = choice.get("transfer_account")
    if (selected and selected != target
            or txn.postings[1].account not in (*UNCATEGORIZED, target) and not selected
            or {"refund", "reversal", "durable", "prepaid-service"}.intersection(txn.tags or ())
            or any((txn.meta or {}).get(k) for k in ("merged_round", "manual_source_link", "source_correction_revision"))):
        return False
    if choice.get("confirmed") and not selected and txn.postings[1].account != target:
        return False
    return not review_decisions.has_decision({
        key: value for key, value in choice.items() if key not in ("transfer_account", "confirmed", "decided_on", "prev_account", "note")
    })


def _wallet_source(source, txn, owners):
    period = wise_statement_period(source)
    if source != API_FILES['wise']:
        if not period or not period[0] <= txn.date <= period[1] or not txn.meta.get('wise_statement_ref'):
            return False
        if source.lower().endswith('.csv') and source.split('_')[2].upper() != txn.postings[0].units.currency:
            return False
    accounts = [(key, a) for (channel, key), a in owners.items() if channel == 'wise']
    key = txn.meta.get('source_account_id')
    if not owners:
        return not key
    return (len(accounts) == 1 and accounts[0][1] == txn.postings[0].account
            and (not key or key == accounts[0][0]))


def _scope(root, owners, pairs, month):
    """Only bank originals for the selected identities can establish coverage."""
    from core.instance_config import bank_statement
    from core.wallet_funding import links
    saved = links(root)
    wallets = [key for (cid, key) in owners if cid == 'wise']
    if len(wallets) != 1 or wallets[0] not in saved:
        return None, True
    targets = saved[wallets[0]]
    selected = {(row['account_id'], row['account']) for row in targets}
    allowed = {a for (_, key), a in owners.items() if (key, a) in selected}
    seen = {txn.postings[0].account for source, txn in pairs
            if source and txn.postings and txn.postings[0].account in allowed
            and txn.date.strftime('%Y-%m') == month and bank_statement(source, txn, owners)}
    return allowed, len(seen) == len(targets)


def receipt_plan(pairs, ids, choices, protected, *, allowed=None, root=None, month=None, catalog=None):
    """Require uniqueness on both sides, or a manual choice identifying a unique pair."""
    from core.instance_config import bank_statement, statement_owners
    if not any(is_wallet_credit(t) for _, t in pairs):
        return {}, {}
    owners, complete = {}, True
    # The low-level API also accepts pre-scoped facts from external adapters
    # without native filenames. Never bypass native statement checks in a book.
    from core.application.channel_catalogue import owner_of
    prescoped = (root is None and allowed is not None
                 and all(name and name not in API_FILES.values() and not owner_of(name)[0] for name, _ in pairs))
    if root is not None:
        owners = statement_owners(root)
        allowed, complete = _scope(root, owners, pairs, month)
    banks = defaultdict(list)
    wallets, verified = [], set()
    rows = dict(zip(ids, pairs, strict=True))
    declared = {}
    if root:
        from core.account_declarations import list_accounts
        declared = {row['account']:row for row in list_accounts(root)}
    for tid, (source, txn) in rows.items():
        if month and txn.date.strftime('%Y-%m') != month:
            continue
        if is_wallet_credit(txn) and (leg := plain_leg(txn, True)):
            wallets.append(tid)
            original = source and (prescoped or _wallet_source(source, txn, owners))
        elif (is_bank_debit(txn) or choices.get(tid, {}).get('transfer_account')) and (leg := plain_leg(txn, False)):
            banks[leg.units.currency, leg.units.number.copy_negate()].append(tid)
            original = (source and is_bank_debit(txn) and (allowed is None or leg.account in allowed)
                        and (prescoped or bank_statement(source, txn, owners)))
        else:
            continue
        if original and leg.account in declared:
            account = declared[leg.account]
            day = txn.date.isoformat()
            if (day < account['date'] or (account.get('closed_date') and day >= account['closed_date'])
                    or (account.get('currencies') and leg.units.currency not in account['currencies'])):
                original = False
        if original and (catalog is None or (catalog.get(leg.account) or {}).get('cn_l1') in CASH_CN_L1):
            verified.add(tid)

    links, selected, mutual = defaultdict(list), defaultdict(list), defaultdict(list)
    for wid in wallets:
        source, wallet = rows[wid]
        units = wallet.postings[0].units
        for bid in banks.get((units.currency, units.number), ()):
            bank_source, bank = rows[bid]
            if (wallet.date.replace(day=1) != bank.date.replace(day=1)
                    or abs((wallet.date - bank.date).days) > TRANSFER_WINDOW_DAYS
                    or bank.postings[0].account == wallet.postings[0].account):
                continue
            wallet_chose = choices.get(wid, {}).get('transfer_account') == bank.postings[0].account
            bank_chose = choices.get(bid, {}).get('transfer_account') == wallet.postings[0].account
            # Opposing declarations with excluded or unproved receipts are a
            # conflict, never two independently postable copies of one movement.
            if not (wallet_chose and bank_chose) and (wid not in verified or bid not in verified or source == bank_source):
                continue
            links[wid].append(bid)
            links[bid].append(wid)
            if wallet_chose and bank_chose:
                mutual[wid].append(bid)
                mutual[bid].append(wid)
            elif wallet_chose or bank_chose:
                selected[wid].append(bid)
                selected[bid].append(wid)

    def candidates(tid):
        return mutual[tid] or ((selected[tid] or links[tid]) if complete else [])

    matches = {}
    for wid in wallets:
        peers = candidates(wid)
        if wid in protected or wid not in verified or len(peers) != 1:
            continue
        bid = peers[0]
        if bid in protected or bid not in verified or candidates(bid) != [wid]:
            continue
        source, wallet = rows[wid]
        bank_source, bank = rows[bid]
        if source == bank_source:
            continue
        bank_account, wallet_account = bank.postings[0].account, wallet.postings[0].account
        wc, bc = choices.get(wid, {}), choices.get(bid, {})
        if not _compatible(wallet, wc, bank_account) or not _compatible(bank, bc, wallet_account):
            continue
        # Never cover an independently annotated record. Mutual choices keep
        # both editable audit cards; only posting collapses the two receipts.
        primary = wid
        if review_decisions.has_decision(bc) and not mutual[wid]:
            if review_decisions.has_decision(wc):
                continue
            primary = bid
        sources = sorted((source, bank_source))
        matches[wid] = dict(primary=primary, other=bid, sources=sources, statement_target=bank_account)
        matches[bid] = dict(primary=primary, other=wid, sources=sources, statement_target=wallet_account)

    def fact(tid):
        txn = rows[tid][1]
        leg = txn.postings[0]
        return dict(date=txn.date.isoformat(), account=leg.account,
                    amount=str(leg.units.number), currency=leg.units.currency)

    conflicts = {}
    for tid, peers in links.items():
        if tid in matches or tid in protected:
            continue
        remaining = [key for key in peers if key not in matches and key not in protected]
        if remaining and (not complete or len(peers) > 1 or mutual[tid] or any(len(links[k]) > 1 for k in remaining)):
            conflicts[tid] = dict(current=fact(tid), counterparts=[fact(k) for k in remaining],
                                  competing_declarations=bool(mutual[tid]))
    return matches, conflicts


def pairs_with_receipts(pairs, ids, choices, protected, *, allowed=None):
    """Compatibility entry point for pre-scoped statement facts."""
    return receipt_plan(pairs, ids, choices, protected, allowed=allowed)[0]
