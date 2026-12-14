"""Separate reviewed CSV definitions from explicitly supplied, book-local data mappings."""
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re

from core.contracts.statement_csv import StatementError

ROOT = Path(__file__).resolve().parents[2] / 'incake_connectors'
SCHEMA = '1.0-draft.1'
READER = 1
BAD_FORMAT = '账单格式定义已变更或不可用，请检查已安装的版本。'


def _read(parts, limit):
    p = ROOT.joinpath(*parts)
    if p.resolve() != p or not p.is_file() or p.stat().st_size > limit:
        raise ValueError('unsafe format path')
    return p.read_bytes()


@lru_cache(maxsize=4)
def _index(raw):
    data = json.loads(raw)
    if type(data) is not dict or data.get('version') != 1 or type(data.get('formats')) is not list:
        raise ValueError('invalid catalog')
    result = {}
    for row in data['formats']:
        if (not isinstance(row, dict) or not isinstance(row.get('id'), str)
                or not re.fullmatch(r'[a-z][a-z0-9-]{0,63}', row['id'])
                or not re.fullmatch('[0-9a-f]{64}', row.get('mapping_sha256',''))
                or type(row.get('revision')) is not int or not 0 < row['revision'] < 2**31
                or any(not isinstance(row.get(k), str) or not 1 <= len(row[k]) <= 80
                       or not row[k].isprintable() for k in ('name','name_en'))):
            raise ValueError('invalid definition')
        key = 'csv_' + row['id'].replace('-', '_')
        if key in result or key == LOCAL:
            raise ValueError('duplicate format id')
        result[key] = row
    return result


def _bundled():
    try:
        return _index(_read(('catalog.json',), 262144))
    except (OSError, ValueError, TypeError, RecursionError, RuntimeError):
        # Broken optional definitions cannot disable unrelated providers.
        return {}


def _external():
    try:
        from core.adapters import format_store
        return format_store.installed()
    except (ImportError, ValueError, OSError, RuntimeError):
        return {}


def revoked(format_id, revision, checksum):
    from core.adapters import format_store
    try:
        return format_store.revoked(format_id, revision, checksum)
    except format_store.StoreError:
        return True


def _entry(item):
    return dict(id=item['format_id'], revision=item['revision'],
                mapping_sha256=item['mapping_sha256'], name=item['name'], name_en=item['name_en'])


def external_definition(item, raw):
    meta = describe(_entry(item), raw)
    if (item['status'] != 'active' or any(item[k] is not True for k in
            ('holder_verified', 'posting_verified', 'distribution_reviewed'))
            or meta['product'] != item['product'] or meta['unverified_scope'] or meta['secondary_identity']):
        raise StatementError(BAD_FORMAT)
    return meta, raw


def index():
    bundled = _bundled()
    return {**{key: _entry(item) for key, (item, _) in _external().items()}, **bundled}


@lru_cache(maxsize=512)
def _definition(raw):
    from incake_connectors.check import mapping
    m = mapping(raw)
    columns = m['columns']
    # A positional draft can otherwise silently skip explicit account or
    # settlement evidence. Never infer ownership from a counterparty field.
    header = m.get('layout', {}).get('header') or []
    unverified = False
    for index, name in enumerate(header):
        label = re.sub(r'[\s_-]', '', name.casefold())
        if label in {'account', 'accountnumber', 'accountid', 'iban', '账号', '本方账号', '本方账户', '卡号'}:
            unverified |= index not in (columns.get('identity'), columns.get('identity_check'))
        if label in {'currency', 'currencycode', 'settlementcurrency', 'accountcurrency', '币种', '结算币种', '账户币种'}:
            unverified |= index != columns.get('currency')
    return dict(id=m['id'], revision=m['revision'], product=m.get('product', 'deposit'),
                unverified_scope=unverified,
                identity_required='identity' in columns, currency_required='currency' not in columns,
                secondary_identity='identity_check' in columns, positional='layout' in m)


def describe(row, raw):
    if sha256(raw).hexdigest() != row['mapping_sha256']:
        raise ValueError('definition mismatch')
    meta = _definition(raw)
    if meta['id'] != row['id'] or meta['revision'] != row['revision']:
        raise ValueError('mapping does not match catalog entry')
    return {**row, **meta}


def verified(provider):
    try:
        row = _bundled().get(provider)
        if row is None:
            return external_definition(*_external()[provider])
        raw = _read(('connectors', row['id'], 'mapping.json'), 16384)
        return describe(row, raw), raw
    except (KeyError, ValueError, TypeError, OSError, RuntimeError, ImportError):
        raise StatementError(BAD_FORMAT) from None


def verified_revision(provider, revision):
    if provider in _bundled():
        meta, raw = verified(provider)
        if meta['revision'] == revision:
            return meta, raw
    else:
        from core.adapters import format_store
        pair = format_store.installed_revision(provider[4:].replace('_', '-'), revision)
        if pair:
            return external_definition(*pair)
    raise StatementError(BAD_FORMAT)


def reader_version(meta):
    # The original, named-column deposit contract keeps its integer manifests.
    return READER + int(meta.get('local_mapping') or meta['product'] != 'deposit' or not meta['identity_required']
                        or meta['currency_required'] or meta['positional'])


def _provider(key, row):
    needs = [dict(key='start_month', type='month', name='首期账单月份', name_en='First statement month')]
    if row['identity_required']:
        needs.append(dict(key='identity', type='text', name='CSV 中的完整账户标识',
                          name_en='Full account identifier in the CSV'))
    card = row['product'] == 'credit_card'
    return dict(id=key, name=row['name'], name_en=row['name_en'], kind='file', bind_existing=True,
                community_csv=True, provides_cash=not card, format_id=row['id'],
                product=row['product'], identity_required=row['identity_required'],
                currency_required=row['currency_required'], mapping_revision=row['revision'],
                mapping_sha256=row['mapping_sha256'], ext=['.csv'], filename=key+'-{month}.csv',
                source=row['name'] + (' 信用卡明细 CSV' if card else ' 导出当月存款明细 CSV'),
                source_en=row['name_en'] + (' Credit card CSV' if card else ' Export the monthly deposit CSV'),
                upload={'strict_ext': True}, needs=needs)


@lru_cache(maxsize=512)
def _capabilities(root, key, revision, checksum, name, english):
    row = dict(id=key[4:].replace('_', '-'), revision=revision, mapping_sha256=checksum,
               name=name, name_en=english)
    return _provider(key, describe(row, _read(('connectors', row['id'], 'mapping.json'), 16384)))


def providers():
    result = []
    bundled = _bundled()
    for key, (item, raw) in _external().items():
        if key not in bundled:
            try:
                result.append(_provider(key, external_definition(item, raw)[0]))
            except (KeyError, ValueError, TypeError, ImportError):
                continue
    for key, row in bundled.items():
        try:


            result.append(_capabilities(ROOT, key, row['revision'], row['mapping_sha256'],
                                        row['name'], row['name_en']))
        except (KeyError, ValueError, TypeError, OSError, RuntimeError, ImportError):
            continue
    return result


def version(provider, row):
    try:
        meta, _ = verified(provider)
    except StatementError:
        return 0
    if any(row[k] != meta[k] for k in ('id', 'revision', 'mapping_sha256')):
        return 0
    return definition_version(meta)


def definition_version(meta):
    basis = [SCHEMA, reader_version(meta), meta['id'], meta['revision'], meta['mapping_sha256']]
    return int(sha256(json.dumps(basis).encode()).hexdigest()[:13], 16) or 1


LOCAL = 'csv_local'


def local_provider():
    """Routing only. Never put a book's mapping or label in the global catalog."""
    return dict(id=LOCAL, local_mapping=True, name='本机 CSV', name_en='Local CSV',
                kind='file', bind_existing=True, community_csv=True,
                provides_cash=False, ext=['.csv'], filename=LOCAL+'-{month}.csv',
                source='选择本机的 CSV 格式文件', source_en='Select a local CSV mapping',
                upload={'strict_ext': True}, needs=[])


def local_definition(raw):
    try:
        if not isinstance(raw, bytes) or len(raw) > 16384:
            raise ValueError()
        meta = _definition(raw)
        if meta['revision'] >= 2**31:
            raise ValueError()
        return {**meta, 'mapping_sha256': sha256(raw).hexdigest(), 'local_mapping': True}, raw
    except (ValueError, TypeError, KeyError, OSError, ImportError, OverflowError, RecursionError):
        raise StatementError('无法读取此格式，请检查 mapping.json。') from None


def reviewed():
    """Only exports explicitly released for this institution, product and revision."""
    try:
        from incake_connectors import institutions
        entries = institutions.available(root=ROOT)
    except (ImportError, OSError, ValueError):
        entries = []
    approved = {}
    catalog = _bundled()
    for key, (item, raw) in _external().items():
        if key in catalog:
            continue
        try:
            meta, _ = external_definition(item, raw)
            approved[key] = dict(item, identity_required=meta['identity_required'],
                                 currency_required=meta['currency_required'])
        except (KeyError, ValueError, TypeError, ImportError):
            continue
    for item in entries:
        key = 'csv_' + item['format_id'].replace('-', '_')
        row = catalog.get(key)
        if row is None:
            continue
        try:
            raw = institutions.lookup(item['format_id'], revision=row['revision'],
                                      mapping_sha256=row['mapping_sha256'], root=ROOT)
            meta = describe(row, raw)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if (meta['product'] == item['product'] and item['revision'] == row['revision']
                and item['mapping_sha256'] == row['mapping_sha256']
                and not meta['unverified_scope'] and not meta['secondary_identity']):
            approved[key] = item
    return approved
