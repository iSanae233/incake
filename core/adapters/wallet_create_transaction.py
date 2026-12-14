"""Durable, explicitly owned storage for one wallet creation transaction."""
import base64
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from core.adapters.root_lock import is_held
from core.contracts.account_record_paths import WALLET_CREATE_JOURNAL as JOURNAL
from core.contracts.errors import WalletError


FILES = ('accounts.bean', 'config/setup.yaml', 'config/accounts-registry.yaml')
OUTCOMES = 'config/.wallet-create-results.json'


def revision(root):
    digest = hashlib.sha256()
    digest.update(str(Path(root).resolve()).encode())
    for name in (*FILES, 'config/deleted-accounts.yaml','config/policy.yaml','config/wallet-funding.json'):
        p = Path(root)/name
        data = p.read_bytes() if p.exists() else None
        digest.update(json.dumps([name, data is not None]).encode())
        if data is not None:
            digest.update(len(data).to_bytes(8, 'big'))
            digest.update(data)
    return digest.hexdigest()


def _atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name+'.', suffix='.part', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _json(path, default):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else default


def _require_lock(root):
    if not is_held(os.path.normcase(str(root.resolve()))):
        raise WalletError("账户操作缺少当前账本的持久锁，请从账户入口重试", "account_id", 409)


def recover(root, *, write_bytes=_atomic):
    """A later explicit write rolls back an interrupted, uncommitted create."""
    root = Path(root)
    _require_lock(root)
    journal = root/JOURNAL
    if not journal.exists():
        return
    doc = _json(journal, {})
    outcomes = _json(root/OUTCOMES, {})
    committed = outcomes.get(doc['key'], {}).get('fingerprint') == doc['fingerprint']
    if not committed:
        for name, data in doc['before'].items():
            p = root/name
            if data is None:
                p.unlink(missing_ok=True)
            else:
                write_bytes(p, base64.b64decode(data))
    journal.unlink()


class WalletCreateFiles:
    revision = staticmethod(revision)

    def __init__(self, root, write_bytes):
        self.root = Path(root)
        self.write_bytes = write_bytes

    def recover(self):
        recover(self.root, write_bytes=self.write_bytes)

    def outcomes(self):
        return _json(self.root / OUTCOMES, {})

    @contextmanager
    def stage(self):
        with tempfile.TemporaryDirectory(prefix="ledger-wallet-plan-") as directory:
            root = Path(directory)
            for name in (*FILES, "config/deleted-accounts.yaml"):
                path = self.root / name
                if path.exists():
                    (root / name).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, root / name)
            yield root

    def collect(self, stage):
        return {name: (stage / name).read_bytes() for name in FILES}

    def commit(self, expected_revision, key, fingerprint, outcomes, targets, response):
        root = self.root
        _require_lock(root)
        if revision(root) != expected_revision:
            raise WalletError("账户列表已有变化，请刷新后重试", "revision", 409)
        before = {
            name: base64.b64encode((root / name).read_bytes()).decode()
            if (root / name).exists() else None for name in FILES
        }
        journal = dict(key=key, fingerprint=fingerprint, before=before)
        self.write_bytes(root / JOURNAL, json.dumps(journal).encode())
        try:
            for name, data in targets.items():
                self.write_bytes(root / name, data)
            # The revision covers the account files, excluding this result record.
            response["revision"] = revision(root)
            outcomes[key] = dict(fingerprint=fingerprint, response=response, root_scope=str(root.resolve()))
            self.write_bytes(root / OUTCOMES, json.dumps(outcomes, ensure_ascii=False).encode())
        except Exception:
            self.recover()
            raise
        (root / JOURNAL).unlink(missing_ok=True)
