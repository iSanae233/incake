"""Audited two-hop relationships; never use an amount to identify an endpoint."""
from decimal import Decimal, localcontext

from core.contracts.source_bindings import transaction_revision
from core.domain import review_decisions
from core.matching_facts import cash_leg
from core.source_membership import members, without_members


def basis(txn, source):
    return dict(source=source or '', version=transaction_revision(without_members(txn)),
                members=list(members(txn)))


def matches(leg, txn, source):
    return txn is not None and leg.get('basis') == basis(txn, source)


def same_decision(decision, account):
    return (decision.get('transfer_account') == account and
            not review_decisions.has_decision({k: v for k, v in decision.items()
                                               if k not in ('transfer_account', 'note')}))


def independent_override(override):
    return review_decisions.has_decision({k: v for k, v in (override or {}).items()
                                          if k not in ('note', 'prev_account', 'decided_on')})


def unique_owners(rows):
    """Do not choose the first owner when a ledger sub-account has conflicting claims."""
    owners = {}
    for row in rows:
        if row['status'] == 'deleted':
            continue
        for account in row['beancount_accounts']:
            owners[account] = row if account not in owners else None
    return owners


def live_legs(document):
    return {leg['locator']: (intent, leg) for intent in document.get('transfer_bridges', ())
            if not intent.get('superseded') for leg in intent['legs'] if leg.get('locator')}


def captured_pairs(document, pairs, locators, *, for_reservation=False):
    """Return captured original hops, even if their counterpart was later lost.

    Reservation protects an individual surviving choice from guessing. It does
    not imply that the joint relationship is still active.
    """
    wanted = live_legs(document)
    if not wanted:
        return {}
    live = {}
    # During identity publication locators can move. Stable membership is
    # sufficient to reserve the occurrence, never to carry a decision itself.
    by_members = {tuple(leg['basis']['members']): (intent, leg) for intent, leg in wanted.values()
                  if for_reservation and leg['basis']['members']}
    for (source, txn), tid in zip(pairs, locators, strict=True):
        match = by_members.get(members(txn)) or wanted.get(tid)
        if not match:
            continue
        intent, leg = match
        captured = leg['basis']
        observed = basis(txn, source)
        if (captured == observed or (for_reservation and not captured['members']
                                     and captured == {**observed, 'members': []})):
            live[tid] = (intent, leg, txn)
    return live


def active(document, pairs, locators, registry, catalogue, *, approved=(), linked=()):
    """Index active intents by original voucher locator (not by downstream receipt)."""
    reserved = captured_pairs(document, pairs, locators)
    decisions = {row['id']: row for row in document.get('items', ())}
    overrides = review_decisions.overrides(document)
    owners = unique_owners(registry)
    result = {}
    for intent in document.get('transfer_bridges', ()):
        if intent.get('superseded'):
            continue
        account = intent['bridge']['account']
        owner, target = owners.get(account), catalogue.get(account) or {}
        limit = target.get('transfer_currencies')
        if (not owner or owner['id'] != intent['bridge']['account_id'] or owner['status'] != 'active'
                or target.get('role') != 'asset' or not target.get('available')
                or target.get('structural') or target.get('technical')
                or (limit is not None and intent['currency'] not in limit)
                or (target.get('currencies') and intent['currency'] not in target['currencies'])):
            continue
        ids = [leg.get('locator') for leg in intent['legs']]
        if (len(ids) != 2 or ids[0] == ids[1] or any(
                tid not in reserved or tid in approved or tid in linked
                or independent_override(overrides.get(tid)) or decisions.get(tid, {}).get('identity_recheck')
                or not same_decision(decisions.get(tid, {}).get('decision') or {}, account)
                for tid in ids)):
            continue
        result.update((tid, intent) for tid in ids)
    return result


def total(*values):
    # Keep all captured original decimals even when the two legs have
    # different scales. No floating-point or quote conversion enters preview.
    span = max(value.adjusted() for value in values) - min(value.as_tuple().exponent for value in values)
    with localcontext() as ctx:
        ctx.prec = max(ctx.prec, span + 2)
        return sum(values, Decimal(0))


def net(debit, credit):
    return total(cash_leg(debit).units.number.copy_negate(), cash_leg(credit).units.number.copy_negate())


def money(value):
    assert isinstance(value, Decimal)
    return format(value, 'f')
