"""Per-book bindings and evidence for the community statement readers."""
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, localcontext
from hashlib import sha256
import hmac
from pathlib import Path
import re
import secrets

from core.adapters import community_catalog as catalog
from core.adapters import csv_trials
from core.adapters.json_files import atomic_json, read_json
from core.adapters.upload_files import file_snapshot, upload_receipts
from core.contracts.errors import WalletError
from core.contracts.period import MONTH
from core.contracts.source_formats import window
from core.contracts.source_evidence import digest
from core.contracts.statement_csv import StatementError

providers = catalog.providers
BINDING_FILE = 'config/community-statements.json'
STALE = '账本、账户、格式或原件已变化。'
BIND_ERROR = '无法核实 CSV 账单来源，请检查本账本的账户绑定。'
_PREVIEW_KEY = secrets.token_bytes(32)


def _path(root):
    base = Path(root).resolve()
    p = base / BINDING_FILE
    if p.resolve() != p or p.is_symlink() or (p.exists() and (not p.is_file() or p.stat().st_nlink != 1)):
        raise WalletError(BIND_ERROR, 'account_id', 409)
    return p


def _validate_record(key, record, version):
    if (not isinstance(record, dict) or key != record['account_id']
            or not re.fullmatch('acct-[0-9]{4,}', key)
            or not MONTH.fullmatch(record['start_month'])
            or (record['identity_digest'] is not None and not re.fullmatch(r'[0-9a-f]{64}', record['identity_digest']))
            or not re.fullmatch(r'[0-9a-f]{32}', record['binding_id'])
            or not re.fullmatch(r'[A-Z]{3}', record['currency'])
            or not isinstance(record['account'], str)
            or not re.fullmatch(r'[a-z][a-z0-9-]{0,63}', record['format_id'])
            or type(record['mapping_revision']) is not int or record['mapping_revision'] <= 0
            or (record['provider'] != 'csv_' + record['format_id'].replace('-', '_')
                and not (record['provider'] == catalog.LOCAL and record.get('selection_version') == 2))):
        raise ValueError()
    if 'currencies' in record:
        units = record['currencies']
        if (not record.get('confirmed_rule') or not record.get('managed_binding')
                or record.get('currency_source') != 'file' or not isinstance(units, list)
                or len(units) < 2 or units != sorted(set(units)) or units[0] != record['currency']
                or not all(re.fullmatch('[A-Z]{3}', unit) for unit in units)):
            raise ValueError()
    if 'selection_version' in record:
        if (version < 2 or type(record['selection_version']) is not int
                or record['selection_version'] != 2):
            raise ValueError()
        _pinned(record)
    elif (record['provider'] == catalog.LOCAL or record['identity_digest'] is None
          or any(k in record for k in ('product', 'currency_source', 'mapping', 'mapping_sha256'))):
        raise ValueError()
    if 'versioned' in record and (version != 3 or record['versioned'] is not True
                                  or record.get('selection_version') != 2):
        raise ValueError()


def _read_bindings(root):
    try:
        doc = read_json(_path(root), {'version': 1, 'accounts': {}})
        if (not isinstance(doc, dict) or type(doc.get('version')) is not int
                or doc['version'] not in (1, 2, 3) or not isinstance(doc.get('accounts'), dict)):
            raise ValueError()
        history = {}
        if doc['version'] == 3:
            if (set(doc) != {'version', 'accounts', 'history', 'receipts', 'checksum'}
                    or not isinstance(doc['history'], dict) or not isinstance(doc['receipts'], dict)
                    or doc['checksum'] != digest({k:v for k,v in doc.items() if k != 'checksum'})):
                raise ValueError()
            history = doc['history']
            for owner, receipt in doc['receipts'].items():
                if (not re.fullmatch('acct-[0-9]{4,}', owner)
                        or not re.fullmatch('[0-9a-f]{64}', receipt['request'])
                        or ('stop_month' in receipt and (owner in doc['accounts'] or
                                                        not MONTH.fullmatch(receipt['stop_month'])))
                        or receipt['result'] != digest(doc['accounts'].get(owner))):
                    raise ValueError()
        elif 'history' in doc or 'receipts' in doc:
            raise ValueError()
        seen, physical = {}, {}
        for key in set(history) | set(doc['accounts']):
            sequence = history.get(key, [])
            if not isinstance(sequence, list):
                raise ValueError()
            end = None
            for span in sequence + ([{'binding': doc['accounts'][key], 'until': None}]
                                    if key in doc['accounts'] else []):
                record = span['binding']
                _validate_record(key, record, doc['version'])
                start = record['start_month']
                if end and start < end:
                    raise ValueError()
                end = span['until']
                if end is None:
                    if record is not doc['accounts'].get(key):
                        raise ValueError()
                elif not MONTH.fullmatch(end) or end <= start:
                    raise ValueError()
                if physical.setdefault(record['account'], key) != key:
                    raise ValueError()
                proof = record['identity_digest']
                if proof and seen.setdefault((record['provider'], proof), key) != key:
                    raise ValueError()
        return doc
    except (KeyError, TypeError, ValueError, OSError, AttributeError, RecursionError):
        raise WalletError(BIND_ERROR, 'account_id', 409) from None


def stored(root, month=None):
    doc = _read_bindings(root)
    if month is None:
        return doc['accounts']
    if not isinstance(month, str) or not MONTH.fullmatch(month) or month == '9999-12':
        raise WalletError('请选择有效月份。', 'month')
    current = {k:b for k,b in doc['accounts'].items() if b['start_month'] <= month}
    for key, spans in doc.get('history', {}).items():
        for span in spans:
            if span['binding']['start_month'] <= month < span['until']:
                current[key] = span['binding']
                break
    return current


def _all_records(doc):
    yield from doc['accounts'].values()
    for spans in doc.get('history', {}).values():
        for span in spans:
            yield span['binding']


def ever_bound(root):
    doc = _read_bindings(root)
    return set(doc['accounts']) | set(doc.get('history', {})) | set(doc.get('receipts', {}))


def references(root):
    return {(b['format_id'], b['mapping_revision'], mapping_digest(b))
            for b in _all_records(_read_bindings(root)) if b['provider'] != catalog.LOCAL}


def _seal(doc):
    doc.pop('checksum', None)
    return {**doc, 'checksum': digest(doc)}


def eligible(row, declared):
    from core.domain.statement_accounts import currency_options
    return bool(currency_options(row, declared))


def _unused(root, binding, since=None):
    """A correction is safe only before upload or adoption. Never reassign history."""
    from core.contracts.source_evidence import _id
    base = Path(root).resolve()
    imports = base / 'imports'
    indexes = base / 'ledger/source-extraction'
    source = _id(binding['provider'], binding['account_id'], 'file')
    prefix = binding['provider'] + '-' + binding['account_id'] + '-'
    try:
        if imports.resolve() != imports or indexes.resolve() != indexes:
            return False
        if imports.exists():
            for folder in imports.iterdir():
                if MONTH.fullmatch(folder.name) and (not since or folder.name >= since):
                    if folder.is_symlink() or not folder.is_dir():
                        return False
                    name = f'{prefix}{folder.name}.csv'
                    target = folder / name
                    staging = target.with_name(name + '.part')
                    if target.exists() or target.is_symlink() or staging.exists() or staging.is_symlink():
                        return False
                    receipts = upload_receipts(folder)
                    if receipts is None or name in receipts:
                        return False
        if indexes.exists():
            for path in indexes.iterdir():
                if path.name.endswith('.json') and (not since or path.stem >= since):
                    if path.is_symlink() or source.encode() in path.read_bytes():
                        return False
        # Covers pre-index monthly extractions and retired evidence in issued editions.
        for path in (base / 'ledger').glob('extracted-*.bean'):
            if since and path.stem.removeprefix('extracted-') < since:
                continue
            if path.is_symlink() or prefix.encode() in path.read_bytes():
                return False
        if (base / 'archives').is_symlink():
            return False
        for path in (base / 'archives').glob('*/*/inputs/imports/*/' + prefix + '*.csv'):
            if not since or path.parent.name >= since:
                return False
    except OSError:
        return False
    return True


def _binding_revision(root, binding):
    return hmac.digest(_PREVIEW_KEY, digest([str(Path(root).resolve()), binding]).encode(), 'sha256').hex()


def revoked(meta):
    check = getattr(catalog, 'revoked', None)
    return bool(check and check(meta['id'], meta['revision'], meta['mapping_sha256']))


def _legacy_definition(binding):
    provider = binding['provider']
    revision = binding.get('mapping_revision')
    resolver = getattr(catalog, 'verified_revision', None)
    if resolver and revision is not None:
        meta, raw = resolver(provider, revision)
    else:
        meta, raw = catalog.verified(provider)
    if revision is not None and meta['revision'] != revision:
        raise StatementError(catalog.BAD_FORMAT)
    return meta, raw


def mapping_digest(binding):
    if binding.get('mapping_sha256'):
        return binding['mapping_sha256']
    try:
        return _legacy_definition(binding)[0]['mapping_sha256']
    except StatementError:
        return None


def public_binding(binding, *, root):
    public = {key: binding[key] for key in ('account_id', 'account', 'currency', 'start_month',
                                          'format_id', 'mapping_revision', 'provider')}
    if binding.get('currencies'):
        public['currencies'] = binding['currencies']
    return {**public, 'revision': _binding_revision(root, binding),
            **({'confirmed_format': binding['format_name']} if binding.get('confirmed_rule') else {}),
            'mapping_sha256': mapping_digest(binding), 'product': binding.get('product', 'deposit'),
            'can_edit': not binding.get('versioned') and binding['provider'] != catalog.LOCAL and _unused(root, binding)}


def _binding_file(records, *, root):
    previous = _read_bindings(root)
    added = records.keys() - previous['accounts'].keys()
    if any(records[key].get('confirmed_rule') for key in added):
        if any(records.get(k) != v for k, v in previous['accounts'].items()):
            raise WalletError(STALE, 'expected_binding', 409)
        previous.update(version=3, accounts=records)
        previous.setdefault('history', {})
        receipts = previous.setdefault('receipts', {})
        for key in added:
            receipts[key] = dict(request=digest(['import', key, records[key]]), result=digest(records[key]))
        return _seal(previous)
    if previous['version'] == 3:
        if any(records.get(key) != value for key,value in previous['accounts'].items()):
            raise WalletError(STALE, 'expected_binding', 409)
        if any(key in previous['receipts'] for key in records.keys() - previous['accounts'].keys()):
            raise WalletError('请从账户设置重新关联账单。', 'provider', 409)
        return _seal({**previous, 'accounts': records})
    # A legacy reader must stop before it can treat a hand-selected account
    # as bank evidence. Retain v1 for books with only original deposit formats.
    return dict(version=2 if any(b.get('selection_version') for b in records.values()) else 1,
                accounts=records)


def _prepare(root, row, provider, start_month, identity, expected_binding, currency, mapping=None,
             *, definition=None, versioned=False):
    """Prepare a validated binding without mutating the book during preview."""
    from core import n26_binding
    from core.account_declarations import list_accounts
    from core.domain.statement_accounts import declarations, resolve

    if not isinstance(start_month, str) or not MONTH.fullmatch(start_month) or start_month == "9999-12":
        raise WalletError('请选择有效的首期账单月份。', 'start_month')
    if not versioned and provider != catalog.LOCAL and provider not in catalog._bundled():
        raise WalletError('请先在账户中关联账单格式。', 'provider', 409)
    if definition is None and provider != catalog.LOCAL and provider not in catalog.reviewed():
        raise WalletError('该账单来源暂不可启用。', 'provider', 409)
    try:
        meta, raw = definition or (catalog.local_definition(mapping) if provider == catalog.LOCAL else catalog.verified(provider))
    except StatementError:
        raise WalletError(catalog.BAD_FORMAT, 'provider', 409) from None
    if provider != catalog.LOCAL and (meta['secondary_identity'] or meta['unverified_scope']):
        raise WalletError('请先核实账单的账号和币种列。', 'provider')
    doc = _read_bindings(root)
    records = doc['accounts']
    key = row['id']
    existing = records.get(key)
    if not versioned and key in doc.get('receipts', {}):
        raise WalletError('请在账户中更改账单格式。', 'provider', 409)
    if meta['identity_required'] and identity is None and versioned and existing and existing['identity_digest']:
        proof = existing['identity_digest']
    elif meta['identity_required']:
        if (not isinstance(identity, str) or not identity.strip() or len(identity) > 256
                or not identity.isprintable() or identity != identity.strip()
                or any(c in identity for c in '*•…')):
            raise WalletError('请填写与 CSV 完全一致的账户标识。', 'identity')
        proof = digest([provider, identity])
    else:
        if identity is not None:
            raise WalletError('此格式没有本方账号列，请核对所选格式。', 'identity')
        proof = None
    if (n26_binding.get_binding(root) or {}).get('account_id') == key:
        raise WalletError('该账户已关联另一种结单。', 'provider', 409)
    declared = declarations(list_accounts(root))
    selected = resolve(row, declared, meta['product'], currency)
    if not selected:
        raise WalletError('请选择与账单类型和账户一致的结算币种。', 'currency')
    account, unit = selected
    opened_on = declared[account]['date']
    from core.application.statement_recovery import managed
    tracked = managed(root).get(key)
    if tracked:
        if (tracked['currency'], tracked['account'], tracked['product']) != (unit, account, meta['product']):
            raise WalletError('请选择本账户的产品和结算币种。', 'currency')
        opened_on = max(opened_on, tracked['start_date'])
    if start_month < opened_on[:7]:
        raise WalletError('首期结单不能早于开户月份。', 'start_month')
    item = dict(provider=provider, account_id=key, account=account, currency=unit,
                format_id=meta['id'], start_month=start_month, identity_digest=proof)
    if versioned or tracked or provider == catalog.LOCAL or catalog.reader_version(meta) != catalog.READER or len(declared[account]['currencies']) > 1:
        item.update(selection_version=2, product=meta['product'],
                    currency_source='selected' if meta['currency_required'] else 'file',
                    mapping_sha256=meta['mapping_sha256'], mapping=raw.decode('utf-8'))
    if tracked:
        item['managed_binding'] = True
        if tracked.get('currencies'):
            if provider != catalog.LOCAL or not versioned or meta['currency_required']:
                raise WalletError('多币种账户须使用含结算币种的已核实格式。', 'currency')
            item['currencies'] = tracked['currencies']
    if versioned:
        item['versioned'] = True
    if expected_binding is not None:
        prior = records.get(key)
        if (not prior or prior['provider'] != provider or not isinstance(expected_binding, str)
                or not re.fullmatch('[0-9a-f]{64}', expected_binding)
                or not hmac.compare_digest(expected_binding, _binding_revision(root, prior))
                or not _unused(root, prior)):
            raise WalletError('绑定已变化或已有账单，请刷新后核对。', 'expected_binding', 409)
    for other in _all_records(doc):
        if versioned and other['account_id'] == key:
            if (other['provider'] == provider and other['identity_digest']
                    and other['identity_digest'] != proof):
                raise WalletError('账单账号与原关联不一致。', 'identity', 409)
            continue
        if expected_binding is not None and other['account_id'] == key:
            continue
        if all(other.get(k) == v for k, v in item.items()):
            return other, records, opened_on
        if other['account_id'] == key or other['account'] == account:
            raise WalletError('此账户已绑定账单来源，请核对原绑定。', 'provider', 409)
        if proof is not None and other['identity_digest'] == proof:
            raise WalletError('此格式的账户标识已绑定其他账户。', 'identity', 409)
    item['mapping_revision'] = meta['revision']
    return item, records, opened_on


def attach(root, row, provider, start_month, identity=None, expected_binding=None, *, currency=None):
    """Caller holds the ledger write lock and has checked account eligibility."""
    item, records, _ = _prepare(root, row, provider, start_month, identity, expected_binding, currency)
    if 'binding_id' not in item:
        item['binding_id'] = secrets.token_hex(16)
        records[row['id']] = item
        atomic_json(_path(root), _binding_file(records, root=root))
    return item


def _pinned(item):
    from core.adapters.community_catalog import describe
    if item['product'] not in ('deposit', 'credit_card') or item['currency_source'] not in ('file', 'selected'):
        raise ValueError()
    mapping = item['mapping'].encode('utf-8')
    if item.get('confirmed_rule'):
        if (item['provider'] != catalog.LOCAL or not item.get('versioned')
                or not re.fullmatch('[0-9a-f]{64}', item['confirmed_rule'])
                or not item.get('format_name')):
            raise ValueError()
    elif item.get('managed_binding'):
        from incake_connectors import institutions
        institutions._proof(item['format_id'], item['mapping_revision'], item['mapping_sha256'])
    meta = describe(dict(id=item['format_id'], revision=item['mapping_revision'],
                         mapping_sha256=item['mapping_sha256']), mapping,
                    public=item['provider'] != catalog.LOCAL, binding_id=item.get('binding_id'))
    if (item['product'] != meta['product'] or meta['identity_required'] != (item['identity_digest'] is not None)
            or meta['currency_required'] != (item['currency_source'] == 'selected')):
        raise ValueError()
    if item['provider'] == catalog.LOCAL:
        meta['local_mapping'] = True
    return meta, mapping


def available(binding):
    try:
        _format(binding)
        return True
    except StatementError:
        return False


def retained_provider(binding, channel=None):
    meta, _ = _pinned(binding)
    display = channel or {}
    return catalog._provider(binding['provider'], {
        **meta, 'name': binding.get('format_name') or display.get('name') or '银行账单',
        'name_en': binding.get('format_name_en') or display.get('name_en') or 'Bank statement'})


def combined_version(versions):
    unique = sorted(set(versions))
    if not unique or not all(unique):
        return 0
    if len(unique) == 1:
        return unique[0]
    return int(digest(['statement-readers', unique])[:13], 16) or 1


def retained_versions(root, month, current, *, names=None, account_id=None):
    if not (Path(root) / BINDING_FILE).is_file():
        return current
    retained = {}
    for binding in stored(root, month).values():
        key = binding['provider']
        if key == catalog.LOCAL or (account_id and binding['account_id'] != account_id):
            continue
        path = _target(root, month, key, binding['account_id'])
        if (names is not None and path.name not in names) or not path.is_file():
            continue
        if not binding.get('selection_version') and not hasattr(catalog, 'verified_revision'):
            version = current.get(key, 0)
        else:
            try:
                meta, _ = _format(binding, historical=True)
                version = catalog.definition_version(meta)
            except StatementError:
                version = 0
        retained.setdefault(key, set()).add(version)
    return {**current, **{k: combined_version(v) for k,v in retained.items()}}


def available_formats(root, month, registered):
    """Expose only choices for the current book. No implicit account choice."""
    from core import accounts_registry, n26_binding
    from core.account_declarations import list_accounts
    from core.adapters.account_deletion_journal import load_journal
    from core.domain.statement_accounts import declarations, currency_options
    from core.domain.transfer_bridges import unique_owners

    try:
        selected = stored(root, month)
    except WalletError:
        return []
    declared = declarations(list_accounts(root))
    owners = unique_owners(registered)
    journal = load_journal(root)
    native = n26_binding.get_binding(root)
    n26 = native['account_id'] if native and native['start_month'] <= month else None
    from collections import Counter
    ids = Counter(r['id'] for r in registered)
    candidates = {'deposit': [], 'credit_card': []}
    from core.application.statement_recovery import managed
    tracked = managed(root)
    for row in registered:
        if (ids[row['id']] != 1 or row['id'] == n26 or accounts_registry._deleting_now(journal, row['beancount_accounts'])
                or row['source'].get('kind') != 'manual'):
            continue
        b = selected.get(row['id'])
        if row['id'] in tracked and not b:
            continue
        for product in candidates:
            options = currency_options(row, declared, product)
            units = [unit for unit, acc in options.items()
                     if owners.get(acc) is row and declared[acc]['date'][:7] <= month
                     and (not b or (unit in b.get('currencies', [b['currency']]) and b['account'] == acc
                                    and b.get('product', 'deposit') == product and b['start_month'] <= month))]
            if units:
                candidates[product].append((b, dict(account_id=row['id'], name=row['name'], currencies=units,
                    bound=b is not None, **({'currency': b['currency']} if b else {}))))
    result = []
    for p in providers():
        accounts = [item for b, item in candidates[p['product']] if not b or b['provider'] == p['id']]
        fields = ('id', 'name', 'name_en', 'format_id', 'product', 'identity_required',
                  'currency_required', 'mapping_revision', 'mapping_sha256')
        result.append({**{k: p[k] for k in fields}, 'accounts': accounts})
    local = catalog.local_provider()
    choices = [{**item, 'product': product} for product, values in candidates.items()
               for b, item in values if b is None]
    result.append(dict(id=catalog.LOCAL, name=local['name'], name_en=local['name_en'], format_id='local',
                       product='deposit', identity_required=False, currency_required=True, mapping_revision=0,
                       accounts=choices, local_mapping=True))
    return result


def bindings(root, month):
    records = stored(root, month)
    if not records:
        return []
    from core import account_identity, n26_binding
    from core.account_declarations import list_accounts
    from core.domain.transfer_bridges import unique_owners
    from core.adapters.account_deletion_journal import load_journal
    from core import accounts_registry
    rows = account_identity.generate(root)
    owners = unique_owners(rows)
    from core.domain.statement_accounts import declarations, currency_options
    declared = declarations(list_accounts(root))
    journal = load_journal(root)
    native = n26_binding.get_binding(root)
    n26 = native['account_id'] if native and native['start_month'] <= month else None
    result = []
    from collections import Counter
    ids = Counter(r['id'] for r in rows)
    from core.application.statement_recovery import managed, in_period
    tracked = managed(root)
    for row in rows:
        if ids[row['id']] != 1:
            continue
        b = records.get(row['id'])
        if not b or b['start_month'] > month or row['id'] == n26:
            continue
        record = tracked.get(row['id'])
        if record and (not in_period(record, month) or record.get('currencies') != b.get('currencies') or
                       (record['currency'], record['account'], record['product']) !=
                       (b['currency'], b['account'], b.get('product', 'deposit'))):
            continue
        if not record and b.get('managed_binding'):
            continue

        at_month, chart = row, declared
        if record and record.get('closed_date') and row['status'] == 'closed' and b['account'] in declared:
            at_month = {**row, 'status': 'active'}
            chart = {**declared, b['account']: {**declared[b['account']], 'closed': False, 'closed_date': None}}
        options = currency_options(at_month, chart, b.get('product', 'deposit'))
        if (all(options.get(unit) == b['account'] for unit in b.get('currencies', [b['currency']]))
                and owners.get(b['account']) is row
                and declared[b['account']]['date'][:7] <= month
                and not accounts_registry._deleting_now(journal, row['beancount_accounts'])):
            opened = declared[b['account']]['date']
            result.append({**b, 'name': row['name'], 'opened_on': max(opened, record['start_date']) if record else opened})
    return result


def _binding(root, month, provider, account_id):
    if not isinstance(month, str) or not MONTH.fullmatch(month) or month == "9999-12":
        raise StatementError('请选择有效的账单月份。')
    try:
        matches = [item for item in bindings(root, month)
                   if item['account_id'] == account_id and item['provider'] == provider]
    except WalletError:
        raise StatementError(BIND_ERROR) from None
    if len(matches) != 1:
        raise StatementError(BIND_ERROR)
    return matches[0]


def input_revision(root, month, provider, account_id):
    try:
        b = _binding(root, month, provider, account_id)
        meta, _ = _format(b, historical=True)
    except StatementError:
        return None
    return digest([{k:v for k,v in b.items() if k != 'name'}, catalog.SCHEMA, catalog.reader_version(meta),
                   meta['revision'], meta['mapping_sha256']])


def _summary(month, facts, meta, data):
    start = date.fromisoformat(month + '-01')
    end = start.replace(day=monthrange(start.year, start.month)[1])
    periods = sorted(facts['coverage']['declared'], key=lambda p:p['start'])
    cursor, gaps = start, []
    for p in periods:
        left, right = date.fromisoformat(p['start']), date.fromisoformat(p['end'])
        if left < start or right > end:
            raise StatementError('结单声明的期间与当前月份不一致。')
        if left > cursor:
            gaps.append(dict(start=cursor.isoformat(), end=(left-timedelta(days=1)).isoformat()))
        cursor = right + timedelta(days=1)
    if periods and cursor <= end:
        gaps.append(dict(start=cursor.isoformat(), end=end.isoformat()))
    observed = facts['coverage']['observed']
    if observed and (observed['start'] < start.isoformat() or observed['end'] > end.isoformat()):
        raise StatementError('CSV 包含其他月份的流水，请按月导出。')
    return dict(format_id=meta['id'], mapping_revision=meta['revision'], mapping_sha256=meta['mapping_sha256'],
                schema_version=facts['schema_version'], reader_version=catalog.reader_version(meta), file_sha256=sha256(data).hexdigest(),
                transaction_count=len(facts['transactions']), currency=facts['currency'],
                declared=periods, observed=observed, complete=bool(periods and not gaps), gaps=gaps,
                opening=periods[0]['opening'] if periods and periods[0]['start']==start.isoformat() else None,
                closing=periods[-1]['closing'] if periods and periods[-1]['end']==end.isoformat() else None)


def _review_reason(meta):
    if meta['id'] in csv_trials.PREVIEW_ONLY:
        return '此格式有两个本方标识，仅供预览。'
    if meta['unverified_scope']:
        return '此格式遗漏了账号或币种列，请核对格式。'
    if meta['secondary_identity']:
        return '含多个本方标识，请先核实账号列。'
    return None


def _parse(meta, raw, data, currency, *, review=False):
    reason = _review_reason(meta)
    if reason and not review:
        raise StatementError(reason)
    try:
        from core.adapters.csv_service import parse
        return parse(raw, data, currency_hint=currency, identity_required=meta['identity_required'])
    except (ValueError, ImportError, OverflowError, ArithmeticError) as exc:
        # Only fixed codes and logical row numbers may cross the boundary.
        match = re.fullmatch(r'([a-z_]+)(?: \(row ([0-9]+)\))?', str(exc))
        code, row = match.groups() if match else ('', None)
        problem = {'service_unavailable':'无法启动受限解析服务，请检查应用安装',
                   'mixed_scope':'含多个账户或币种', 'balance':'期初、流水和期末余额不平',
                   'balance_chain':'相邻账期余额不衔接', 'date':'日期无效', 'amount':'金额无效',
                   'direction':'收支方向不明确', 'header':'列名与所选格式不匹配',
                   'identity':'本方账户标识无效', 'currency_required':'请选择结算币种',
                   'currency':'币种无效或与所选账户不一致', 'column_count':'列数与所选格式不匹配',
                   'outside_period':'交易超出声明期间', 'encoding':'字符编码不匹配',
                   'input_size':'超过 4 MiB 上限'}.get(code, '无法按选中的格式完整读取')
        raise StatementError(f"CSV{(' 第 '+row+' 行') if row else ''}：{problem}。") from None


def _flow_totals(facts):
    if facts.get('currencies'):
        totals = []
        for unit in facts['currencies']:
            rows = [row for row in facts['transactions'] if row['currency'] == unit]
            totals.append(dict(currency=unit, transaction_count=len(rows), **_flow_totals(dict(transactions=rows))))
        return dict(currencies=facts['currencies'], currency_totals=totals)
    with localcontext() as ctx:
        ctx.prec = 48
        incoming, outgoing = Decimal(0), Decimal(0)
        for row in facts['transactions']:
            amount = Decimal(row['account_delta'])
            if amount > 0:
                incoming += amount
            else:
                outgoing -= amount
    return dict(inflow=format(incoming, 'f'), outflow=format(outgoing, 'f'))


def _format(binding, mapping=None, *, historical=False):
    provider = binding['provider']
    if binding.get('confirmed_rule'):
        meta, raw = _pinned(binding)
        if mapping is not None and mapping != raw:
            raise StatementError('列名或格式已变化，请重新关联。')
        if not historical and (not csv_trials.current(binding) or revoked(meta)):
            raise StatementError('此格式已停用。')
        return meta, raw
    if provider != catalog.LOCAL and mapping is not None:
        raise StatementError('内置格式不能用本机文件替换。')
    if historical and binding.get('selection_version') and provider != catalog.LOCAL:
        return _pinned(binding)
    if ((binding.get('managed_binding') or binding.get('versioned'))
            and (provider not in catalog.index() or provider not in catalog.reviewed())):
        raise StatementError('此账单来源已暂停新导入，已核实的原件仍可查阅。')
    if provider != catalog.LOCAL:
        meta, raw = _pinned(binding) if binding.get('selection_version') else _legacy_definition(binding)
        if not historical and revoked(meta):
            raise StatementError('该账单格式已撤回，请更换版本。')
        return meta, raw
    meta, raw = _pinned(binding)
    if mapping is not None and mapping != raw:
        raise StatementError('与此账户已保存的格式不同。请核对版本。')
    return meta, raw


NO_ACTIVITY = '这份账单没有所选月份的流水或账期。'
PARTIAL_REPLACEMENT = '新账单未包含本月已有记录，请合并导出后再上传。'


def _select_month(month, facts):
    """Project validated records onto a calendar month, retaining original row numbers."""
    first, after = window(month)
    left, right = first.isoformat(), (after - timedelta(days=1)).isoformat()
    rows = [row for row in facts['transactions'] if left <= row['booking_date'] <= right]
    outside = len(facts['transactions']) - len(rows)
    periods = []
    for p in facts['coverage']['declared']:
        if p['end'] < left or p['start'] > right:
            continue
        # A boundary balance belongs exclusively to the date on the statement.
        periods.append({**p, 'start': max(left, p['start']), 'end': min(right, p['end']),
                        'opening': p['opening'] if p['start'] >= left else None,
                        'closing': p['closing'] if p['end'] <= right else None})
    if not outside and periods == facts['coverage']['declared']:
        return facts, None
    days = [r['booking_date'] for r in rows]
    observed = dict(start=min(days), end=max(days)) if days else None
    return {**facts, 'transactions': rows, 'record_count': len(periods) + len(rows),
            'coverage': dict(declared=periods, observed=observed)}, outside


def _has_evidence(facts):
    return bool(facts['transactions'] or facts['coverage']['declared'])


def _checked(month, b, meta, raw, data, *, review=False, hint=None):
    if b and b.get('currencies'):
        if not b.get('confirmed_rule') or _review_reason(meta):
            raise StatementError(catalog.BAD_FORMAT)
        try:
            facts = csv_trials.parse_currencies(raw, data, currencies=b['currencies'])
        except ValueError:
            raise StatementError('无法按已核实的结算币种、账号和表头读取账单。') from None
        if len(facts['currencies']) == 1:
            facts['currency'], = facts.pop('currencies')
    else:
        facts = _parse(meta, raw, data, b['currency'] if b else hint, review=review)
    if facts['schema_version'] != catalog.SCHEMA:
        raise StatementError(catalog.BAD_FORMAT)
    if b:
        if b['format_id'] != meta['id'] or b.get('product', 'deposit') != meta['product']:
            raise StatementError(catalog.BAD_FORMAT)
        evidence = facts['identity_evidence']
        proof = digest([b['provider'], evidence]) if evidence else None
        if bool(evidence) != meta['identity_required'] or proof != b['identity_digest']:
            raise StatementError('CSV 中的账户标识与绑定不一致，请核对原件和账户。')
        coverage = facts['coverage']
        if b.get('confirmed_rule'):
            coverage = _select_month(month, facts)[0]['coverage']
        if ((coverage['observed'] and coverage['observed']['start'] < b['opened_on'])
                or any(p['end'] < b['opened_on'] for p in coverage['declared'])):
            raise StatementError('账单包含开户前的记录，请检查账户和日期。')
        if not b.get('currencies') and b['currency'] != facts['currency']:
            raise StatementError('CSV 的币种与所选账户不一致。')
    amounts = [t['account_delta'] for t in facts['transactions']]
    amounts.extend(p[k] for p in facts['coverage']['declared'] for k in ('opening', 'closing') if p[k] is not None)
    if any(len(Decimal(n).as_tuple().digits) > 28 for n in amounts):
        raise StatementError('金额超过当前账本可精确处理的范围。')
    facts, outside = _select_month(month, facts)
    if not review and not _has_evidence(facts):
        raise StatementError(NO_ACTIVITY)
    summary = _summary(month, facts, meta, data)
    # Do not change the receipt of a previously supported single-month original.
    if outside is not None:
        summary['outside_month_count'] = outside
    if outside is not None or (b and b.get('selection_version')):
        summary.update(_flow_totals(facts))
    if b and b.get('selection_version'):
        summary.update(product=meta['product'], identity_source='file' if meta['identity_required'] else 'selected',
                       currency_source=b['currency_source'], binding_digest=digest(_stored_record(b)))
    return b, facts, summary


def _stored_record(binding):
    return {key: value for key, value in binding.items() if key not in ('name', 'opened_on', '_pending')}


def validate_upload(root, month, provider, account_id, data, *, currency=None, identity=None, mapping=None,
                    allow_first=False, review=False, historical=False):
    """Resolve an explicit choice; this function never writes a binding."""
    if not MONTH.fullmatch(month) or month == '9999-12':
        raise StatementError('请选择有效的账单月份。')
    from core.application.statement_recovery import managed
    tracked = managed(root).get(account_id)
    selected = mapping if isinstance(mapping, csv_trials.ConfirmedLayout) else None
    if selected:
        mapping = selected.raw
        if provider != catalog.LOCAL:
            raise StatementError(STALE)
    try:
        records = stored(root, month)
        if account_id in records or not allow_first:
            b = _binding(root, month, provider, account_id)
            if selected and selected.rule != b.get('confirmed_rule'):
                raise StatementError('请先停用原账单格式。')
            if currency is not None and currency != b['currency']:
                raise StatementError('所选币种与账户绑定不一致。')
            if identity is not None and (not b['identity_digest'] or digest([provider, identity]) != b['identity_digest']):
                raise StatementError('所选账号与原绑定不一致。')
        else:
            if tracked and not selected:
                raise StatementError('请先在账户中启用自动导入并选择首期月份。')
            from core.application.statement_sources import account_row, scheduled_stop
            row = account_row(root, account_id)
            if selected and (account_id in stored(root) or month < (scheduled_stop(root, account_id) or '')):
                raise StatementError('请核对原关联和生效月份。')
            item, _, opened = _prepare(root, row, provider, month, identity, None, currency, mapping,
                                       versioned=bool(selected))
            if selected:
                item.update(confirmed_rule=selected.rule, format_name=selected.name,
                            format_name_en=selected.name, format_source=selected.source)
                if not _unused(root, item, since=month):
                    raise StatementError('生效月份或之后已有账单。')
            # Stable for preview + save, fresh across server restarts and book changes.
            item['binding_id'] = _binding_revision(root, item)[:32]
            b = {**item, 'name': row['name'], 'opened_on': opened, '_pending': True}
        meta, raw = _format(b, mapping, historical=historical)
    except WalletError as exc:
        raise StatementError(str(exc)) from None
    checked = _checked(month, b, meta, raw, data, review=review)
    if tracked:
        from core.application.managed_accounts import active_on
        if any(not active_on(tracked, entry['booking_date']) for entry in checked[1]['transactions']):
            raise StatementError('账单包含非管理期间的记录，请核对原件。')
    return checked


def preview(root, month, provider, account_id, data, *, currency=None, identity=None, mapping=None, review=False, queries=None):
    if not isinstance(month, str) or not MONTH.fullmatch(month) or month == '9999-12':
        raise StatementError('请选择有效的账单月份。')
    if not account_id:
        if provider != catalog.LOCAL and provider not in catalog.reviewed():
            raise StatementError('请选择可用的账单来源。')
        if identity is not None:
            raise StatementError('请先选择账单所属账户。')
        if provider == catalog.LOCAL:
            meta, raw = catalog.local_definition(mapping)
        else:
            meta, raw = _format({'provider': provider}, mapping)
        # No account or synthetic proof is created for a read-only preview.
        _, facts, summary = _checked(month, None, meta, raw, data, review=True, hint=currency)
        b = None
    else:
        b, facts, summary = validate_upload(root, month, provider, account_id, data, currency=currency,
                                            identity=identity, mapping=mapping, allow_first=True, review=review)
        meta, _ = _format(b)
    reason = _review_reason(meta)
    if not _has_evidence(facts):
        reason = NO_ACTIVITY
    if b and not reason:
        reason = replacement_issue(root, month, b, facts, summary)
    recovery, closed, snapshot = None, [], None
    if b and (b.get('managed_binding') or b.get('versioned')):
        from core.application import statement_recovery
        closed = statement_recovery.issued_months(root, month, queries)
        snapshot = statement_recovery.observation(root, month, b, queries=queries)
        recovery = statement_recovery.comparison(month, facts, snapshot)
        if closed:
            reason = '账单影响已发行报表，请通过更正处理。'
        elif (snapshot['method'] or {}).get('mode') == 'manual':
            reason = reason or '本月已选择手动核对，采用前请先恢复自动导入。'
    allowed = bool(b) and not reason
    shown = {**summary, **_flow_totals(facts)} if (review or not b) and 'inflow' not in summary else summary
    result = dict(account_id=account_id, account_name=b['name'] if b else None, product=meta['product'],
                  identity_required=meta['identity_required'], currency_required=meta['currency_required'],
                  can_save=allowed, statement_summary=shown,
                  preview_rows=[{k: row[k] for k in ('row', 'booking_date', 'account_delta', 'currency') if k in row}
                                for row in facts['transactions'][:5]])
    if isinstance(mapping, csv_trials.ConfirmedLayout) or (b and b.get('confirmed_rule')):
        result.update(entry_view(facts))
    if recovery is not None:
        result.update(recovery=recovery, closed_months=closed)
    if not allowed:
        result['detail'] = reason or '请选择账户和结算币种。'
    else:
        prior = previous_summary(root, month, b)
        result['preview_token'] = preview_token(root, month, b, summary, snapshot=snapshot)
        if prior is not None:
            result['previous_statement_summary'] = prior
    return result


def entry_view(facts):
    units = facts.get('currencies') or [facts['currency']]
    return dict(currency_mode='multi' if len(units) > 1 else 'single', currencies=units,
                entries=[dict(row=r['row'], booking_date=r['booking_date'], description=r['description'],
                              account_delta=r['account_delta'], currency=r.get('currency', facts['currency']))
                         for r in facts['transactions']])


def _target(root, month, provider, account_id):
    base = Path(root).resolve()
    f = base / 'imports' / month / f'{provider}-{account_id}-{month}.csv'
    if f.resolve() != f or f.is_symlink() or (f.exists() and (not f.is_file() or f.stat().st_nlink != 1)):
        raise StatementError(STALE)
    return f


def previous_summary(root, month, binding):
    from core.source_rules import statement_summary
    path = _target(root, month, binding['provider'], binding['account_id'])
    if not path.exists():
        return None
    prior = (upload_receipts(path.parent) or {}).get(path.name)
    if (not isinstance(prior, dict) or prior.get('source_account') != binding['account']
            or prior.get('source_account_id') != binding['account_id']
            or not isinstance(prior.get('statement_summary'), dict)):
        return None
    try:
        return statement_summary(prior['statement_summary'])
    except (KeyError, ValueError, TypeError, AttributeError):
        return None


def _movements(facts):
    # Reordering or adding another month can change every row number. Equal
    # movements are still separate facts, including when native IDs are absent.
    from collections import Counter
    return Counter((row.get('currency', facts['currency']), row['booking_date'], Decimal(row['account_delta']), row['description'], row['native_id'])
                   for row in facts['transactions'])


def _declared_days(summary):
    days = set()
    for p in summary['declared']:
        start = date.fromisoformat(p['start']).toordinal()
        end = date.fromisoformat(p['end']).toordinal()
        days.update(range(start, end + 1))
    return days


def replacement_issue(root, month, binding, facts, summary):
    """A single monthly slot cannot silently substitute one billing cycle for another."""
    prior = previous_summary(root, month, binding)
    if not prior or prior.get('file_sha256') == summary['file_sha256']:
        return None
    clipped = 'outside_month_count' in prior or 'outside_month_count' in summary
    old, new = prior.get('observed'), summary['observed']
    disjoint = old and new and (old['end'] < new['start'] or new['end'] < old['start'])
    if not (binding.get('managed_binding') or binding.get('versioned') or clipped or disjoint or prior.get('declared')):
        return None
    try:
        provider, owner = binding['provider'], binding['account_id']
        _, previous, verified = read_statement(root, month, provider, owner,
                                                _target(root, month, provider, owner))
    except StatementError:
        # A damaged managed original cannot silently replace adopted amounts.
        return STALE if binding.get('managed_binding') or binding.get('versioned') else None
    if not _declared_days(verified) <= _declared_days(summary):
        return PARTIAL_REPLACEMENT
    if (binding.get('managed_binding') or binding.get('versioned') or clipped or (disjoint and not summary['complete'])) and not _movements(previous) <= _movements(facts):
        return PARTIAL_REPLACEMENT
    return None


def preview_token(root, month, binding, summary, *, snapshot=None):
    path = _target(root, month, binding['provider'], binding['account_id'])
    try:
        version = file_snapshot(path)[0]['version'] if path.exists() else None
        st = Path(root).stat()
    except OSError:
        raise StatementError(STALE) from None
    basis = [str(Path(root).resolve()), st.st_dev, st.st_ino, month, binding, summary, version,
             previous_summary(root, month, binding)]
    if binding.get('confirmed_rule'):
        from core.facts import peek
        from core.application.statement_sources import account_row
        from core.application.statement_recovery import managed
        key = binding['account_id']
        basis.extend([account_row(root, key), managed(root).get(key), _read_bindings(root), peek(root)])
    if binding.get('managed_binding') or binding.get('versioned'):
        from core.application.statement_recovery import observation
        basis.append(snapshot if snapshot is not None else observation(root, month, binding))
    value = digest(basis)
    return hmac.digest(_PREVIEW_KEY, value.encode(), 'sha256').hex()


def verify_preview(root, month, binding, summary, token):
    if (not isinstance(token, str) or not re.fullmatch('[0-9a-f]{64}', token)
            or not hmac.compare_digest(preview_token(root, month, binding, summary), token)):
        raise StatementError(STALE)


def read_statement(root, month, provider, account_id, filepath):
    _binding(root, month, provider, account_id)
    path = _target(root, month, provider, account_id)
    if Path(filepath).absolute() != path:
        raise StatementError(STALE)
    try:
        if path.stat().st_size > 4 * 1024 * 1024:
            raise StatementError('CSV 超过 4 MiB 上限。')
        data = path.read_bytes()
    except OSError:
        raise StatementError(STALE) from None
    b, facts, summary = validate_upload(root, month, provider, account_id, data, historical=True)
    receipts = upload_receipts(path.parent)
    receipt = (receipts or {}).get(path.name)
    if (not isinstance(receipt, dict) or receipt.get('source_account_id') != account_id
            or receipt.get('source_account') != b['account']
            or receipt.get('size') != len(data) or receipt.get('sha256') != summary['file_sha256']
            or receipt.get('statement_summary') != summary):
        raise StatementError('原件、映射版本或账户依据已变化，请重新预览并确认。')
    return b, facts, summary
