"""Plan stable source/queue keys over verified observations and memberships."""
from collections import defaultdict
from dataclasses import dataclass

from core.contracts.identity import QueueItemKey, SourceRecordKey
from core.contracts.identity import NativeIdentity


@dataclass(frozen=True)
class SourceObservation:
    source_instance_id: str
    content_revision: str
    native: NativeIdentity | None = None

    @property
    def native_key(self):
        return self.native.key if self.native is not None else None


def assign_source_records(observations, previous, *, mint, unchanged_slots=()):
    """Prefer proven native identity; infer only a unique exact-content reuse.

    A caller may supply slot correspondences only for identical original and
    parser inputs. Equal amounts, short request IDs and row numbers alone
    have no identity meaning. Indistinguishable changed observations are new.
    """
    observations = tuple(observations)
    previous = tuple(previous)
    reuse = {}
    remaining_old = set(range(len(previous)))
    remaining_new = set(range(len(observations)))

    def match(new, old):
        reuse[new] = previous[old].record_id
        remaining_new.remove(new)
        remaining_old.remove(old)

    for new, old in unchanged_slots:
        if new not in remaining_new or old not in remaining_old:
            raise ValueError("unchanged source proof repeats or lacks an observed slot")
        row, before = observations[new], previous[old]
        if (row.source_instance_id, row.content_revision, row.native_key) != (
            before.source_instance_id, before.content_revision, before.native_identity
        ):
            raise ValueError("unchanged source proof differs from the prior observation")
        match(new, old)

    # Exact native events can preserve identity when their content is corrected.
    # A new native proof never matches a different proven event by display facts.
    for native in (True, False):
        old_groups, new_groups = defaultdict(list), defaultdict(list)
        for old in remaining_old:
            row = previous[old]
            value = row.native_identity if native else row.content_revision
            if value is not None:
                old_groups[(row.source_instance_id, value)].append(old)
        for new in remaining_new:
            row = observations[new]
            value = row.native_key if native else row.content_revision
            if value is not None:
                new_groups[(row.source_instance_id, value)].append(new)
        for key in new_groups.keys() & old_groups.keys():
            if len(new_groups[key]) != 1 or len(old_groups[key]) != 1:
                continue
            new, old = new_groups[key][0], old_groups[key][0]
            left, right = observations[new].native_key, previous[old].native_identity
            if left is not None and right is not None and left != right:
                continue
            match(new, old)

    return tuple(
        SourceRecordKey(reuse[index] if index in reuse else mint(),
                        row.source_instance_id, row.content_revision, row.native_key)
        for index, row in enumerate(observations)
    )


def assign_queue_items(groups, previous, *, merge_version, mint):
    ""
    by_members = defaultdict(list)
    by_record = defaultdict(set)
    for old in previous:
        by_members[old.members].append(old)
        for record in old.members:
            by_record[record].add(old.item_id)

    items = []
    lineage = {}
    seen = set()
    for members, revision in groups:
        if isinstance(members, (str, bytes)):
            raise ValueError("queue membership must name explicit source records")
        members = tuple(sorted(members))
        if members in seen:
            raise ValueError("multiple queue rows claim the same source members")
        seen.add(members)
        known = by_members[members]
        if len(known) == 1:
            item = QueueItemKey(known[0].item_id, members, merge_version, revision)
        else:
            item = QueueItemKey(mint(), members, merge_version, revision)
            replaced = set().union(*(by_record[member] for member in members))
            if replaced:
                lineage[item.item_id] = tuple(sorted(replaced))
        items.append(item)
    return tuple(items), lineage


def reusable_queue_decisions(previous, current):
    """Return identities with an unchanged decision basis."""
    old = {item.item_id: item for item in previous}
    return frozenset(item.item_id for item in current if old.get(item.item_id) == item)
