""
from collections import defaultdict
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

from core import account_identity
from core.adapters.statement_header import debit_card_tail
from core.adapters.upload_files import upload_receipts, visible_files
from core.application import account_source_selection as setup, channel_catalogue as channels
from core.contracts.statement_csv import MISMATCH, REASSIGN, StatementError, cash_account, rows

DUPLICATE = '同一账户有多份结单或同一原件重复出现。请先保留原件，核实账户后移除重复文件。'


def statement_owners(assets, index):
    owners = {}
    for asset in assets:
        cid = asset['channel']
        if not (channels.by_id(cid) or {}).get('account_statement'):
            continue
        row = index.get(setup.instance_key(asset))
        if row and row['status'] != 'deleted':
            accounts = setup.asset_accounts(asset)
            if accounts:
                owners[cid, row['id']] = accounts[0]
    return owners


@dataclass
class Statements:
    # Both spellings (original channel-wide or account-specific) fill one slot.
    bound: dict = field(default_factory=dict)
    errors: dict = field(default_factory=dict)
    summaries: dict = field(default_factory=dict)

    def target(self, channel, month, account_id, multiple):
        key = channel['id'], account_id
        for name, owner in self.bound.items():
            if key == owner:
                return Path(name).with_suffix(channel['ext'][0]).name
        if multiple:
            return channels.statement_target(channel, month, account_id)
        return channels.target_name(channel, month)


def _resolve(path, cid, owners, receipts, content, digest, recorded):
    identity = channels.statement_identity(path.name)
    if receipts is None:
        raise StatementError(REASSIGN)
    receipt = receipts.get(path.name, {})
    if not isinstance(receipt, dict) or (path.name in receipts and (
            receipt.get('sha256') != digest or receipt.get('size') != len(content))):
        raise StatementError(REASSIGN)
    account_id = receipt.get('source_account_id')
    if identity:
        if account_id is not None and account_id != identity[1]:
            raise StatementError(REASSIGN)
        account_id = identity[1]
    candidates = {aid: account for (provider, aid), account in owners.items() if provider == cid}
    if not candidates and account_id is None and 'source_account' not in receipt:
        # Unbound legacy sources (e.g. manual CSV ledgers) have no bank slot.
        return None
    if account_id is not None and (not isinstance(account_id, str) or account_id not in candidates):
        raise StatementError(REASSIGN)
    actual = None
    if path.suffix.lower() == '.csv':
        actual = cash_account(rows(content))
    elif account_id is None:
        if tail := debit_card_tail(cid, content):
            actual = setup.asset_accounts(dict(channel=cid, tail=tail))[0]
    elif 'source_account' not in receipt:
        # Older receipts only stored an id. A freshly generated id can come
        # from setup order and cannot prove which card held it in the past.
        if recorded.get((cid, account_id)) != candidates[account_id]:
            raise StatementError(REASSIGN)
    if account_id is None:
        # Missing receipts require positive evidence from the original itself.
        matches = [aid for aid, account in candidates.items() if account == actual]
        if len(matches) != 1:
            raise StatementError(REASSIGN)
        account_id, = matches
    if actual is not None and candidates[account_id] != actual:
        raise StatementError(MISMATCH)
    if receipt.get('source_account', candidates[account_id]) != candidates[account_id]:
        raise StatementError(REASSIGN)
    return cid, account_id


def inspect_month(root, month, owners=None, *, paths=None):
    if not channels.MONTH_RE.fullmatch(str(month)):
        raise StatementError(REASSIGN)
    if owners is None:
        index = account_identity.index_by_instance(account_identity.generate(root))
        owners = statement_owners(setup.valid_assets(root), index)
    folder = Path(root).resolve() / 'imports' / month
    result = Statements()
    if folder.resolve() != folder:
        raise StatementError(REASSIGN)
    receipts = upload_receipts(folder)
    recorded = None
    copies = defaultdict(list)
    for path in visible_files(folder) if paths is None else paths:
        channel, _ = channels.owner_of(path.name)
        if channel is None and path.name.startswith('csv_') and channels.statement_identity(path.name):
            # Only a retained, fully verified original can re-enter this branch.
            # read_statement below checks the pinned account, month, bytes and receipt.
            provider, owner, _ = channels.statement_identity(path.name)
            receipt = (receipts or {}).get(path.name)
            if isinstance(receipt, dict) and receipt.get('source_account_id') == owner:
                channel = dict(id=provider, community_csv=True, ext=['.csv'])
        if (channel or {}).get('community_csv'):
            from core.community_statements import read_statement

            try:
                identity = channels.statement_identity(path.name)
                if not identity or identity[2] != month or path.is_symlink():
                    raise StatementError(REASSIGN)
                provider, account_id, _ = identity
                if path.name != channels.statement_target(channel, month, account_id):
                    raise StatementError(REASSIGN)
                binding, _, summary = read_statement(root, month, provider, account_id, path)
                if binding["provider"] != provider or binding["account_id"] != account_id:
                    raise StatementError(REASSIGN)
                result.bound[path.name] = (provider, account_id)
                result.summaries[path.name] = summary
                copies["community_csv", summary["file_sha256"]].append(path.name)
            except StatementError as exc:
                result.errors[path.name] = str(exc)
            except OSError:
                result.errors[path.name] = REASSIGN
            continue
        if not (channel or {}).get('account_statement'):
            # A detached mapping must not turn a pinned original into an
            # unclassified file that could bypass the statement checks.
            receipt = (receipts or {}).get(path.name)
            if isinstance(receipt, dict) and "statement_summary" in receipt:
                result.errors[path.name] = REASSIGN
            continue
        try:
            if channels.filename_month(path.name) != month:
                raise StatementError('结单月份与所在目录不符，请在正确月份重新上传。')
            if path.is_symlink():
                raise StatementError(REASSIGN)
            content = path.read_bytes()
            digest = sha256(content).hexdigest()
            copies[channel['id'], digest].append(path.name)
            if recorded is None and path.suffix.lower() == '.pdf':
                saved = account_identity.load(root)
                recorded = statement_owners([r['source'] for r in saved if r['source'].get('channel')],
                                            account_identity.index_by_instance(saved))
            key = _resolve(path, channel['id'], owners, receipts, content, digest, recorded)
            if key:
                result.bound[path.name] = key
                copies[key].append(path.name)
        except StatementError as exc:
            result.errors[path.name] = str(exc)
        except OSError:
            result.errors[path.name] = REASSIGN
    for names in copies.values():
        if len(names) > 1:
            for name in names:
                result.errors[name] = DUPLICATE
                result.bound.pop(name, None)
                result.summaries.pop(name, None)
    return result


def statement_account(config, provider, filepath, fallback=None, *, account_id=None):
    """Re-check the original for importer calls, including reads outside the upload API."""
    path = Path(filepath)
    config = config or {}
    root = config.get('_ledger_root')
    channel, _ = channels.owner_of(path.name)
    if not (channel or {}).get('account_statement'):
        if account_id or (provider and root and any(cid == provider for cid, _ in config.get('statement_owners', {}))):
            raise StatementError(REASSIGN)
        return fallback
    if not root:
        # Standalone parsers have no upload directory. Never let a bound
        # filename silently fall back to a channel-wide default.
        identity = channels.statement_identity(path.name)
        if not identity and not account_id:
            return fallback
        key = (provider or channel['id'], account_id or identity[1])
        target = config.get('statement_owners', {}).get(key)
        if not target or not identity or key != identity[:2]:
            raise StatementError(REASSIGN)
        return target
    cid = channel['id']
    month = channels.filename_month(path.name)
    if (provider and provider != cid) or (config.get('_statement_month') or month) != month:
        raise StatementError(REASSIGN)
    if path.parent.resolve() != Path(root).resolve() / 'imports' / month:
        raise StatementError(REASSIGN)
    owners = config.get('statement_owners', {})
    statements = inspect_month(root, month, owners)
    if path.name in statements.errors:
        raise StatementError(statements.errors[path.name])
    key = statements.bound.get(path.name)
    if not key and any(bank == cid for bank, _ in owners):
        raise StatementError(REASSIGN)
    if account_id and key != (cid, account_id):
        raise StatementError(REASSIGN)
    return owners[key] if key else fallback
