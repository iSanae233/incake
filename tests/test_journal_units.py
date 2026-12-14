"""Checks for the native journal representation used across reports and imports."""
from datetime import date
from decimal import Decimal as D

from core.journal.core import convert, data, interpolate, prices
from core.journal.core.amount import Amount, from_string
from core.journal.core.inventory import Inventory
from core.journal.core.number import MISSING


def test_exact_lots_keep_identity_until_cost_projection():
    day = date(2026, 2, 1)
    a = data.Cost(D("7.42"), "CHF", day, "a")
    b = a._replace(label="b")
    inv = Inventory()
    inv.add_amount(Amount(D(2), "XYZ"), a)
    inv.add_amount(Amount(D(-1), "XYZ"), b)
    assert len(inv) == 2
    assert inv.reduce(convert.get_cost).get_currency_units("CHF") == Amount(D("7.42"), "CHF")
    inv.add_amount(Amount(D(-2), "XYZ"), a)
    assert list(inv) == [data.Position(Amount(D(-1), "XYZ"), b)]
    assert Inventory().is_empty()


def test_balance_weight_uses_cost_before_market_price():
    p = data.Posting("Assets:A", from_string("-1.250 XYZ"),
                     data.Cost(D("2.50"), "CAD", None, None), from_string("4.20 CAD"), None, None)
    assert convert.get_weight(p) == from_string("-3.125 CAD")
    assert convert.get_weight(p._replace(cost=None)) == from_string("-5.250 CAD")
    other = p._replace(units=from_string("3.12 CAD"), price=None, cost=None)
    residual = interpolate.compute_residual([p, other])
    assert residual.is_small(interpolate.infer_tolerances([p, other], {}))
    assert not residual.is_small({"CAD": D(0)})


def test_literal_sentinel_and_amount_are_compatible_with_historical_keys():
    assert str(MISSING) == "<class 'beancount.core.number.MISSING'>"
    assert str(from_string("1,000.002300 ABC")) == "1000.002300 ABC"


def test_newer_reverse_quote_wins_and_future_quote_is_ignored():
    month = date(2024, 1, 1)
    rates = prices.build_price_map([
        data.Price({}, month, "CHF", from_string("7.00 ABC")),
        data.Price({}, month.replace(day=2), "ABC", from_string("0.25 CHF")),
        data.Price({}, month.replace(day=4), "CHF", from_string("9.20 ABC")),
    ])
    assert prices.get_price(rates, "CHF/ABC", month.replace(day=3)) == (month.replace(day=2), D(4))
    assert prices.get_price(rates, "ABC/CHF")[1] == D(1) / D("9.20")
