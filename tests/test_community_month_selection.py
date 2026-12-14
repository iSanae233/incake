"""A month selects rows, never a cropped original or an inferred balance."""
from hashlib import sha256

import pytest


from core import community_statements as service
from core.source_rules import statement_summary
from importers.community_csv import Importer
from core.adapters import community_catalog
from test_community_manual import BANK, CARD, make, post
from community_fixtures import synthetic_institutions

pytestmark = pytest.mark.usefixtures("synthetic_institutions")


JAN, FEB = '2026-01', '2026-02'
HEADER = b'Date,Description,Amount\n'
EARLY = b'2026-01-03,Shop,-4.00\n'
LATE = b'2026-01-29,Market,-6.00\n'
NEXT = b'2026-02-01,Return,2.00\n'
PERIOD = b'Cuenta;Divisa;Inicio;Fin;Fecha;Concepto;Cargo;Abono;Inicial;Final\n'


def save(client, key, **inputs):
    preview = post(client, key, **inputs)
    assert preview.status_code == 200 and preview.json['can_save'], preview.json
    result = post(client, key, **inputs, token=preview.json['preview_token'])
    assert result.status_code == 201, result.json
    assert preview.json['statement_summary'] == result.json['statement_summary']
    return result.json


@pytest.mark.parametrize('fmt,account', [('harbor-deposit', BANK), ('harbor-card', CARD)])
def test_one_original_two_months_no_implicit_writes(tmp_path, fmt, account):
    client, ids = make(tmp_path)
    owner = ids[account]
    raw = HEADER + NEXT + LATE + EARLY + EARLY
    options = dict(data=raw, currency='USD', owner=owner)
    provider = 'csv_' + fmt.replace('-', '_')
    channel, = [c for c in community_catalog.providers() if c['id'] == provider]
    for month, selected, incoming, outgoing in [(JAN, [3, 4, 5], '0', '14.00'), (FEB, [2], '2.00', '0')]:
        preview = post(client, fmt, month=month, **options).json
        assert [r['row'] for r in preview['preview_rows']] == selected
        saved = save(client, fmt, month=month, **options)
        path = tmp_path / 'imports' / month / saved['name']
        assert path.read_bytes() == raw
        if month == JAN:
            assert not (tmp_path / 'imports' / FEB).exists()
        _, facts, summary = service.read_statement(tmp_path, month, provider, owner, path)
        assert summary == saved['statement_summary'] == statement_summary(summary)
        assert summary['file_sha256'] == sha256(raw).hexdigest()
        assert summary['transaction_count'] == len(selected)
        assert summary['outside_month_count'] == 4 - len(selected)
        assert (summary['inflow'], summary['outflow']) == (incoming, outgoing)
        assert not summary['complete'] and not summary['declared']
        assert [r['row'] for r in facts['transactions']] == selected
        importer = Importer(tmp_path, month, channel, {})
        assert importer.identify(path)
        assert [t.meta['source_row'] for t in importer.extract(path)] == selected
        assert save(client, fmt, month=month, **options)['unchanged']


def test_partial_cycles_cannot_erase_rows_even_with_a_fresh_token(tmp_path):
    client, ids = make(tmp_path)
    owner = ids[CARD]
    options = dict(currency='USD', owner=owner)
    fmt = 'harbor-card'
    original = HEADER + EARLY + EARLY + NEXT
    prior = save(client, fmt, data=original, **options)
    path = tmp_path / 'imports' / JAN / prior['name']
    replacement = dict(overwrite='true', expected_version=prior['version'])
    for partial in (HEADER + LATE + NEXT, HEADER + LATE, HEADER + EARLY + LATE + NEXT):
        result = post(client, fmt, data=partial, **options).json
        assert not result['can_save'] and 'preview_token' not in result and '合并导出' in result['detail']
        # Simulate a direct caller with a valid token. Admission must enforce the same rule.
        binding, _, summary = service.validate_upload(tmp_path, JAN, 'csv_harbor_card', owner, partial)
        token = service.preview_token(tmp_path, JAN, binding, summary)
        rejected = post(client, fmt, data=partial, token=token, **options, **replacement)
        assert rejected.status_code == 409 and '合并导出' in rejected.json['detail']
        assert path.read_bytes() == original
    merged = HEADER + LATE + EARLY + EARLY
    updated = save(client, fmt, data=merged, **options, **replacement)
    assert updated['replaced'] and updated['statement_summary']['transaction_count'] == 3


def test_intersections_retain_only_original_boundary_balances(tmp_path):
    client, ids = make(tmp_path)
    raw = PERIOD + (b'A;USD;15/01/2026;15/02/2026;;;;;100,00;97,00\n'
                    b'A;USD;;;31/01/2026;One;5,00;;;\n'
                    b'A;USD;;;01/02/2026;Two;;2,00;;\n')
    fields = dict(currency='USD', identity='A', owner=ids[BANK])
    for invalid in (raw.replace(b'2,00;;', b'3,00;;'), raw.replace(b'A;USD;;;01', b'B;USD;;;01'),
                    raw.replace(b'A;USD;;;01', b'A;EUR;;;01'), raw.replace(b'01/02', b'31/02')):
        assert post(client, 'south-demo', data=invalid, **fields).status_code == 400
    assert not service.stored(tmp_path)
    jan = save(client, 'south-demo', data=raw, **fields)['statement_summary']
    feb = save(client, 'south-demo', data=raw, month=FEB, **fields)['statement_summary']
    assert jan['declared'] == [dict(row=2, start='2026-01-15', end='2026-01-31', opening='100.00', closing=None)]
    assert feb['declared'] == [dict(row=2, start='2026-02-01', end='2026-02-15', opening=None, closing='97.00')]
    assert jan['gaps'] == [dict(start='2026-01-01', end='2026-01-14')]
    assert feb['gaps'] == [dict(start='2026-02-16', end='2026-02-28')]
    for summary in (jan, feb):
        assert not summary['complete'] and summary['opening'] is summary['closing'] is None


def test_explicit_empty_month_and_noncontiguous_ranges(tmp_path):
    client, ids = make(tmp_path)
    options = dict(currency='USD', identity='A', owner=ids[BANK])
    raw = PERIOD + (b'A;USD;01/01/2026;10/01/2026;;;;;20,00;20,00\n'
                    b'A;USD;20/01/2026;10/03/2026;;;;;20,00;18,00\n'
                    b'A;USD;;;01/03/2026;Later;2,00;;;\n')
    jan = save(client, 'south-demo', data=raw, **options)['statement_summary']
    assert jan['gaps'] == [dict(start='2026-01-11', end='2026-01-19')]
    assert jan['opening'] == '20.00' and jan['closing'] is None
    feb = save(client, 'south-demo', data=raw, month=FEB, **options)['statement_summary']
    assert feb['complete'] and feb['transaction_count'] == 0 and feb['outside_month_count'] == 1
    assert feb['observed'] is feb['opening'] is feb['closing'] is None
    assert feb['declared'] == [dict(row=3, start='2026-02-01', end='2026-02-28', opening=None, closing=None)]
    assert not post(client, 'south-demo', data=raw, month='2026-04', **options).json['can_save']
