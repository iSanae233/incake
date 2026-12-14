"""Prove unchanged review locators during the v1 source index upgrade."""
from collections import Counter
from hashlib import sha256
import re

from core.journal.core.data import Transaction
from core.journal.parser import parser, printer

from core import matching_rules as matching
from core.contracts import queue_identity
from core.contracts.source_formats import with_sources
from core.domain import decision_rules
from core.source_membership import members


def snapshot(root, month, previous, target, *, source_reads):
    """Pin the exact legacy aggregate once for parsing both entries and sections."""
    observed = source_reads.aggregate_bytes(root, month)
    if observed is None:
        return None
    _, content = observed
    if sha256(content).hexdigest() != previous.get("aggregate"):
        return None
    target.write_bytes(content)
    return target


def _single_aggregate_members(path, txns, membership):
    sources = with_sources(txns, matching.extracted_sources(path))
    occurrences = Counter(member for group in membership for member in group)
    return {
        group[0]: (filename, printer.format_entry(txn))
        for (filename, txn), group in zip(sources, membership, strict=True)
        if filename and len(group) == 1 and occurrences[group[0]] == 1
    }


def _unique_queue_entries(txns, aggregate):
    texts = [printer.format_entry(txn) for txn in txns]
    counts = Counter(texts)
    return {
        key: (txn, text, aggregate[group[0]], group[0])
        for key, txn, text in zip(queue_identity.txn_ids(txns), txns, texts, strict=True)
        if counts[text] == 1 and len(group := members(txn)) == 1
        and group[0] in aggregate
    }


def _source_records(previous, candidate):
    """Index only unique raw directives with unchanged source and input evidence."""
    proven = {}
    old_names = Counter(group["name"] for bundle in previous["sources"].values()
                        for group in bundle["groups"])
    new_names = Counter(group["name"] for bundle in candidate["sources"].values()
                        for group in bundle["groups"])
    for identifier, current in candidate["sources"].items():
        prior = previous["sources"].get(identifier)
        if (prior is None or prior["descriptor"] != current["descriptor"]
                or prior["config"] != current["config"]):
            continue
        inputs = prior["inputs"]
        if not inputs or inputs != current["inputs"]:
            continue
        old_groups = {group["name"]: group for group in prior["groups"]}
        for group in current["groups"]:
            name = group["name"]
            before = old_groups.get(name)
            if old_names[name] != 1 or new_names[name] != 1 or before is None or before["channel"] != group["channel"]:
                continue
            old_entries, new_entries = before["entries"], group["entries"]
            if current["descriptor"]["kind"] == "online":
                # Retain a complete prior result. A credential fingerprint alone
                # says nothing about which provider event was returned.
                if old_entries != new_entries or prior["versions"] != current["versions"]:
                    continue
            elif not re.fullmatch(r"[a-f0-9]{64}", inputs.get(name, "")):
                continue
            old_counts, new_counts = Counter(old_entries), Counter(new_entries)
            for text, record in zip(new_entries, group["identity_records"], strict=True):
                if record is not None and old_counts[text] == new_counts[text] == 1:
                    proven[record] = (name, text)
    return proven


def _saved_facts_match(item, txn):
    if item is None:  # A category override may have no queue card.
        return True
    facts = {**decision_rules.item_of(txn), "date": txn.date.isoformat(),
             "narration": txn.narration or "", "payee": txn.payee or ""}
    return (
        not item.get("merge") and not item.get("covered_by")
        and all(item.get(key) == value for key, value in facts.items())
        and item.get("description_group_basis") == decision_rules.description_group_basis(txn)
    )


def unchanged_locators(root, month, snapshot_path, previous, candidate, path,
                       raw, membership, txns, old_queue, choices, wanted, *,
                       mode, source_reads):
    """Bind saved legacy locators to exact, single-source occurrences on both sides."""
    review_source = str(old_queue.get("source", "")).replace("\\", "/").rsplit("/", 1)[-1]
    if not wanted or snapshot_path is None or review_source != f"extracted-{month}.bean":
        return {}
    entries, errors, _ = parser.parse_file(str(snapshot_path))
    if errors:
        return {}
    old_raw = [entry for entry in entries if isinstance(entry, Transaction)]
    old_members = [(str(entry.meta["lineno"]),) for entry in old_raw]
    old_aggregate = _single_aggregate_members(snapshot_path, old_raw, old_members)
    new_aggregate = _single_aggregate_members(path, raw, membership)
    try:
        old_fold = matching.merge_extracted(
            root, month, snapshot_path, old_raw, mode=mode, source_reads=source_reads,
            memberships=old_members, decisions=choices, bind_published=False,
        )
        proven = _source_records(previous, candidate)
    except (ValueError, TypeError, KeyError):
        # An incomplete legacy observation cannot grant a migration proof.
        return {}
    old_queue_entries = _unique_queue_entries(old_fold["txns"], old_aggregate)
    new_queue_entries = _unique_queue_entries(txns, new_aggregate)
    old_items = {row["id"]: row for row in old_queue.get("items", [])}
    aliases = {}
    for key in wanted & old_queue_entries.keys() & new_queue_entries.keys():
        old_txn, old_text, old_source, _ = old_queue_entries[key]
        _, new_text, new_source, record = new_queue_entries[key]
        if (old_text == new_text and old_source == new_source == proven.get(record)
                and _saved_facts_match(old_items.get(key), old_txn)):
            aliases[key] = key
    return aliases
