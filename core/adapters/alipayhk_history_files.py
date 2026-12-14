"""Read the prior wallet statements consumed by AlipayHK reconciliation."""
from datetime import timedelta
import hashlib
from pathlib import Path

from core.contracts.source_formats import wallet_filename, window


def _preceding_month(month):
    first, _ = window(month)
    last = first - timedelta(days=1)
    return f"{last.year:04d}-{last.month:02d}"


def prior_wallet_instance_paths(root, month):
    folder = Path(root) / 'imports' / _preceding_month(month)
    return sorted(p for p in folder.glob('alipayhk-wallet-*') if p.is_file()
                  and wallet_filename(p.name))


def prior_legacy_wallet_paths(root, month):
    """The previous month's original wallet PDFs, including an empty-set change."""
    if not root or not month:
        return []
    folder = Path(root) / "imports" / _preceding_month(month)
    return sorted(p for p in folder.glob("alipayhk-*.pdf") if p.is_file()
                  and not p.name.lower().startswith('alipayhk-wallet-'))


def wallet_evidence_accounts(root, month, prior_paths):
    ids = {wallet_filename(path.name)['account_id'] for path in prior_paths}
    for path in (Path(root) / 'imports' / month).glob('*'):
        identity = wallet_filename(path.name)
        if identity:
            ids.add(identity['account_id'])
    return ids


def wallet_history_digests(root, paths, *, prefix=''):
    owned = Path(root).resolve() if paths else None
    findings = {}
    for candidate in paths:
        path = Path(candidate)
        if not path.resolve().is_relative_to(owned):
            raise ValueError("wallet history is outside the selected ledger")
        findings[prefix + path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return findings
