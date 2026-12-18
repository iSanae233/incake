""
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path

from core.adapters import csv_service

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


def read(form, data, *, inspect=False):
    if form.get('digest') != DIGEST:
        raise ValueError('stale')
    entry = next((item for item in directory()['formats'] if item['format_id'] == form.get('format_id')), None)
    if entry is None:
        raise ValueError('stale')
    if inspect and not importable(entry):
        raise ValueError('preview_only')
    rule = rule_digest(entry)
    template = entry['template']
    keys = {'digest', 'format_id', 'product', 'encoding', 'decimal'}
    if entry['needs_currency'] or inspect:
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
    if inspect:
        header, facts = csv_service.inspect_export(template, data, currency=form.get('currency'), product=form['product'])
        del template['layout']['has_header']
        template['layout']['header'] = header
        template['product'] = form['product']
        raw = json.dumps(template, ensure_ascii=False, separators=(',', ':'), sort_keys=True).encode()
        if len(raw) > 16384:
            raise ValueError('mapping_size')
        return ConfirmedLayout(raw, rule, entry['name'].replace(' · ', ' '), entry['source']), facts, header
    return csv_service.trial(template, data, currency=form.get('currency'), product=form['product'])
