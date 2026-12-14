""
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path

from core import read_context
from core.adapters.json_files import atomic_json
from core.contracts import archive_paths
from core.contracts.errors import RefundLinkError
from core.contracts.legacy_hash import correction_digest


def _location(root, month, archive):
    edition = archive_paths.archive_dir(root, month, archive)
    return edition / archive_paths.MANIFEST, Path(root) / 'archive_context' / month / archive / 'refunds.json'


def _checked(path, manifest_hash):
    try:
        encoded = read_context.file_bytes(path)
    except FileNotFoundError:
        return {}, None
    try:
        envelope = json.loads(encoded)
        proofs = envelope['proofs']
        if (isinstance(proofs, dict) and envelope['manifest_sha256'] == manifest_hash
                and envelope['proofs_sha256'] == correction_digest(proofs)):
            return proofs, encoded
    except (TypeError, KeyError, ValueError):
        pass
    raise RefundLinkError('冻结原凭证证明校验未通过，请保留现有资料', 'refund.original', 'refund_source_stale')


def read_proofs(root, month, archive):
    manifest, path = _location(root, month, archive)
    if read_context.path_kind(path) == 'missing':
        return {}
    proofs, _ = _checked(path, sha256(read_context.file_bytes(manifest)).hexdigest())
    return proofs


@contextmanager
def extend_proofs(root, month, archive):
    manifest, path = _location(root, month, archive)
    manifest_hash = sha256(read_context.file_bytes(manifest)).hexdigest()
    proofs, before = _checked(path, manifest_hash)
    initial = correction_digest(proofs)
    yield proofs
    result = correction_digest(proofs)
    if result != initial:
        _, current = _checked(path, manifest_hash)
        if current != before or sha256(read_context.file_bytes(manifest)).hexdigest() != manifest_hash:
            raise RefundLinkError('保留版本的退款依据已有变化，请重新核查', 'refund.original', 'refund_source_stale')
        atomic_json(path, dict(manifest_sha256=manifest_hash, proofs_sha256=result, proofs=proofs))
