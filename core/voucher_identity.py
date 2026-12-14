"""Versioned voucher evidence inside the ordinary apply transaction's month block."""
from dataclasses import asdict
import json
from pathlib import Path
import uuid

from core.journal.core.data import Transaction

from core.contracts import operation_paths
from core.contracts.month_files import AUTO_MARK_IN, AUTO_MARK_OUT
from core.contracts.errors import CorrectionError
from core.contracts.identity import QueueItemKey, VoucherKey, validate_manifest
from core.source_identity_index import MERGE_VERSION, new_queue_id, revision, transaction_revision
from core.source_membership import members


PREFIX = ";; ledger-voucher-identity: "
SCHEMA = "ledger.voucher-posting.v1"


def _bad():
    return CorrectionError("入账凭证与持久身份依据不一致，请核对本期账簿。", code="voucher_identity_conflict", status=409)


def _block(path, month):
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return None
    head = AUTO_MARK_IN.format(month=month).split("（", 1)[0]
    tail = AUTO_MARK_OUT.format(month=month)
    positions = [index for index, line in enumerate(lines) if line.startswith(PREFIX)]
    if not positions:
        return None
    starts = [i for i, line in enumerate(lines) if line.startswith(head)]
    ends = [i for i, line in enumerate(lines) if line.startswith(tail)]
    if len(positions) != 1 or len(starts) != 1 or len(ends) != 1 or not starts[0] < positions[0] < ends[0]:
        raise _bad()
    start, end, position = starts[0], ends[0], positions[0]
    if position != end - 1:
        raise _bad()
    try:
        document = json.loads(lines[position][len(PREFIX):])
        if document.get("schema") != SCHEMA or document.get("owner_month") != month:
            raise ValueError("unsupported posting identity")
        if document.get("block_revision") != revision("\n".join(lines[start+1:position])):
            raise ValueError("auto block changed")
    except (AttributeError, TypeError, ValueError) as exc:
        raise _bad() from exc
    return start + 1, end + 1, document


def _posted(path, first, last, entries):
    canonical = path.resolve()
    result = {}
    for txn in entries:
        if not isinstance(txn, Transaction):
            continue
        meta = txn.meta or {}
        filename, line = meta.get("filename"), meta.get("lineno")
        if not filename or not isinstance(line, int) or not first < line < last:
            continue
        if Path(filename).resolve() == canonical:
            if line - first in result:
                raise _bad()
            result[line - first] = txn
    return result


def read_posted(root, month, entries=None, *, queries):
    """Read an exact physical or frozen posted artifact. V1 has no extra identity."""
    path = operation_paths.month_file(root, month)
    block = _block(path, month)
    if block is None:
        return None
    first, last, document = block
    if entries is None:
        entries = queries.load(root).entries
    posted = _posted(path, first, last, entries)
    result = {}
    ids = set()
    try:
        for row in document["postings"]:
            key = VoucherKey(**row["voucher"])
            queue_key = QueueItemKey(**row["queue_item"])
            offset = row["offset"]
            source_members = row["members"]
            txn = posted[offset]
            if (type(offset) is not int or offset in result or key.voucher_id in ids
                    or key.source != "bill" or key.month != txn.date.strftime("%Y-%m")
                    or key.queue_item_id != queue_key.item_id or not isinstance(source_members, list)
                    or not source_members or source_members != sorted(set(source_members))
                    or queue_key.members != tuple(source_members)
                    or any(not isinstance(member, str) or not member for member in source_members)
                    or key.content_revision != transaction_revision(txn)):
                raise ValueError("posting identity does not match booked data")
            ids.add(key.voucher_id)
            result[offset] = (key, tuple(source_members))
        if result.keys() != posted.keys():
            raise ValueError("posted bill identities are incomplete")
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad() from exc
    return document


def build_comment(path, month, txns, rendered_txns, body, entries, source_index, previous):
    """Bind IDs to the transactions the real Beancount loader just validated."""
    if source_index is None or source_index["version"] != 2:
        if previous is not None:
            raise _bad()
        return None
    source = validate_manifest(source_index["identity_manifest"])
    source_ids = {row.record_id for row in source.source_records}
    queue_by_members = {item.members: item for item in source.queue_items}
    channels = {key: bundle.get("descriptor", {}).get("channel_id")
                for key, bundle in source_index.get("sources", {}).items()}
    member_channel = {row.record_id: channels.get(row.source_instance_id) for row in source.source_records}
    prior_rows = {tuple(row["members"]): row["voucher"] for row in (previous or {}).get("postings", [])}

    lines = path.read_text(encoding="utf-8").splitlines()
    marker = AUTO_MARK_IN.format(month=month).split("（", 1)[0]
    end_marker = AUTO_MARK_OUT.format(month=month)
    start = [offset for offset, line in enumerate(lines, 1) if line.startswith(marker)]
    end = [offset for offset, line in enumerate(lines, 1) if line.startswith(end_marker)]
    if len(start) != 1 or len(end) != 1:
        raise _bad()
    posted = _posted(path, start[0], end[0], entries)
    offset = 2  # The marked block has a blank line before its first transaction.
    bindings = []
    for txn, text in zip(txns, rendered_txns, strict=True):
        actual = posted.get(offset)
        population = members(txn)
        if actual is None or not population or not set(population) <= source_ids:
            raise _bad()
        prior = prior_rows.get(population)
        queue_key = queue_by_members.get(population)
        if queue_key is None:


            queue_id = (prior or {}).get("queue_item_id") or new_queue_id()
            queue_key = QueueItemKey(queue_id, population, MERGE_VERSION, transaction_revision(txn))
        queue_id = queue_key.item_id
        voucher_id = (
            prior["voucher_id"] if prior and prior["queue_item_id"] == queue_id
            else "vo-" + uuid.uuid4().hex
        )
        channel_pair = [member_channel[rid] for rid in population]
        wise_topup = (channel_pair.count("wise") == 1 and (txn.meta or {}).get("wise_topup_pair") is True)
        if (not prior and len(population) == 2 and (channel_pair.count("n26") == 1 or wise_topup)
                and (txn.meta or {}).get("merged_round") == "transfer"):
            # Either source can have been posted first. A unique, unchanged source
            # member of that original voucher now has one corroborating bank receipt.
            originals = [prior_rows[(member,)] for member in population if (member,) in prior_rows]
            if wise_topup and len(originals) == 2:
                wallet = next(member for member in population if member_channel[member] == "wise")
                originals = [prior_rows[(wallet,)]]
            if len(originals) == 1 and originals[0]["month"] == actual.date.strftime("%Y-%m"):
                voucher_id = originals[0]["voucher_id"]
        key = VoucherKey(voucher_id, actual.date.strftime("%Y-%m"), "bill",
                         transaction_revision(actual), queue_id)
        bindings.append(dict(offset=offset, voucher=asdict(key), queue_item=asdict(queue_key),
                             members=list(population)))
        offset += text.count("\n") + 2  # Each formatted directive has one separator line.
    if len(bindings) != len(posted) or len({row["voucher"]["voucher_id"] for row in bindings}) != len(bindings):
        raise _bad()
    document = dict(schema=SCHEMA, owner_month=month, source_revision=source.input_revision,
                    block_revision=revision("\n".join(["", *body])), postings=bindings)
    return PREFIX + json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def period_identity(root, month, archive=None, *, queries):
    """Return current/archive source identity and independently verified posted evidence."""
    if archive is not None:
        from core.contracts import archive_paths
        queries.report_files.assert_archive_available(root, month, archive)
        root = archive_paths.inputs_root(root, month, archive)
    source = queries.correction_facts.source_identity(root, month)
    source = source["identity_manifest"] if source and source["version"] == 2 else None
    posted = read_posted(root, month, queries=queries)
    combined = None
    if source and posted and source["input_revision"] == posted["source_revision"]:
        items = {item["item_id"]: item for item in source["queue_items"]}
        for row in posted["postings"]:
            key = row["queue_item"]
            existing = items.get(key["item_id"])
            if existing is not None and existing != key:
                raise _bad()
            items[key["item_id"]] = key
        combined = {**source, "queue_items": list(items.values()),
                    "vouchers": [row["voucher"] for row in posted["postings"]]}
        validate_manifest(combined)
    return dict(source=source, posted=posted, manifest=combined, aligned=combined is not None)


def for_reference(root, ref, txn, *, queries):
    if ref["stage"] != "posted" or ref["source"] != "bill":
        return None
    if archive := ref.get("archive"):
        from core.contracts import archive_paths
        root = archive_paths.inputs_root(root, ref["month"], archive)
    owner_month = ref.get("source_month") or ref["month"]
    path = operation_paths.month_file(root, owner_month)
    block = _block(path, owner_month)
    if block is None:
        return None
    posted = read_posted(root, owner_month, queries=queries)
    meta = txn.meta or {}
    filename, line = meta.get("filename"), meta.get("lineno")
    if not filename or not isinstance(line, int) or Path(filename).resolve() != path.resolve():
        return None
    row = next((item for item in posted["postings"] if item["offset"] == line - block[0]), None)
    if row is None or row["voucher"]["content_revision"] != transaction_revision(txn):
        raise _bad()
    return dict(voucher=row["voucher"], queue_item=row["queue_item"],
                source_revision=posted["source_revision"], owner_month=owner_month)


def current_posting(root, previous, *, queries):
    owner_month = previous["owner_month"]
    path = operation_paths.month_file(root, owner_month)
    block = _block(path, owner_month)
    if block is None:
        return None
    posting = read_posted(root, owner_month, queries=queries)
    wanted = previous["voucher"]["voucher_id"]
    row = next((row for row in posting["postings"] if row["voucher"]["voucher_id"] == wanted), None)
    if row is None:
        return None
    return row["voucher"]["month"], path.resolve(), block[0] + row["offset"]
