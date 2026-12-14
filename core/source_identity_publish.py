"""Prepare source and queue identity evidence before publishing a source batch."""
from copy import deepcopy
from dataclasses import dataclass

from core.journal.core.data import Transaction
from core.journal.parser import parser

from core import matching_rules as matching, source_identity_index as index
from core.application.saved_review import saved_queue
from core.contracts import queue_identity
from core.domain import review_decisions
from core.contracts.identity import validate_manifest
from core.source_identities import assign_queue_items, reusable_queue_decisions
from core.source_membership import members


@dataclass(frozen=True)
class ReviewIdentityChange:
    aliases: dict
    recheck: frozenset
    held: tuple


def _authored(document):
    decisions = {row["id"]: row.get("decision") or {} for row in document.get("items", [])}
    overrides = review_decisions.overrides(document)
    return {identifier for identifier in decisions.keys() | overrides.keys()
            if review_decisions.has_decision(decisions.get(identifier)) or review_decisions.has_decision(overrides.get(identifier))}


def _disposition(document, aliases, current_aliases, previous_aliases, lineage):
    held = list(deepcopy(document.get("identity_holds") or []))
    lost = _authored(document) - aliases.keys()
    old_items = {row["id"]: row for row in document.get("items", [])}
    overrides = review_decisions.overrides(document)
    flagged = {row["id"] for row in document.get("items", []) if row.get("identity_recheck")}
    lost_purpose = {identifier for identifier in lost
                    if review_decisions.has_purpose((old_items.get(identifier) or {}).get("decision"))
                    or review_decisions.has_purpose(overrides.get(identifier))}
    unbound = lost_purpose | (flagged - aliases.keys())
    lost_bases = {queue_identity.base_id(identifier) for identifier in unbound}
    lost_items = {previous_aliases[identifier] for identifier in unbound if previous_aliases.get(identifier)}
    safe_locators = set(aliases.values())
    recheck = {identifier for identifier, item_id in current_aliases.items()
               if identifier not in safe_locators and (queue_identity.base_id(identifier) in lost_bases
                   or item_id in lost_items or bool(lost_items.intersection(lineage.get(item_id, ()))))}
    # Keep the provenance on a proven carry. Review/apply can assess the
    # current decision with full source and policy facts, including after undo.
    recheck.update(aliases[identifier] for identifier in flagged & aliases.keys())
    for old in sorted(lost):
        record = dict(previous_locator=old, item_id=previous_aliases.get(old),
                      decision=deepcopy((old_items.get(old) or {}).get("decision")),
                      override=deepcopy(overrides.get(old)), reason="identity_evidence_changed")
        if old in old_items:
            record["previous"] = {field: old_items[old].get(field)
                                  for field in ("date", "amount", "account", "counter_account", "narration")}
        if record not in held:
            held.append(record)
    return ReviewIdentityChange(aliases, frozenset(recheck), tuple(held))


def _already_chosen_category(old_queue, old_items, old_aliases, new_items, txns):
    """Reapplying a learned category may alter the source projection alone."""
    prior = {item.item_id: item for item in old_items}
    authored = {old_aliases[row["id"]]: row for row in old_queue.get("items", ())
                if row["id"] in old_aliases and (row.get("decision") or {}).get("account")}
    reusable = set()
    for item, txn in zip(new_items, txns, strict=True):
        row = authored.get(item.item_id)
        old = prior.get(item.item_id)
        if not row or not old or old.members != item.members or old.merge_version != item.merge_version:
            continue
        selected = row["decision"]["account"]
        before = row.get("counter_account")
        if before == selected or not before or not before.startswith(("Expenses:", "Income:")):
            continue
        target = [p for p in txn.postings if p.account == selected]
        if len(target) != 1:
            continue
        postings = [p._replace(account=before) if p is target[0] else p for p in txn.postings]
        if index.transaction_revision(txn._replace(postings=postings)) == old.content_revision:
            reusable.add(item.item_id)
    return reusable


def prepare_identities(root, month, path, document, combined, records, previous, inputs,
                       *, unmodified_legacy=False, legacy_snapshot=None, policy_files, source_reads):
    from core.contracts.source_evidence import digest

    raw, errors, _ = parser.parse_file(str(path))
    if errors:
        raise ValueError("invalid extracted ledger for identity preparation")
    raw_txns = [entry for entry in raw if isinstance(entry, Transaction)]
    aggregate = index.in_parser_order(combined["aggregate"], raw_txns)
    memberships = index.aggregate_memberships({"identity_bindings": {"aggregate": aggregate}}, raw_txns)
    input_revision = "sha256:" + digest({
        "inputs": inputs,
        "aggregate": aggregate,
        "records": [(row.record_id, row.content_revision) for row in records],
    })
    prior = previous if previous and previous["version"] == 2 else None
    preceding = validate_manifest(prior["identity_manifest"]) if prior else None
    previous_aliases = prior["identity_bindings"]["queue_aliases"] if prior else {}



    same_capture = (preceding is not None
                    and prior["identity_bindings"]["aggregate"] == aggregate
                    and preceding.input_revision == input_revision)
    old_queue = saved_queue(root, month)
    mode = policy_files.matching_mode(root)
    decisions = matching.queue_decisions(root, month) if same_capture or unmodified_legacy else {}
    folds = matching.merge_extracted(root, month, path, raw_txns, source_reads=source_reads,
                                     memberships=memberships, decisions=decisions, mode=mode)
    txns = folds["txns"]
    previous_items = preceding.queue_items if preceding else ()
    items, lineage = assign_queue_items(
        ((members(txn), index.transaction_revision(txn)) for txn in txns), previous_items,
        merge_version=index.MERGE_VERSION, mint=index.new_queue_id,
    )
    current_aliases = dict(zip(queue_identity.txn_ids(txns), (item.item_id for item in items), strict=True))
    reusable = reusable_queue_decisions(previous_items, items)
    reusable |= _already_chosen_category(old_queue, previous_items, previous_aliases, items, txns)
    from core.wise_review_identity import reusable_purposes, same_topup_review_basis
    reusable |= reusable_purposes(prior, document, previous_items, items, previous_aliases, old_queue)
    previous_by_id = {item.item_id: item for item in previous_items}
    reusable |= {item.item_id for item, txn in zip(items, txns, strict=True)
                 if same_topup_review_basis(previous_by_id.get(item.item_id), item, txn)}
    current_locator = {item_id: identifier for identifier, item_id in current_aliases.items()}
    aliases = {identifier: current_locator[item_id] for identifier, item_id in previous_aliases.items()
               if item_id in reusable}
    previous_labels = dict(previous_aliases)
    if unmodified_legacy:
        aliases.update((identifier, identifier) for identifier in current_aliases)
    if legacy_snapshot is not None:
        from core.source_identity_legacy import unchanged_locators

        saved_choices = matching.queue_decisions(root, month)
        authored = _authored(old_queue)
        wanted = set(authored)
        for identifier in authored:
            original = (saved_choices[identifier].get("refund") or {}).get("original") or {}
            if original.get("month") == month and isinstance(original.get("entry_id"), str):
                wanted.add(original["entry_id"])
        proven = unchanged_locators(root, month, legacy_snapshot, previous, document,
                                    path, raw_txns, memberships, txns, old_queue, saved_choices,
                                    wanted, mode=mode, source_reads=source_reads)
        for identifier in authored & proven.keys():
            original = (saved_choices[identifier].get("refund") or {}).get("original") or {}
            if not original or (original.get("month") == month
                                and proven.get(original.get("entry_id")) == original.get("entry_id")
                                and original.get("entry_id")):
                aliases[identifier] = identifier
        # Reused choices must leave the candidate's verified folding graph intact.
        if aliases:
            try:
                proposed = matching.merge_extracted(
                    root, month, path, raw_txns, source_reads=source_reads, memberships=memberships,
                    decisions={key: saved_choices[key] for key in aliases}, mode=mode,
                )
            except ValueError:
                aliases.clear()
            else:
                if proposed["txns"] != txns or proposed["covered_by"] != folds["covered_by"]:
                    aliases.clear()
    if previous is None and not unmodified_legacy and old_queue.get('transfer_bridges'):
        # Initial scoped publication can also add the first intermediary
        # statement. A legacy hop lacks SourceRecords: only promote a unique
        # exact occurrence backed by the same verified original file bytes.
        from collections import Counter
        from core.domain.transfer_bridges import basis, same_decision
        by_capture = {}
        sections = matching.extracted_sources(path)
        for tid, (source, txn) in zip(current_aliases, matching.with_sources(txns, sections), strict=True):
            value = basis(txn, source)
            by_capture.setdefault((source, value['version']), []).append(tid)
        proposals = {}
        old_choices = {row['id']: row.get('decision') or {} for row in old_queue.get('items', ())}
        for intent in old_queue['transfer_bridges']:
            if intent.get('superseded'):
                continue
            for leg in intent['legs']:
                old_id, seen = leg.get('locator'), leg['basis']
                fingerprint = leg.get('source_input')
                hits = by_capture.get((seen['source'], seen['version']), ())
                if (old_id and not seen['members'] and fingerprint and fingerprint == inputs.get(seen['source'])
                        and len(hits) == 1 and same_decision(old_choices.get(old_id) or {}, intent['bridge']['account'])):
                    proposals[old_id] = hits[0]
        claims = Counter(proposals.values())
        aliases.update({old_id: new_id for old_id, new_id in proposals.items() if claims[new_id] == 1})
    # A same-month refund's old basis identifies an exact legacy locator.
    # Moving or replacing its original requires a new explicit confirmation.
    if legacy_snapshot is None:
        for row in old_queue.get("items", []):
            refund = (row.get("decision") or {}).get("refund") or {}
            original = refund.get("original") or {}
            if original.get("month") == month and aliases.get(original.get("entry_id")) != original.get("entry_id"):
                aliases.pop(row["id"], None)
    if not prior:
        previous_labels.update((identifier, None) for identifier in _authored(old_queue))
    plan = _disposition(old_queue, aliases, current_aliases, previous_labels, lineage)
    document.update(version=2, identity_manifest=index.manifest(records, items, input_revision),
                    identity_bindings=dict(aggregate=aggregate, queue_aliases=current_aliases,
                                           lineage={key: list(value) for key, value in lineage.items()}))
    index.verify_bindings(document)
    return folds, plan


def remap_review(document, change):
    """Keep unverifiable prior decisions in the review audit, outside live choices."""
    result = dict(document)
    aliases = change.aliases
    result["items"] = [{**row, "id": aliases[row["id"]]} for row in document.get("items", [])
                       if row["id"] in aliases]
    result["overrides"] = {aliases[key]: value for key, value in review_decisions.overrides(document).items()
                           if key in aliases}
    if document.get('transfer_bridges'):
        intents = deepcopy(document['transfer_bridges'])
        for intent in intents:
            for leg in intent['legs']:
                # Unmapped source rows stay in the intent snapshot. The normal
                # identity hold carries the old decision separately for audit.
                leg['locator'] = aliases.get(leg.get('locator'))
        result['transfer_bridges'] = intents
    return result
