"""Validate the source/queue manifest against its accompanying identity bindings."""
from hashlib import sha256
from core.contracts.identity import validate_manifest
from core.contracts.identity import NativeIdentity

PRODUCER = "source-aggregate-v2"
NATIVE_FIELDS = ("provider", "instance", "event", "native_id")


def revision(text):
    return "sha256:" + sha256(text.encode("utf-8")).hexdigest()


def transaction_revision(transaction):
    from core.journal.parser.printer import format_entry

    return revision(format_entry(transaction))


def verify_bindings(document):
    """Check persisted membership and alias references without reparsing originals."""
    value = validate_manifest(document["identity_manifest"])
    if value.producer_version != PRODUCER:
        raise ValueError("unrecognized source identity producer")
    records = {r.record_id: r for r in value.source_records}
    bound = set()
    for source_id, bundle in document["sources"].items():
        if bundle["descriptor"]["id"] != source_id:
            raise ValueError("source instance differs from catalogue identity")
        for group in bundle["groups"]:
            proofs = group.get("native_proofs", [None] * len(group["entries"]))
            for text, record, proof in zip(group["entries"], group["identity_records"], proofs, strict=True):
                if record is None:
                    if proof is not None:
                        raise ValueError("native fact lacks its source record")
                    continue
                row = records[record]
                native = NativeIdentity(**proof).key if proof is not None else None
                if (record in bound or row.source_instance_id != source_id
                        or row.content_revision != revision(text) or native != row.native_identity
                        or native is not None and native[0] != group["channel"]):
                    raise ValueError("source identity binding does not match the source group")
                bound.add(record)
    if bound != records.keys():
        raise ValueError("unbound source record")
    bindings = document["identity_bindings"]
    aliases = bindings["queue_aliases"]
    queue_ids = {item.item_id for item in value.queue_items}
    if (not isinstance(aliases, dict) or set(aliases.values()) != queue_ids
            or len(aliases) != len(queue_ids) or any(not key for key in aliases)):
        raise ValueError("queue aliases do not resolve exactly one queue key")
    for row in bindings["aggregate"]:
        members = row["members"]
        if not isinstance(members, list) or not members or not set(members) <= bound:
            raise ValueError("aggregate rows contain unproven source members")
    return value
