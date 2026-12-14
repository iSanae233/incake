"""Store exact linked voucher evidence under its physical accounting root."""
from pathlib import Path

from core.adapters.json_files import atomic_json, read_json
from core.adapters.root_lock import locked_workspace
from core.contracts.legacy_hash import correction_digest


SAVED = 'evidence/correction-voucher-proofs.json'


def proof_record(root, owner):
    return read_json(Path(root)/SAVED,{}).get(owner)


def remember_proof(root, owner, proof):
    """Record one linked voucher without discarding other retained evidence."""
    with locked_workspace(root) as physical:
        path = physical/SAVED
        document = read_json(path,{})
        document[owner] = dict(proof=proof,sha256=correction_digest(proof))
        atomic_json(path,document)
