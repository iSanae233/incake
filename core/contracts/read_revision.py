""
from hashlib import sha256
import json

from core.contracts.storage_values import observed_dependencies


def revision(observations):
    """Stable across warm reads and unrelated filesystem metadata."""
    facts = set()
    for item in observed_dependencies(observations):
        ref = item.ref
        facts.add((
            item.kind, ref.physical_path, ref.logical_path or "", item.revision.kind,
            item.revision.content_revision or "", item.pattern or "",
            tuple((member.name, member.kind) for member in item.members),
        ))
    return sha256(json.dumps(sorted(facts), ensure_ascii=False,
                             separators=(",", ":")).encode("utf-8")).hexdigest()
