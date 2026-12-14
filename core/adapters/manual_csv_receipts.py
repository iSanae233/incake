"""Manual CSV intents and read-only recovery evidence on one physical ledger."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from core.adapters import correction_draft_store, manual_voucher_publication, storage_atomic
from core.adapters.root_lock import locked_workspace
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import correction_digest


def fingerprint(value):
    return sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',', ':')).encode()).hexdigest()


class Receipts:
    """Only digest paths under the locked physical book. Never retain uploaded filenames."""
    def __init__(self, root, key):
        self.root = Path(root).resolve()
        self.path = self.root / "corrections" / "manual-csv" / (key + ".json")

    def find_draft(self, key):
        # Recovery is read-only even if the response was lost directly after
        # draft creation, before we could record the returned correction ID.
        return next((d['id'] for d in correction_draft_store.owned_drafts(self.root)
                     if d.get('_create_key') == key), None)

    def _check(self):
        p = self.path
        if (p.resolve() != p or p.is_symlink() or
                (p.exists() and (not p.is_file() or p.stat().st_nlink != 1))):
            raise CorrectionError("批次回执路径异常，请检查账本。", code="batch_storage", status=409)

    def read(self):
        self._check()
        if not self.path.exists():
            return None
        try:
            data = json.loads(self.path.read_bytes())
            if (not isinstance(data, dict) or data.get('version') not in (1,2)
                    or data.get('batch_id') != self.path.stem
                    or data.get('mode') not in ('post','correction')
                    or not isinstance(data.get('operations'),list) or not data['operations']
                    or not isinstance(data.get('decisions'),list)
                    or not isinstance(data.get('preview_token'),str)
                    or not isinstance(data.get('reason'),str)
                    or type(data.get('complete')) is not bool
                    or data.pop('checksum', None) != fingerprint(data)):
                raise ValueError
            return data
        except ValueError:
            raise CorrectionError("批次回执无法核验，请检查账本。", code="batch_storage", status=409) from None

    def previous(self, scope):
        """Never enumerate other books, and never present unscoped legacy receipts."""
        self._check()
        for path in self.path.parent.glob('*.json'):
            if path == self.path or not re.fullmatch('[a-f0-9]{64}', path.stem):
                continue
            data = Receipts(self.root, path.stem).read()
            if data and data.get('scope') == scope and data['mode'] == 'post':
                yield data

    def save(self, value):
        self._check()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._check()
        serialized = json.dumps(dict(value, checksum=fingerprint(value)), ensure_ascii=False, sort_keys=True)
        storage_atomic.replace_bytes(self.path, serialized.encode(),
                                     mode_policy="preserve-posix" if sys.platform == "darwin" else "legacy-temp",
                                     sync_directory=sys.platform == "darwin")


def _published(root, operations, index, month):
    """A lost aggregate acknowledgement may be proved by the original individual vouchers."""
    if not manual_voucher_publication.month_included(root, month):
        return False
    seen = set()
    for op in operations:
        receipt = manual_voucher_publication.read_create(root, correction_digest(op['operation_id']))
        if not receipt or receipt['request'] != correction_digest(op['entry']):
            return False
        mid = receipt['entry_id']
        original = index.get(mid)
        if (mid in seen or not original or original['month'] != month
                or correction_digest(original['chunk']) != receipt['voucher_hash']):
            return False
        seen.add(mid)
    return True


def pending_targets(root, month, *, queries):
    """Return first unresolved periods affecting these balances, including carry-forward."""
    folder = Path(root).resolve() / 'corrections' / 'manual-csv'
    if folder.resolve() != folder or folder.is_symlink():
        raise CorrectionError("批次回执路径异常，请检查账本。", code="batch_storage", status=409)
    if not folder.exists():
        return {}
    pending = {}
    with locked_workspace(root) as physical:
        index = None
        try:
            for path in folder.iterdir():
                if not re.fullmatch('[a-f0-9]{64}[.]json', path.name):
                    continue
                record = Receipts(physical, path.stem).read()
                if not record or record['mode'] != 'post' or record['complete']:
                    continue
                operations = record['operations']
                periods = {op['entry']['date'][:7] for op in operations}
                if len(periods) != 1:
                    raise ValueError()
                period, = periods
                if period > month:
                    continue
                if index is None:
                    index = queries.entry_files.manual_index(physical)
                if _published(physical, operations, index, period):
                    continue
                for op in operations:
                    entry = op['entry']
                    for side in ('debit','credit'):
                        key = (entry[side]['account'], entry['currency'])
                        pending[key] = min(period, pending.get(key, period))
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise CorrectionError('无法核实补记批次，请先核对回执。',code='batch_storage',status=409) from exc
    return pending
