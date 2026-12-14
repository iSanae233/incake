"""Bindings between the versioned identity manifest and exact published facts."""
from core.contracts.source_bindings import NATIVE_FIELDS, PRODUCER, revision, transaction_revision, verify_bindings
from pathlib import Path
import uuid

from core.journal.core.data import Transaction
from core.journal.parser import parser

from core.contracts.identity import IDENTITY_SCHEMA, validate_manifest
from core.contracts.identity import NativeIdentity
from core.source_identities import SourceObservation, assign_source_records


MERGE_VERSION = "source-members-v1"


def new_record_id():
    return "sr-" + uuid.uuid4().hex


def new_queue_id():
    return "qi-" + uuid.uuid4().hex


def _source_row(row):
    value = dict(record_id=row.record_id, source_instance_id=row.source_instance_id,
                 content_revision=row.content_revision)
    if row.native_identity:
        value["native_identity"] = dict(zip(NATIVE_FIELDS, row.native_identity))
    return value


def _observations(source_id, group):
    from core.source_membership import members
    from core.contracts.identity import reject_reserved

    proofs = group.get("native_proofs", [None] * len(group["entries"]))
    for text, proof in zip(group["entries"], proofs, strict=True):
        entries, errors, _ = parser.parse_string(text)
        if errors or len(entries) != 1 or members(entries[0]):
            raise ValueError("source record cannot be bound to its parsed directive")
        reject_reserved(entries)
        if not isinstance(entries[0], Transaction):
            if proof is not None:
                raise ValueError("non-transaction cannot carry source identity")
            yield None
            continue
        native = NativeIdentity(**proof) if proof is not None else None
        if native is not None and native.provider != group["channel"]:
            raise ValueError("native identity provider differs from the parsed source")
        yield SourceObservation(source_id, revision(text), native)


def _za_inserted_remittances(group, previous):
    """Keep exact physical occurrences when the new ZA parser solely restores omitted debits."""
    if (previous.get("channel") != "za" or group.get("channel") != "za"
            or previous.get("version") != 5 or group.get("version") != 6
            or not previous.get("account") or previous["account"] != group.get("account")):
        return None
    def directives(part):
        entries = part["entries"]
        return list(zip(entries, part["lines"], part.get("native_proofs", [None] * len(entries)), strict=True))
    before = directives(previous)
    after = directives(group)
    retained = []
    for position, (text, _, _) in enumerate(after):
        if '  za_transfer_payee: "Wise Payments Limited"\n' in text:
            continue
        retained.append(position)
    if [after[i] for i in retained] != before:
        return None
    return dict(zip(retained, previous["identity_records"], strict=True))


def assign_source_bundles(sources, previous, *, mint=new_record_id):
    """Bind fresh records to their validated source instances before aggregation."""
    previous = previous if previous and previous["version"] == 2 else None
    old = validate_manifest(previous["identity_manifest"]) if previous else None
    old_by_id = {row.record_id: row for row in old.source_records} if old else {}
    old_sources = previous["sources"] if previous else {}
    assigned = []

    for source_id, bundle in sources.items():
        if bundle["descriptor"]["id"] != source_id:
            raise ValueError("source instances are not interchangeable")
        groups = bundle["groups"]
        former = old_sources.get(source_id, {})
        former_groups = {group["name"]: group for group in former.get("groups", [])}
        previous_ids = [record for group in former_groups.values()
                        for record in group["identity_records"] if record is not None]
        previous_positions = {record: i for i, record in enumerate(previous_ids)}
        prior = tuple(old_by_id[record] for record in previous_ids)

        from core.wise_review_identity import bind_statement_resources, topup_metadata_upgrade
        prior = bind_statement_resources(groups, former_groups, prior)
        if prior and bundle["descriptor"].get("channel_id") == "wise":
            prior = topup_metadata_upgrade(groups, prior)
        observations = []
        for group in groups:
            observations.append(list(_observations(source_id, group)))
        flat = [row for records in observations for row in records if row is not None]
        unchanged = []
        at = 0
        same_config = all(former.get(field) == bundle.get(field) for field in ("config", "versions"))
        for group, parsed in zip(groups, observations, strict=True):
            prior_group = former_groups.get(group["name"], {})
            # Physical file identity plus byte-for-byte same directives permits
            # positional replay of an unchanged capture. Live provider rows
            # cannot use a credential/config match as proof of same capture.
            name = group["name"]
            inputs, old_inputs = bundle["inputs"], former.get("inputs", {})
            same_file = name in inputs and inputs[name] == old_inputs.get(name)
            same_retained_group = bool(prior_group) and prior_group == group
            slots = {}
            if (same_config and (same_file or same_retained_group)
                    and prior_group.get("entries") == group["entries"]
                    and prior_group.get("native_proofs") == group.get("native_proofs")):
                slots = dict(enumerate(prior_group["identity_records"]))
            elif (same_file and former.get("config") == bundle.get("config")
                  and former.get("descriptor") == bundle.get("descriptor")):
                slots = _za_inserted_remittances(group, prior_group) or {}
            for position, observed in enumerate(parsed):
                if observed is not None:
                    if record := slots.get(position):
                        unchanged.append((at, previous_positions[record]))
                    at += 1

        current = iter(assign_source_records(flat, prior, mint=mint, unchanged_slots=unchanged))
        for group, parsed in zip(groups, observations, strict=True):
            ids = []
            for observed in parsed:
                record = next(current) if observed is not None else None
                if record is not None:
                    assigned.append(record)
                ids.append(record.record_id if record is not None else None)
            group["identity_records"] = ids
    return tuple(assigned)


def manifest(records, queue_items, input_revision):
    return dict(schema=IDENTITY_SCHEMA, producer_version=PRODUCER, input_revision=input_revision,
                source_records=[_source_row(row) for row in records],
                queue_items=[dict(item_id=item.item_id, members=list(item.members),
                                  merge_version=item.merge_version, content_revision=item.content_revision)
                             for item in queue_items], vouchers=[])


def in_parser_order(printed_rows, parsed_transactions):
    """Attach each printed occurrence to its line before consuming Beancount's date order."""
    lines = [txn.meta["lineno"] for txn in parsed_transactions]
    rows_by_line = dict(zip(sorted(lines), printed_rows, strict=True))
    return [rows_by_line[line] for line in lines]


def aggregate_memberships(document, txns):
    aggregate = document["identity_bindings"]["aggregate"]
    result = []
    for row, txn in zip(aggregate, txns, strict=True):
        if row["content_revision"] != transaction_revision(txn):
            raise ValueError("source member bindings differ from the extracted content")
        result.append(row["members"])
    return result


def published_memberships(root, month, path, txns, *, source_reads):
    from core.contracts.source_evidence import error

    expected = Path(root) / "ledger" / f"extracted-{month}.bean"
    if Path(path).resolve() != expected.resolve():
        return None
    document = source_reads.read_index(root, month)
    if document is None or document["version"] != 2:
        return None
    try:
        if document.get("aggregate") != source_reads.aggregate_digest(root, month):
            raise ValueError("different extracted content digest")
        return aggregate_memberships(document, txns)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise error("识别结果与来源身份依据不一致，请重新识别。", code="source_identity_conflict") from exc
