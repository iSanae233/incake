"""Synthetic journal cases with an independent canonical-text expectation."""
from datetime import date
from decimal import Decimal, localcontext
from io import BytesIO, StringIO

import pytest

from core.journal.core import data
from core.journal.core.number import MISSING
from core.journal.parser import parser, printer


def read(text, **kwargs):
    entries, errors, options = parser.parse_string(text, **kwargs)
    assert not errors, errors
    return entries, options


def test_statement_file_keeps_exact_lines_and_unfilled_legs():
    body = ('**** fixtures/bank.csv\r\n\r\n'
            '2026-01-03 * "Shop; A" "午餐" #second #food ^txn-1 ; comment\r\n'
            '  source_id: "synthetic"\r\n'
            '  Assets:Wallet -11.50 USD @ 7.80 HKD\r\n'
            '    memo: "fee \\"A\\""\r\n'
            '  Expenses:Meal\r\n')
    entries, errors, _ = parser.parse_file(BytesIO(body.encode()), report_filename='preview.bean',
                                          report_firstline=10)
    assert not errors
    txn, = entries
    assert txn.meta == {'filename': 'preview.bean', 'lineno': 12, 'source_id': 'synthetic'}
    assert txn.postings[0].meta == {'filename': 'preview.bean', 'lineno': 14, 'memo': 'fee "A"'}
    assert txn.postings[1].units is MISSING
    assert printer.format_entry(txn) == (
        '2026-01-03 * "Shop; A" "午餐" #food #second ^txn-1\n'
        '  source_id: "synthetic"\n'
        '  Assets:Wallet  -11.50 USD @ 7.80 HKD\n'
        '    memo: "fee \\"A\\""\n'
        '  Expenses:Meal\n'
    )


def test_document_paths_and_options_are_local_to_the_file(tmp_path):
    file = tmp_path / 'input.bean'
    file.write_text('''option "title" "A"
option "operating_currency" "GBP"
option "documents" "docs"
option "booking_method" "FIFO"
option "inferred_tolerance_default" "GBP:0.01"
include "part/*.bean"
plugin "synthetic.no-execution" "example"
2026-02-02 document Assets:Wallet "docs/stub.pdf" #proof
''', encoding='utf-8')
    entries, errors, settings = parser.parse_file(file)
    assert not errors
    assert entries[0].filename == str(tmp_path / 'docs' / 'stub.pdf')
    assert entries[0].tags == {'proof'}
    assert settings['include'] == ['part/*.bean']
    assert settings['plugin'] == [('synthetic.no-execution', 'example')]
    assert settings['documents'] == ['docs']
    assert settings['booking_method'] == data.Booking.FIFO
    assert settings['operating_currency'] == ['GBP']
    assert settings['inferred_tolerance_default'] == {'GBP': Decimal('0.01')}
    _, other = read('')
    for key in ('include', 'plugin', 'documents', 'operating_currency', 'inferred_tolerance_default'):
        assert not other[key]


def test_canonical_directive_columns_and_order():
    entries, _ = read('''2026-02-03 close Assets:Bank
2026-02-03 price XYZ 13.090 USD
2026-02-03 balance Assets:Bank 1234.20 ~ 0.01 USD
2026-02-03 open Assets:Bank USD, EUR "FIFO"
2026-02-03 custom "period" 1
''')
    assert [type(e) for e in entries] == [data.Open, data.Balance, data.Price, data.Custom, data.Close]
    out = StringIO()
    printer.print_entries(entries, file=out)
    assert out.getvalue() == (
        '2026-02-03 open Assets:Bank                                     USD,EUR "FIFO"\n\n'
        '2026-02-03 balance Assets:Bank                                     1234.20 ~ 0.01 USD\n\n'
        '2026-02-03 price XYZ                                13.090 USD\n\n'
        '2026-02-03 custom "period" 1\n\n'
        '2026-02-03 close Assets:Bank\n'
    )


def test_cost_price_expressions_and_currency_sign():
    entries, _ = read('''2026-02-01 ! "Example"
  Assets:Shares 2 XYZ {1.20 # 0.25 EUR, 2025-01-02, "one"}
  Assets:Shares -4 XYZ {{25 EUR}} @@ 24.00 EUR
  Equity:Balance (1,200.01 - 1) * 2 EUR
''')
    a, b, c = entries[0].postings
    assert a.cost == data.CostSpec(Decimal('1.20'), Decimal('0.25'), 'EUR', date(2025, 1, 2), 'one', False)
    assert b.cost == data.CostSpec(Decimal('0'), Decimal('25'), 'EUR', None, None, False)
    assert b.price == data.Amount(Decimal('6.00'), 'EUR')
    assert c.units.number == Decimal('2398.02')
    rendered = printer.format_entry(entries[0])
    assert '{0 # 25 EUR} @ 6.00 EUR' in rendered
    assert rendered == printer.format_entry(read(rendered)[0][0])


def test_multiline_strings_and_scaling():
    source = '''2026-03-02 * "one
two" #multi
  active: TRUE
  on_date: 2026-03-01
  Assets:Crypto  0.000000000001 TOKEN
  Equity:Initial -0.000000000001 TOKEN
'''
    with localcontext() as ctx:
        ctx.prec = 70
        entries, _ = read(source.encode())
    txn = entries[0]
    assert txn.narration == 'one\ntwo'
    assert txn.meta['active'] is True
    assert txn.meta['on_date'] == date(2026, 3, 1)
    assert txn.postings[0].meta['lineno'] == 5
    assert '0.000000000001 TOKEN' in printer.format_entry(txn)


@pytest.mark.parametrize('leg', [
    'Assets:Cash 3 / 0 EUR', 'Assets:Cash 1.00 EUR trailing',
    'Assets:Cash 1.2.3 EUR', 'Assets:Cash 1 USD @ -2 EUR',
    'Assets:Cash 1 USD {3 CAD} @ 1 CNY', 'Assets:Cash (2 + 1 USD',
    'Assets:Cash 1.0 USD {1 CAD, 2 CAD}',
    'Assets:Cash NaN USD', 'Assets:Cash __import__("os") USD',
])
def test_malformed_record_never_attaches_to_its_neighbor(leg):
    entries, errors, _ = parser.parse_string(
        '2026-01-01 open Assets:One\n2026-01-02 * "txn"\n  ' + leg +
        '\n  Assets:One -1 USD\n2026-01-03 close Assets:One\n', report_filename='test.bean')
    assert [type(e) for e in entries] == [data.Open, data.Close]
    assert errors and errors[0].source['lineno'] == 3
    out = StringIO()
    printer.print_errors(errors, file=out)
    assert out.getvalue().startswith('test.bean:3:')


def test_invalid_utf8_and_unterminated_string_are_errors():
    for raw in [b'\xff', '2026-01-01 * "unterminated\n', '2026-02-30 open Assets:Bad\n']:
        entries, errors, _ = parser.parse_string(raw)
        assert not entries and errors


def test_missing_currency_is_retained_for_booking():
    entries, _ = read('2026-01-01 * "test"\n  Expenses:Food 1.20')
    assert entries[0].postings[0].units.currency is MISSING


def test_print_entry_and_internal_fields():
    entries, _ = read('2026-01-01 * "test"\n  Assets:Main 1.00 EUR\n  Income:Fees')
    txn = entries[0]
    txn.meta['__tolerances__'] = {'EUR': Decimal('0.01')}
    out = StringIO()
    printer.print_entry(txn, file=out)
    assert out.getvalue() == ('2026-01-01 * "test"\n'
                              '  Assets:Main  1.00 EUR\n'
                              '  Income:Fees\n\n')
