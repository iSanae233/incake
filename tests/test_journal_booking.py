"""Local, synthetic journal inputs. No external engine, credentials or account setup."""
from datetime import date
from decimal import Decimal

import pytest

from core.journal import loader
from core.journal.core import data


HEADER = """2026-01-01 open Assets:Bank USD,EUR
2026-01-01 open Equity:Seed
2026-01-01 open Expenses:Goods
"""
LOTS = """2026-01-02 * "lot one"
  Assets:Shares  2 ITEM {8 USD}
  Assets:Bank   -16 USD
2026-01-03 * "lot two"
  Assets:Shares  3 ITEM {10 USD}
  Assets:Bank   -30 USD
"""


def read(source, method="STRICT"):
    return loader.load_string(HEADER + f'2026-01-01 open Assets:Shares ITEM "{method}"\n' + source)


def checked(source, method="STRICT"):
    entries, errors, _ = read(source, method)
    assert not errors, errors
    return [e for e in entries if isinstance(e, data.Transaction)]


def test_pad_assertion_and_postings_preserve_evidence_and_opening_semantics():
    txns = checked("""2026-01-02 pad Assets:Bank Equity:Seed
2026-01-03 * "first"
  Assets:Bank -5.00 USD
  Expenses:Goods
2026-01-04 balance Assets:Bank 10.00 USD
2026-01-04 balance Assets:Bank 7 EUR
2026-01-04 * "next"
  Assets:Bank -3.00 USD
  Expenses:Goods
2026-01-05 balance Assets:Bank 7.00 USD
""")
    assert [(t.flag, t.date.day) for t in txns] == [('P', 2), ('P', 2), ('*', 3), ('*', 4)]
    assert [p.units.number for p in (txns[0].postings[0], txns[1].postings[0])] == [15, 7]
    assert txns[0].meta["lineno"] == 5
    assert [p.meta["lineno"] for p in txns[0].postings] == [9, 9]
    assert txns[0].narration == "(Padding inserted for Balance of 10.00 USD for difference 15.00 USD)"
    assert txns[2].postings[1].meta["__automatic__"]


def test_parent_balance_recognizes_descendants_once():
    checked("""2026-01-01 open Assets:Bank:Sub USD
2026-01-01 open Assets:Banking USD
2026-01-02 * "scopes"
  Assets:Bank:Sub 12 USD
  Assets:Banking 10 USD
  Equity:Seed
2026-01-03 balance Assets:Bank 12 USD
""")


def test_unused_pad_never_masks_later_mismatch():
    entries, errors, _ = read("""2026-01-02 pad Assets:Bank Equity:Seed
2026-01-03 balance Assets:Bank 0 USD
2026-01-04 balance Assets:Bank 9 USD
""")
    assert [type(e).__name__ for e in errors] == ["PadError", "BalanceError"]
    assert entries[-1].diff_amount == data.Amount(Decimal("-9"), "USD")


@pytest.mark.parametrize("method,amounts", [
    ("FIFO", [(-2, 8), (-2, 10)]),
    ("HIFO", [(-3, 10), (-1, 8)]),
    ("LIFO", [(-3, 10), (-1, 8)]),
])
def test_reductions_consume_matching_lots_with_booked_cost_not_sale_quote(method, amounts):
    sale = checked(LOTS + """2026-01-04 * "sale"
  Assets:Shares -4 ITEM {} @ 30 USD
  Assets:Bank 120 USD
  Equity:Seed
""", method)[-1]
    assert [(p.units.number, p.cost.number) for p in sale.postings[:2]] == amounts
    assert [p.cost.date.day for p in sale.postings[:2]] == ([2, 3] if method == "FIFO" else [3, 2])
    assert sale.postings[-1].units.number == -120 - sum(n * cost for n, cost in amounts)


def test_strict_matches_explicit_date_and_currency():
    sale = checked(LOTS + """2026-01-04 * "choose second lot"
  Assets:Shares -2 ITEM {10 USD, 2026-01-03}
  Assets:Bank 35 USD
  Equity:Seed
""")[-1]
    assert sale.postings[0].cost.date == date(2026, 1, 3)
    assert sale.postings[2].units.number == -15


@pytest.mark.parametrize("units", ["-1 ITEM {}", "-1 ITEM {11 USD}", "-4 ITEM {10 USD}",
                                    "-1 ITEM {8 EUR}", "-1 ITEM {8 USD, 2026-01-03}"])
def test_ambiguous_or_missing_lots_are_not_booked(units):
    _, errors, _ = read(LOTS + f"""2026-01-04 * "sale"
  Assets:Shares {units}
  Equity:Seed
""")
    assert [type(e).__name__ for e in errors] == ['ReductionError']


def test_failed_split_does_not_consume_inventory():
    entries, errors, _ = read(LOTS + """2026-01-04 * "duplicate"
  Assets:Shares -2 ITEM {8 USD}
  Assets:Shares -2 ITEM {8 USD}
  Equity:Seed
2026-01-05 * "later"
  Assets:Shares -2 ITEM {8 USD}
  Equity:Seed
""")
    assert len(errors) == 1
    assert entries[-1].postings[0].cost.number == 8


def test_local_currency_interpolation_preserves_scale_and_per_currency_residuals():
    txn = checked("""2026-01-02 * "separate balances"
  Assets:Bank 1.20 USD
  Assets:Bank 4.567890123456 EUR
  Equity:Seed
""")[0]
    assert [str(p.units) for p in txn.postings] == [
        '1.20 USD', '-1.20 USD', '4.567890123456 EUR', '-4.567890123456 EUR']


def test_total_cost_and_price_are_distinct():
    txns = checked("""2026-01-02 * "lot"
  Assets:Shares 3 ITEM {{12 USD}}
  Assets:Bank
2026-01-03 * "exchange"
  Assets:Bank -3 EUR @@ 6 USD
  Assets:Bank
""")
    assert txns[0].postings[0].cost.number == 4
    assert txns[0].postings[1].units.number == -12
    assert txns[1].postings[0].price.number == 2
    assert txns[1].postings[1].units.number == 6


@pytest.mark.parametrize("source,reason", [
    ("2026-01-01 open Assets:Bank", "Duplicate open"),
    ('2026-01-02 * "bad"\n  Assets:Bank -5 USD\n  Assets:Other 5 USD', "unknown account"),
    ('2026-01-02 * "bad"\n  Assets:Bank -5 JPY\n  Equity:Seed', "Invalid currency"),
    ('2026-01-02 close Assets:Bank\n2026-01-03 * "bad"\n  Assets:Bank -5 USD\n  Equity:Seed', "inactive"),
    ('2026-01-02 * "bad"\n  Assets:Bank -5 USD\n  Equity:Seed 4 USD', "does not balance"),
    ('2026-01-02 * "bad"\n  Assets:Bank -5 USD\n  Equity:Seed\n  Expenses:Goods', "missing numbers"),
])
def test_hard_validation_failures_are_distinct_from_balance_checks(source, reason):
    _, errors, _ = read(source + "\n")
    assert any(reason in e.message and 'Balance' not in type(e).__name__ for e in errors)


def test_recursive_includes_keep_provenance_and_independent_reads(tmp_path):
    main = tmp_path / 'main.bean'
    child = tmp_path / 'child.bean'
    main.write_text(HEADER + 'include "child.bean"\n')
    child.write_text('2026-01-03 * "a"\n  Assets:Bank 2 USD\n  Equity:Seed\n')
    entries, errors, options = loader.load_file(main)
    assert not errors and set(options["include"]) == {str(main), str(child)}
    assert entries[-1].meta['filename'] == str(child)
    child.write_text('include "main.bean"\n')
    assert any('Duplicate' in e.message for e in loader.load_file(main)[1])


def test_ledger_cannot_supply_python_extension(tmp_path, monkeypatch):
    module = tmp_path / 'private_journal_test_plugin.py'
    module.write_text('raise AssertionError("must not execute")\n')
    monkeypatch.syspath_prepend(str(tmp_path))
    main = tmp_path / 'main.bean'
    main.write_text(HEADER + f'plugin "{module.stem}"\n')
    assert any("journal directory" in e.message for e in loader.load_file(main)[1])


def test_encrypted_journal_fails_without_starting_any_keyring(tmp_path):
    path = tmp_path / 'book.gpg'
    path.write_text(HEADER)
    entries, errors, _ = loader.load_file(path)
    assert not entries and len(errors) == 1 and "Encrypted journal" in errors[0].message


def test_fixed_total_cannot_be_overridden_by_short_position_interpolation():
    _, errors, _ = read("""2026-01-02 * "unproven unit cost"
  Assets:Shares -2 ITEM {# 100 USD}
  Assets:Bank 10 USD
""")
    assert len(errors) == 1 and "fixed total" in errors[0].message


def test_reduction_cannot_use_auto_income_to_bridge_an_unproven_fx_rate():
    purchase = """2026-01-02 * "buy"
  Assets:Shares 2 ITEM {10 EUR}
  Assets:Bank -20 EUR
"""
    sale = """2026-01-03 * "sell"
  Assets:Shares -2 ITEM {}
  Assets:Bank 20 USD
  Equity:Seed
"""
    entries, errors, _ = read(purchase + sale)
    assert len(errors) == 1 and "No position matches" in errors[0].message
    assert entries[-1].postings == []
    valid = checked(purchase + sale.replace("20 USD", "20 USD @ 1 EUR"))
    assert len(valid[-1].postings) == 2
    assert valid[-1].postings[0].cost.currency == "EUR"


def test_zero_tolerance_affects_both_assertion_and_pad_and_preserves_original_error():
    strict = 'option "tolerance_multiplier" "0"\n'
    transactions = """2026-01-03 * "deposit"
  Assets:Bank 9.99 USD
  Equity:Seed -9.99 USD
2026-01-04 balance Assets:Bank 10.00 USD
"""
    entries, errors, _ = read(strict + transactions)
    assert len(errors) == 1 and type(errors[0]).__name__ == "BalanceError"
    assert errors[0].entry.diff_amount is None
    assert entries[-1].diff_amount == data.Amount(Decimal("-0.01"), "USD")
    padded = checked(strict + '2026-01-02 pad Assets:Bank Equity:Seed\n' + transactions)
    assert padded[0].flag == "P"
    assert str(padded[0].postings[0].units) == "0.01 USD"
    assert not read(transactions)[1]


def test_rounded_zero_still_has_an_account_and_evidence():
    sale = """2026-01-02 * "sale"
  Assets:Shares -1 ITEM @ 10.004 USD
  Assets:Bank 10.00 USD
  Expenses:Fees
    memo: "fee-01"
"""
    entries, errors, _ = read(sale)
    assert len(errors) == 1 and "unknown account 'Expenses:Fees'" in errors[0].message
    assert len(entries[-1].postings) == 3
    fee = entries[-1].postings[-1]
    assert str(fee.units) == "0.00 USD"
    assert fee.meta["memo"] == "fee-01" and fee.meta["__automatic__"]
    assert checked('2026-01-01 open Expenses:Fees USD\n' + sale)[0].postings[-1].units == fee.units


@pytest.mark.parametrize("fallback,override,expected", [
    ("0.01", "", "-2.13 EUR"),
    ("0.05", "", "-2.1 EUR"),
    ("0.0025", "", "-2.135 EUR"),
    ("0.01", 'option "inferred_tolerance_default" "EUR:0"\n', "-2.13489000 EUR"),
])
def test_wildcard_tolerance_controls_only_currencies_without_own_tolerance(fallback, override, expected):
    setup = f'option "inferred_tolerance_default" "*:{fallback}"\n' + override
    txn, = checked(setup + """2026-01-02 * "exchange"
  Assets:Bank 10.00 USD @ 0.213489 EUR
  Assets:Bank
""")
    assert str(txn.postings[-1].units) == expected


def test_interpolated_partial_cost_rounds_once_after_recombining_explicit_total():
    txn, = checked("""2026-01-02 * "partial cost"
  Assets:Shares 3 ITEM {# 10 USD}
  Assets:Bank -20.00 USD
""")
    assert txn.postings[0].cost.number == Decimal("20") / 3
