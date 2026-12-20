""
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from hashlib import sha256
import json
import re
from pathlib import Path

from core.adapters import csv_facts, csv_service

DIGEST = '3f221118c98dbd171efb7bcd6b7951d3758d03a76b0c4c72f77f45dcdac2213d'
CATALOG = Path(__file__).with_name('csv_trials.json')
IMPORT_DIGEST = '3f221118c98dbd171efb7bcd6b7951d3758d03a76b0c4c72f77f45dcdac2213d'
PREVIEW_ONLY = frozenset({'trial-firefly-676d752e2435', 'trial-firefly-4ad4646276c5'})


@dataclass(frozen=True)
class ConfirmedLayout:
    raw: bytes
    rule: str
    name: str
    source: str


def rule_digest(entry):
    return sha256(json.dumps(entry, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def importable(entry):
    return (DIGEST == IMPORT_DIGEST and entry['format_id'] not in PREVIEW_ONLY
            and 'identity_check' not in entry['template']['columns'])


@lru_cache(maxsize=1)
def _rules(raw):
    return {entry['format_id']: (rule_digest(entry), entry) for entry in json.loads(raw)['formats']
            if importable(entry)}


def current(binding):
    try:
        raw = CATALOG.read_bytes()
        if sha256(raw).hexdigest() != DIGEST or DIGEST != IMPORT_DIGEST:
            return False
        rule, entry = _rules(raw)[binding['format_id']]
        mapping = json.loads(binding['mapping'])
        header = mapping['layout'].pop('header')
        encoding = mapping.pop('encoding')
        decimal = mapping.pop('decimal')
        return (rule == binding['confirmed_rule'] and entry['source'] == binding['format_source']
                and (header is not None) == entry['has_header'] and encoding in ('utf-8-sig', 'cp1252')
                and decimal in ('.', ',') and mapping.pop('product') == binding['product']
                and mapping == {k:v for k,v in entry['template'].items() if k not in ('encoding','decimal')})
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        return False


def directory():
    try:
        raw = CATALOG.read_bytes()
    except OSError:
        raise ValueError('catalog') from None
    if sha256(raw).hexdigest() != DIGEST:
        raise ValueError('catalog')
    return dict(json.loads(raw), digest=DIGEST)


def available():
    """Test the isolated reader before accepting files, independent of any bank or ledger."""
    probe = dict(id='trial-probe', revision=1, encoding='utf-8-sig', decimal='.', delimiter=',',
                 date='YMD_HMS', columns=dict(booking_date=0, description=1, delta=2),
                 layout=dict(width=3, skip=0, footer=0, reverse=False, has_header=True))
    try:
        facts = csv_service.trial(probe, b'Date,Description,Amount\n2026-02-17 12:00:00,Test,-1.00\n',
                                  currency='EUR', product='deposit')
        rows = facts['transactions']
        return (len(rows) == 1 and rows[0]['booking_date'] == '2026-02-17'
                and rows[0]['account_delta'] == '-1.00')
    except ValueError:
        return False


_SETTLEMENT = frozenset(('accountcurrency', 'settlementcurrency', 'balancecurrency',
                         '账户币种', '账户货币', '结算币种', '余额币种'))
_PURCHASE = frozenset(('purchasecurrency', 'originalcurrency', 'transactioncurrency',
                       'merchantcurrency', 'foreigncurrency', '交易币种', '原币种', '消费币种'))


def _label(value):
    return re.sub(r'[\s_-]', '', value.casefold())


def _multi(template, data, product, *, expected=None):
    """Two positional projections through the same isolated parser.

    Both retain identity, dates, native IDs and amounts. The second projects
    the settlement column into a text field. XXX is only an IPC placeholder
    for a projection without a currency field; never return it as evidence.
    """
    columns = dict(template['columns'])
    index = columns.pop('currency', None)
    if (index is None or not template['layout']['has_header'] or 'identity' not in columns
            or 'identity_check' in columns or 'start' in columns):
        raise ValueError('mixed_scope')
    def read(fields):
        return csv_service.inspect_export(dict(template, columns=fields), data,
                                          currency='XXX', product=product)
    header, facts = read(columns)
    if (not header or _label(header[index]) not in _SETTLEMENT
            or sum(_label(text) in _SETTLEMENT for text in header) != 1
            or (expected is not None and header != expected)):
        raise ValueError('header')
    other_header, other = read(dict(columns, description=index))
    csv_facts.require(other_header == header and not facts['coverage']['declared']
                      and {k:v for k,v in facts.items() if k != 'transactions'} ==
                          {k:v for k,v in other.items() if k != 'transactions'})
    units = set()
    for row, projected in zip(facts['transactions'], other['transactions'], strict=True):
        csv_facts.require(all(row[k] == projected[k] for k in row if k != 'description'))
        code = projected['description']
        if not re.fullmatch('[A-Z]{3}', code) or code in ('XXX', 'XTS'):
            raise ValueError('currency')
        units.add(code)
        row['currency'] = code
    if not units:
        raise ValueError('currency')
    return header, dict(facts, currency=None, currencies=sorted(units))


def parse_currencies(raw, data, *, currencies):
    """Replay only the pinned layout and previously declared settlement units."""
    try:
        template = json.loads(raw)
        product = template.pop('product')
        expected = template['layout'].pop('header')
        if not expected:
            raise ValueError('header')
        template['layout']['has_header'] = True
        _, facts = _multi(template, data, product, expected=expected)
        if not set(facts['currencies']) <= set(currencies):
            raise ValueError('currency')
        return facts
    except (KeyError, TypeError, AttributeError, RecursionError):
        raise ValueError('invalid_response') from None


def _inspect(entry, template, data, form):
    try:
        header, facts = csv_service.inspect_export(template, data, currency=form.get('currency'),
                                                   product=form['product'])
    except ValueError as exc:
        if str(exc).split(' ')[0] != 'mixed_scope' or entry['assumptions'] or entry['needs_currency']:
            raise
        header, facts = _multi(template, data, form['product'])
        if len(facts['currencies']) < 2:
            raise ValueError('mixed_scope') from None
    if header and not entry['needs_currency'] and _label(header[template['columns']['currency']]) in _PURCHASE:
        raise ValueError('currency_column')
    return header, facts


def _differences(selected, alternative):
    fields = {key for key in ('currency', 'identity_evidence') if selected[key] != alternative[key]}
    rows = {row['row']: row for row in selected['transactions']}
    for other in alternative['transactions']:
        row = rows.pop(other['row'], None)
        if row is None:
            fields.add('row')
            continue
        fields.update(k for k in ('booking_date', 'description', 'native_id') if row[k] != other[k])
        if row.get('currency') != other.get('currency'):
            fields.add('currency')
        a, b = Decimal(row['account_delta']), Decimal(other['account_delta'])
        if a.compare(0) != b.compare(0):
            fields.add('direction')
        if a.copy_abs() != b.copy_abs():
            fields.add('amount')
    if rows:
        fields.add('row')
    return sorted(fields)


def _alternatives(entries, selected, form, data, facts):
    """Recheck compatible column layouts through the isolated reader, never in the host."""
    original = selected['template']
    for entry in entries:
        rule = entry['template']
        if (entry is selected or rule['delimiter'] != original['delimiter']
                or rule['layout']['width'] != original['layout']['width']):
            continue
        rule.update(encoding=form['encoding'], decimal=form['decimal'])
        rule['layout']['has_header'] = entry['has_header']
        try:
            if facts.get('currencies') and not entry['needs_currency']:
                _, other = _inspect(entry, rule, data, form)
            else:
                other = csv_service.trial(rule, data, product=form['product'],
                                          currency=(facts['currency'] or 'XXX') if entry['needs_currency'] else None)
        except ValueError as exc:
            if str(exc) in ('service_unavailable', 'invalid_response', 'mapping_size', 'input_size'):
                raise
            continue
        yield dict(format_id=entry['format_id'], name=entry['name'], fields=_differences(facts, other))


def read(form, data, *, inspect=False, conflicts=None, registration=False):
    if form.get('digest') != DIGEST:
        raise ValueError('stale')
    entries = directory()['formats']
    entry = next((item for item in entries if item['format_id'] == form.get('format_id')), None)
    if entry is None:
        raise ValueError('stale')
    if inspect and not importable(entry):
        raise ValueError('preview_only')
    rule = rule_digest(entry)
    template = entry['template']
    keys = {'digest', 'format_id', 'product', 'encoding', 'decimal'}
    if entry['needs_currency'] or (inspect and not registration):
        keys.add('currency')
        if not form.get('currency'):
            raise ValueError('currency')
    if entry['assumptions']:
        keys.add('confirmed')
        if form.get('confirmed') != 'yes':
            raise ValueError('evidence')
    if (set(form) != keys or form['product'] not in ('deposit', 'credit_card')
            or form['encoding'] not in ('utf-8-sig', 'cp1252') or form['decimal'] not in ('.', ',')):
        raise ValueError('options')
    template.update(encoding=form['encoding'], decimal=form['decimal'])
    template['layout']['has_header'] = entry['has_header']
    if inspect and registration:
        header, facts = _inspect(entry, template, data, form)
    elif inspect:
        header, facts = csv_service.inspect_export(template, data, currency=form.get('currency'), product=form['product'])
    else:
        facts = csv_service.trial(template, data, currency=form.get('currency'), product=form['product'])
    if conflicts is not None:
        conflicts.extend(_alternatives(entries, entry, form, data, facts))
    if inspect:
        del template['layout']['has_header']
        template['layout']['header'] = header
        template['product'] = form['product']
        raw = json.dumps(template, ensure_ascii=False, separators=(',', ':'), sort_keys=True).encode()
        if len(raw) > 16384:
            raise ValueError('mapping_size')
        return ConfirmedLayout(raw, rule, entry['name'].replace(' · ', ' '), entry['source']), facts, header
    return facts
