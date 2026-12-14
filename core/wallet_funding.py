"""Per-book funding relationships and evidence-bound choices. No inferred cash legs."""
from collections import Counter
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
import re

from core.adapters.json_files import atomic_json, read_json
from core.application import channel_catalogue, account_source_selection as selection
from core.contracts.errors import WalletError
from core.contracts.period import correction_month
from core.contracts.source_evidence import digest
from core.contracts.source_formats import window

CONFIG = 'config/wallet-funding.json'
SHOT = 'wechathk_shots'


def _path(root, relative):
    path = Path(root) / relative
    if path.resolve() != Path(root).resolve() / relative:
        raise WalletError('付款账户资料路径无效', 'funding', 409)
    return path


def _read(root, relative):
    if root is None:
        return {}
    try:
        doc = read_json(_path(root, relative), {'version': 1, 'records': {}})
        if isinstance(doc, dict) and doc.get('version') == 1 and isinstance(doc.get('records'), dict):
            return doc['records']
    except ValueError:
        pass
    raise WalletError('付款账户资料无法读取，请恢复原文件', 'funding', 409)


def links(root):
    records = _read(root, CONFIG)
    for targets in records.values():
        if not isinstance(targets, list) or any(
                not isinstance(item, dict) or set(item) != {'account_id', 'account'}
                or not all(isinstance(v, str) and v for v in item.values()) for item in targets):
            raise WalletError('付款账户关联无效', 'funding', 409)
    return records


def directory(root, rows, choices):
    """Choices and saved selections have stable owner and balance identities."""
    saved = links(root)
    wallets = []
    assets = {selection.instance_key(a): a for a in selection.valid_assets(root)}
    for row in rows:
        source = row['source']
        asset = assets.get(selection.instance_key(source))
        if row['status'] != 'active' or not asset:
            continue
        channel = channel_catalogue.by_id(asset['channel']) or {}
        if channel.get('funding_mode'):
            wallets.append((row['id'], row['name'], channel, asset))
    for channel in channel_catalogue.enrichment_channels():
        if channel.get('funding_mode'):
            wallets.append((channel['id'], channel.get('wallet_name', channel['name']), channel, {}))
    result = []
    for key, label, channel, asset in wallets:
        mode = channel['funding_mode']
        options = []
        for row in choices:
            if row['account_id'] == key:
                continue
            provider = channel_catalogue.by_id(row['channel']) or {}
            if provider.get('community_csv') and (channel['id'] != 'alipayhk' or mode != 'settlement'):
                continue
            if mode == 'screenshot' and row['channel'] not in channel['enriches']:
                continue
            if mode in ('card', 'topup') and not provider.get('bank_funding'):
                continue
            for sub in row['sub_accounts']:
                if channel.get('funding_currency') and channel['funding_currency'] not in sub['currencies']:
                    continue
                title = row['name']
                if len(row['sub_accounts']) > 1:
                    title += ' ' + sub['name']
                options.append(dict(account_id=row['account_id'], account=sub['account'], name=title))
        if mode == 'card':
            from core.instance_config import _ledger_card_rows
            manual = {a for a, _ in _ledger_card_rows(root)}
            for owner in rows:
                if owner['status'] != 'active' or owner['source'].get('kind') != 'manual':
                    continue
                for account in owner['beancount_accounts']:
                    if account in manual:
                        options.append(dict(account_id=owner['id'], account=account, name=owner['name']))
        counts = Counter(item["name"] for item in options)
        for item in options:
            if counts[item["name"]] > 1:
                item["name"] += " " + item["account_id"]
        if not options and key not in saved and mode != 'settlement':
            continue
        selected = saved.get(key)
        if selected is None:
            selected = [dict(account_id=item['account_id'], account=item['account']) for item in options
                        if asset.get('funding_account_id') == item['account_id']
                        and asset.get('funding_sub_account') in (None, '', item['account'])]
        can_auto = mode != 'settlement' or not selection.is_wallet_instance(asset)
        result.append(dict(id=key, name=label, name_en=channel.get("wallet_name_en"),
                           mode=mode, options=options, selected=selected, can_auto=can_auto,
                           automatic=key not in saved and not selected and can_auto))
    return result


def update(root, body, current, revision):
    if not isinstance(body, dict) or set(body) != {'revision', 'wallet_id', 'targets'}:
        raise WalletError('请选择钱包和付款账户', 'funding')
    if body['revision'] != revision:
        raise WalletError('账户资料已更新，请刷新后重试', 'revision', 409)
    wallet = next((w for w in current if w['id'] == body['wallet_id']), None)
    targets = body['targets']
    if wallet and wallet["can_auto"] and targets is None:
        saved = links(root)
        saved.pop(wallet['id'], None)
        atomic_json(_path(root, CONFIG), dict(version=1, records=saved))
        return
    if not wallet or not isinstance(targets, list):
        raise WalletError('钱包不可用，请刷新后重试', 'wallet_id')
    allowed = [dict(account_id=x['account_id'], account=x['account']) for x in wallet['options']]
    if any(item not in allowed for item in targets) or len({x['account'] for x in targets}) != len(targets):
        raise WalletError('请重新选择有效的付款账户', 'targets')
    saved = links(root)
    saved[wallet['id']] = sorted(targets, key=lambda x: x['account'])
    atomic_json(_path(root, CONFIG), dict(version=1, records=saved))


def _relative(month):
    return f'evidence/wallet-choices/{correction_month(month)}.json'


def choices(root, month):
    return _read(root, _relative(month)) if root and month else {}


def dependencies(root, month):
    if not root or not month:
        return {}
    config, decisions = links(root), choices(root, month)
    return {k: digest(v) for k, v in (('@wallet/links', config), ('@wallet/choices', decisions)) if v}


def save_choice(root, month, body, report):
    token = body.get('choice') if isinstance(body, dict) else None
    if not isinstance(token, str) or not re.fullmatch('[0-9a-f]{64}', token):
        raise WalletError('请选择一笔候选流水', 'choice')
    if not any(c.get('choice') == token for issue in (report or {}).get('issues', [])
               for c in (issue.get('evidence') or {}).get('candidates', [])):
        raise WalletError('候选流水已变化，请重新核对', 'choice', 409)
    records = choices(root, month)
    records[token] = True
    path = _path(root, _relative(month))
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, dict(version=1, records=records))


def evidence_key(fact, entry, channel, owner=None):
    """Include non-display evidence in confirmation identity, not the DTO."""
    meta = entry.meta or {}
    return {**fact, 'channel': channel, 'owner': owner,
            'proof': {k: str(meta[k]) for k in ('source_provider', 'source_account_id', 'time', 'serial',
                                                'fx_amount', 'fx_ccy', 'source_sha256', 'source_row',
                                                'source_format_id') if k in meta}}


def resolve_edges(root, month, kind, wallets, banks, edges, *, require_confirmation=()):
    """Only an offered, still valid edge can constrain a match. Never break a tie by order."""
    if not root or not month or not edges:
        return {}, {}
    outgoing = Counter(w for w, _ in edges)
    incoming = Counter(b for _, b in edges)
    # Unique pairs need no decision and should not cause unrelated documents
    # to be opened. Keep every edge incident to either ambiguous endpoint.
    edges = [(w, b) for w, b in edges if w in require_confirmation or outgoing[w] > 1 or incoming[b] > 1]
    if not edges:
        return {}, {}
    bindings = links(root)
    owners = {}
    if kind in ('card', SHOT):
        from core.account_identity import generate
        owners = {a: r['id'] for r in generate(root) for a in r['beancount_accounts']}

    @lru_cache(None)
    def original(name):
        # Staged parses may use temporary paths. Only fingerprint the matching
        # book-local upload, never a path supplied by transaction metadata.
        if Path(name).suffix.lower() not in ('.pdf', '.csv', '.xlsx', '.png', '.jpg', '.jpeg'):
            return None
        period = _document(name)[2] or month
        if not re.fullmatch(r'[0-9]{4}-(?:0[1-9]|1[0-2])', period):
            return None
        path = _path(root, f'imports/{correction_month(period)}/{name}')
        if path.is_file():
            from core.adapters.read_storage import FileReadStorage, file_ref
            return FileReadStorage().read_blob(file_ref(path, root=root)).revision.content_revision
        return None

    def key(fact, wallet=False):
        value = dict(fact)
        value.pop('account_cn', None)  # display labels are not evidence
        source = dict(value.get('source') or {})
        context = source.get('row_context')
        if context and context.get('basis') == 'enrich_input_entries':
            # Array position is diagnostic only. Identical unlocated facts
            # cannot be selected by their order in this particular import.
            source['row_context'] = {'channel': context.get('channel')}
        value['source'] = source
        refs = value.get('refs') or [source.get('file') or '']
        files = [original(Path(ref).name) for ref in sorted(refs)]
        owner = fact.get('owner') or owners.get(fact.get('account'))
        if wallet:
            owner = SHOT if kind == SHOT else fact.get('wallet_id') or owners.get(fact.get('wallet_account'))
        targets = bindings.get(owner) if wallet else None
        return digest([value, files, owner, sorted(targets, key=lambda t: t['account']) if targets is not None else None])

    wk = {w: key(wallets[w], wallet=True) for w in {w for w, _ in edges}}
    bk = {b: key(banks[b]) for b in {b for _, b in edges}}
    wc, bc = Counter(wk.values()), Counter(bk.values())
    forward, reverse = {}, {}
    for w, b in edges:
        forward.setdefault(w, []).append(bk[b])
        reverse.setdefault(b, []).append(wk[w])
    directory = Path(root).resolve()
    identity = directory.stat()
    scope = [str(directory), identity.st_dev, identity.st_ino, month, kind]
    tokens = {(w, b): digest([scope, wk[w], bk[b], sorted(forward[w]), sorted(reverse[b])])
              for w, b in edges if wc[wk[w]] == bc[bk[b]] == 1}
    saved = choices(root, month)
    selected, used = {}, set()
    for (w, b), token in tokens.items():
        if saved.get(token) is not True:
            continue
        if w in selected or b in used:
            raise WalletError('同一笔流水有多项确认，请重新核对', 'choice', 409)
        selected[w] = b
        used.add(b)
    return selected, {(w, b): t for (w, b), t in tokens.items() if w not in selected and b not in used}


def statement_account(config, provider, filepath, fallback):
    identity = channel_catalogue.statement_identity(Path(filepath).name)
    if not identity:
        return fallback
    cid, account_id, _ = identity
    target = config.get("statement_owners", {}).get((cid, account_id))
    if not target or cid != provider:
        raise ValueError("结单所属账户与来源不一致，请重新选择")
    return target


def allowed_transfers(root, wallet_channel):
    config = links(root)
    if not config:
        return None
    from core.account_identity import generate
    owners = [r for r in generate(root) if r['source'].get('channel') == wallet_channel
              and r['status'] != 'deleted']
    if len(owners) != 1:
        return set() if owners else None
    targets = config.get(owners[0]['id'])
    return {t['account'] for t in targets} if targets is not None else None


def source_dependencies(channel_ids):
    providers = [channel_catalogue.by_id(cid) or {} for cid in channel_ids]
    bank = any(c.get("bank_funding") for c in providers)
    return (bank or any(c.get("funding_mode") == "settlement" for c in providers),
            bank or any(c.get("funding_mode") in ("screenshot", "card") for c in providers))


def shot_targets(root, rows, month=None, declared=None):
    selected = links(root).get(SHOT)
    if selected is not None:
        return selected
    from core.account_dates import declaration_in_month
    from core.adapters.account_declaration_file import list_accounts
    if declared is None:
        declared = {r['account']: r for r in list_accounts(root)}
    allowed = channel_catalogue.by_id(SHOT)['enriches']
    accounts = [(r['id'], a) for r in rows if r['source'].get('channel') in allowed
                for a in r['beancount_accounts']]
    if not accounts:
        return None
    return [dict(account_id=owner, account=a) for owner, a in accounts if a in declared
            and (not month or declaration_in_month(declared[a], month))
            and 'HKD' in (declared[a].get('currencies') or ['HKD'])]


@lru_cache(maxsize=256)
def _document(name):
    statement = channel_catalogue.statement_identity(name)
    if statement:
        return statement
    wallet = channel_catalogue.wallet_filename(name)
    if wallet:
        return wallet['channel'], wallet['account_id'], wallet['month']
    channel, _ = channel_catalogue.owner_of(name)
    if not channel and name.lower().endswith('.csv'):
        for ext in ('.pdf', '.xlsx'):
            channel, _ = channel_catalogue.owner_of(name[:-4] + ext)
            if channel:
                break
    return (channel or {}).get('id'), None, channel_catalogue.filename_month(name)


def statement_provider(channel, entry, month, owner=None, *, require_owner=False, wallet=False):
    """Native importer, canonical filename and explicit source must agree."""
    meta = entry.meta or {}
    name = str(meta.get('filename') or '').replace('\\', '/').split('/')[-1]
    provider, file_owner, period = _document(name)
    if channel == 'demo_csv':
        channel = provider
    if (not channel or (provider and channel != provider) or (month and period and period != month)
            or meta.get('source_provider', channel) != channel or (not wallet and meta.get('wallet_funding_candidate'))):
        return None
    if require_owner and not (file_owner or meta.get('source_account_id')):
        return None
    if owner and (not name or file_owner not in (None, owner) or meta.get('source_account_id', owner) != owner):
        return None
    return channel


def statement_index(root, groups, month, rows, declared=None):
    """Index direct cash evidence once for both coverage and candidate selection."""
    from core.journal.core import data
    from core.adapters.account_declaration_file import list_accounts
    from core.wallet_catalogue import file_account
    if declared is None:
        declared = {r['account']: r for r in list_accounts(root)}
    from core.account_dates import declaration_in_month
    sources = {a: (r['id'], r['source']['channel']) for r in rows
               if (channel_catalogue.by_id(r['source'].get('channel')) or {}).get('provides_cash')
               for a in r['beancount_accounts'] if a in declared and (not month or declaration_in_month(declared[a], month))}
    # With two accounts at one bank an unbound file cannot prove which
    # statement was received, even if a row references the requested card.
    instances = Counter(provider for owner, provider in set(sources.values()))
    start, end = window(month) if month else (None, None)
    confirmed = None
    result = {}
    for gi, (cid, entries) in enumerate(groups):
        for ei, entry in enumerate(entries):
            if isinstance(entry, data.Transaction) and entry.postings:
                account, units = entry.postings[0].account, entry.postings[0].units
                day = entry.date
            elif isinstance(entry, data.Balance):
                # Closing balances are dated the day after the statement end.
                account, units = entry.account, entry.amount
                day = entry.date - timedelta(days=1)
            else:
                continue
            if account not in sources or not units or (month and not start <= day < end):
                continue
            dec = declared.get(account)
            if (not dec or (dec.get('currencies') and units.currency not in dec['currencies'])
                    or str(day) < dec['date'] or (dec.get('closed_date') and str(day) >= dec['closed_date'])):
                continue
            owner, provider = sources[account]
            require_owner = instances[provider] > 1 and channel_catalogue.by_id(provider).get('account_statement')
            if statement_provider(cid, entry, month, owner) != provider:
                continue
            if require_owner and not statement_provider(cid, entry, month, owner, require_owner=True):
                # An older, bank-wide name can still identify a specific card
                # through a verified import receipt, even after a second card is added.
                if not root or not month:
                    continue
                if confirmed is None:
                    from core.statement_ownership import inspect_month
                    confirmed = inspect_month(root, month).bound
                source_name = Path(str((entry.meta or {}).get("filename", ""))).name
                if confirmed.get(source_name) != (provider, owner):
                    continue
            if provider in channel_catalogue.MULTIPLE_WALLETS:
                meta = entry.meta or {}
                origin = meta.get('source_account_id') or file_account(
                    root, Path(str(meta.get('filename') or '')).name, rows=rows)
                if origin != owner:
                    continue
            result[gi, ei] = (owner, account)
    return result


def community_settlements(root, month, groups, selected, declared, *, manual_only=None):
    """Require the entire original for a manually linked wallet funding statement.

    Staged filenames and cached entries alone cannot prove coverage. Reopen
    only the corresponding file in this ledger, then compare every cash row
    against the verified CSV facts, independently of entry order.
    """
    from core.community_statements import read_statement
    from core.contracts.statement_csv import StatementError

    valid = {}
    for gi, (cid, entries) in enumerate(groups):
        channel = channel_catalogue.by_id(cid) or {}
        if not entries or not channel.get('community_csv'):
            continue
        owner = (entries[0].meta or {}).get('source_account_id')
        binding = selected.get(owner)
        if not binding or binding['provider'] != cid:
            continue
        account = binding['account']
        filename = channel_catalogue.statement_target(channel, month, owner)
        path = Path(root).resolve() / 'imports' / month / filename
        try:
            current, facts, summary = read_statement(root, month, cid, owner, path)
        except StatementError:
            continue
        if current != binding:
            continue
        partial = not summary['complete'] or bool(summary['gaps'])
        if partial and (manual_only is None or binding.get('product') != 'credit_card'):
            continue
        if not _complete_group(entries, facts, summary, binding, declared.get(account), month, filename):
            continue
        if partial:
            manual_only.add(owner)
        for ei in range(len(entries)):
            valid[gi, ei] = (owner, account)
    return valid


def _complete_group(entries, facts, summary, binding, declaration, month, filename):
    from decimal import Decimal
    from core.account_dates import declaration_in_month
    from core.journal.core import data

    start, end = window(month)
    pending = {row["row"]: row for row in facts['transactions']}
    if (not declaration or not declaration_in_month(declaration, month)
            or len(pending) != len(facts['transactions'])):
        return False
    closing = summary['closing'] if summary['complete'] else None
    for entry in entries:
        meta = entry.meta or {}
        source = str(meta.get('filename') or '').replace('\\', '/').rsplit('/', 1)[-1]
        if (source != filename or meta.get('source_account_id') != binding['account_id']
                or meta.get('source_provider') != binding['provider']
                or meta.get('source_format_id') != binding['format_id']
                or meta.get('wallet_funding_candidate')):
            return False
        if isinstance(entry, data.Balance):
            # A proved zero is still a closing balance. Missing evidence is
            # distinguished by None, never by the amount's truth value.
            if (closing is None or entry.date != end or entry.account != binding['account']
                    or entry.amount.currency != binding['currency']
                    or entry.amount.number != Decimal(closing)
                    or meta.get('source_row') != summary['declared'][-1]['row']):
                return False
            closing = None
        elif isinstance(entry, data.Transaction) and entry.postings:
            row = pending.pop(meta.get("source_row"), None)
            cash = entry.postings[0]
            if (not row or not start <= entry.date < end or str(entry.date) != row['booking_date']
                    or str(entry.date) < declaration['date']
                    or (declaration.get('closed_date') and str(entry.date) >= declaration['closed_date'])
                    or cash.account != binding['account'] or not isinstance(cash.units, data.Amount)
                    or cash.units.currency != binding['currency']
                    or cash.units.number != Decimal(row['account_delta'])
                    or entry.payee or entry.narration != ' '.join(row['description'].splitlines())):
                return False
        else:
            return False
    return not pending and closing is None


def missing_statements(root, key, groups, targets=None, *, month=None, statements=None, require_all=False):
    """A missing statement must not turn two possible payers into a unique payer."""
    if not root:
        return False
    from core.account_identity import generate
    if targets is None:
        targets = shot_targets(root, generate(root), month) if key == SHOT else links(root).get(key)
    if not targets or (len(targets) < 2 and not require_all):
        return False
    if not month:
        return True  # No coverage period was established.
    if statements is None:
        statements = statement_index(root, groups, month, generate(root))
    observed = set(statements.values())
    return any((t['account_id'], t['account']) not in observed for t in targets)
