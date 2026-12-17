"""Immutable, app-bundled trial layouts. No account binding or signed catalog entries."""
from hashlib import sha256
import json
from pathlib import Path

from core.adapters import csv_service

DIGEST = '3f221118c98dbd171efb7bcd6b7951d3758d03a76b0c4c72f77f45dcdac2213d'
CATALOG = Path(__file__).with_name('csv_trials.json')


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


def read(form, data):
    if form.get('digest') != DIGEST:
        raise ValueError('stale')
    entry = next((item for item in directory()['formats'] if item['format_id'] == form.get('format_id')), None)
    if entry is None:
        raise ValueError('stale')
    template = entry['template']
    keys = {'digest', 'format_id', 'product', 'encoding', 'decimal'}
    if entry['needs_currency']:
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
    return csv_service.trial(template, data, currency=form.get('currency'), product=form['product'])
