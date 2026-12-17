"""Offline checks using invented, fixed-width bank exports only."""
import csv
import io
import json
from pathlib import Path
import runpy
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parent
R = runpy.run_path(str(ROOT / "check.py"))
Invalid = R["Invalid"]


def mapping(*, header=None, width=4, skip=0, footer=0, reverse=False, cols=None, **extra):
    spec = dict(id="sample", revision=1, product="deposit", date="YMD",
                encoding="utf-8-sig", delimiter=",", decimal=".",
                columns=cols or dict(booking_date=0, description=1, delta=2),
                layout=dict(header=header, width=width, skip=skip, footer=footer, reverse=reverse))
    return json.dumps({**spec, **extra}).encode()


def rows(*records):
    text = io.StringIO()
    csv.writer(text).writerows(records)
    return text.getvalue().encode()


def parse(m, data, unit="EUR"):
    return R["parse"](m, data, currency_hint=unit)


A = ["2026-02-01", "Travel", "-12.30", "2026-01-31"]
B = ["2026-02-02", "Refund", "4.25", "2026-01-31"]
HEAD = ["Booked", "Description", "Amount", "Purchased"]


class Layout(unittest.TestCase):
    def test_only_the_selected_date_is_used(self):
        data = rows(HEAD, A)
        e = parse(mapping(header=HEAD), data)["transactions"][0]
        self.assertEqual(e, dict(row=2, booking_date="2026-02-01", description="Travel",
                                 native_id=None, account_delta="-12.30"))
        alt = mapping(header=HEAD, cols=dict(booking_date=3, delta=2, description=1))
        self.assertEqual(parse(alt, data)["transactions"][0]["booking_date"], "2026-01-31")
        with self.assertRaisesRegex(Invalid, "date"):
            parse(mapping(header=HEAD), rows(HEAD, ["", *A[1:]]))

    def test_header_order_and_ignored_columns(self):
        for header in (HEAD[::-1], HEAD[:-1], HEAD + ["Extra"]):
            with self.subTest(header=header), self.assertRaisesRegex(Invalid, "header"):
                parse(mapping(header=HEAD), rows(header, A))
        with self.assertRaisesRegex(Invalid, "column_count"):
            parse(mapping(), rows(A, B[:-1]))

    def test_logical_row_numbers_and_margins(self):
        data = rows(["Report"], HEAD, [A[0], "A\nB", *A[2:]], B, ["End"])
        facts = parse(mapping(header=HEAD, skip=1, footer=1), data)
        self.assertEqual([t["row"] for t in facts["transactions"]], [3, 4])
        self.assertEqual(facts["record_count"], 2)
        self.assertEqual(facts["coverage"]["declared"], [])
        self.assertEqual(parse(mapping(), rows(A))["transactions"][0]["row"], 1)
        for option in (dict(skip=1), dict(footer=1)):
            with self.assertRaisesRegex(Invalid, "unexpected_record"):
                parse(mapping(**option), rows(A, B))

    def test_margin_does_not_hide_a_damaged_movement(self):
        with self.assertRaisesRegex(Invalid, "unexpected_record"):
            parse(mapping(footer=1), rows(A, ["bad", "Charge", "-7.24", ""]))
        with self.assertRaisesRegex(Invalid, "layout_header"):
            parse(mapping(header=["Date", "Amount", "Amount", "Memo"]), rows(A))

    def test_missing_column_is_not_an_empty_cell(self):
        with self.assertRaisesRegex(Invalid, "currency_required"):
            parse(mapping(), rows(A), None)
        self.assertIsNone(parse(mapping(), rows(A))["identity_evidence"])
        m = mapping(cols=dict(currency=3, booking_date=0, description=1, delta=2))
        for v in ("USD", "", "EUR ", "eur"):
            with self.assertRaisesRegex(Invalid, "currency"):
                parse(m, rows([*A[:3], v]))
        for value in ("", " EUR", "EUR ", 0):
            with self.assertRaisesRegex(Invalid, "currency"):
                parse(mapping(), rows(A), value)

    def test_first_and_second_identifiers_must_be_stable(self):
        m = mapping(width=5, cols=dict(booking_date=0, description=1, delta=2, identity=3,
                                       identity_check=4))
        row = [*A[:3], "DEMO-PRIMARY", "DEMO-OTHER"]
        facts = parse(m, rows(row, row))
        self.assertEqual(facts["identity_evidence"], "DEMO-PRIMARY")
        self.assertNotIn("DEMO-OTHER", json.dumps(facts))
        for i in (3, 4):
            for bad, code in (("DEMO-B", "mixed_scope"), ("", "identity")):
                other = list(row)
                other[i] = bad
                with self.assertRaisesRegex(Invalid, code):
                    parse(m, rows(row, other))

    def test_formats_are_explicit(self):
        for style, date in (("YMD", "2026-02-01"), ("YMD_SLASH", "2026/02/01"),
                            ("YMD_COMPACT", "20260201"), ("DMY", "01/02/2026"),
                            ("DMY_DOT", "01.02.2026"), ("DMY_DASH", "01-02-2026"),
                            ("MDY", "02/01/2026")):
            with self.subTest(style=style):
                self.assertEqual(R["parse_day"](date, style, 1), "2026-02-01")
        for date in ("2026-02-29", "2026-2-1", "2026-13-04", "2026-03-01 ", "２０２６-01-01"):
            with self.assertRaises(Invalid):
                R["parse_day"](date, "YMD", 1)
        self.assertEqual(R["parse_day"]("03/04/2026", "MDY", 1), "2026-03-04")
        self.assertEqual(R["parse_day"]("03/04/2026", "DMY", 1), "2026-04-03")

    def test_invalid_dates_and_times_never_fall_back_to_a_prefix(self):
        for style, value in [
            ("YMD_HMS", "2026-02-01 24:00:00"), ("YMD_HMS", "2026-02-01 23:59:60"),
            ("YMD_HMS", "2026-02-01"), ("YMD_HMS_UTC", "2026-02-01 23:01:23 +0800"),
            ("YMD_HMS_MS", "2026-02-01 23:59:59.0001"), ("DMY_HM", "01/02/2026 06:60"),
            ("MDY_HMS_12", "02/01/2026 0:01:23 pm"), ("MDY_SEP", "02#01#2026"),
            ("D_MON_Y", "29 Feb 2026"), ("D_MON_Y", "01 Xxx 2026"), ("D_MON_Y", "01 Mar 2026\n"),
            ("DMY_YY_69", "29/02/01"), ("YMD_DOT_END", "2026.02.01"),
        ]:
            with self.subTest(value=value), self.assertRaisesRegex(Invalid, r"date \(row 2\)"):
                parse(mapping(header=HEAD, date=style), rows(HEAD, [value, *A[1:]]))

    def test_periods_and_margins_use_the_configured_date(self):
        spec = mapping(date="D_MON_Y", width=5, footer=1,
                       cols=dict(booking_date=0, description=1, delta=2, start=3, end=4))
        data = [["", "", "", "01 Feb 2024", "29 Feb 2024"], ["29 Feb 2024", "Tea", "-2", "", ""]]
        facts = parse(spec, rows(*data, ["End"]))
        self.assertEqual(facts["coverage"]["declared"][0]["end"], "2024-02-29")
        with self.assertRaisesRegex(Invalid, "unexpected_record"):
            parse(spec, rows(*data, ["01 Mar 2024"]))

    def test_card_sign_is_normalized_once(self):
        data = rows([A[0], "Purchase", "100.00", ""], [A[0], "Refund", "-20.00", ""],
                    [B[0], "Payment", "-80.00", ""])
        facts = parse(mapping(reverse=True, product="credit_card"), data)
        self.assertEqual([x["account_delta"] for x in facts["transactions"]],
                         ["-100.00", "20.00", "80.00"])

    def test_layout_validation(self):
        for spec in [dict(width=True), dict(width=257), dict(skip=65), dict(footer=-1),
                     dict(header=[""]*4), dict(header=HEAD[:3]), dict(product="loan"),
                     dict(cols=dict(booking_date=True, description=1, delta=2)),
                     dict(cols=dict(booking_date=1, description=1, delta=2)),
                     dict(cols=dict(booking_date=-1, description=1, delta=2)),
                     dict(cols=dict(booking_date=4, description=1, delta=2)),
                     dict(cols=dict(booking_date=0, description=1, delta=2, identity_check=3)),
                     dict(reverse=True, cols=dict(booking_date=0, description=1, debit=2, credit=3))]:
            with self.subTest(spec=spec), self.assertRaises(Invalid):
                R["mapping"](mapping(**spec))

    def test_fixture_currency_never_leaks_into_preview(self):
        folder = ROOT / "connectors/harbor-deposit"
        cmd = [sys.executable, "-ISB", str(ROOT / "check.py"), "preview", str(folder),
               "--file", str(folder / "fixtures/sample.csv")]
        result = subprocess.run(cmd, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stderr.strip(), b"currency_required")
        result = subprocess.run(cmd + ["--currency", "JPY", "--show-facts"], capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout)["currency"], "JPY")


if __name__ == "__main__":
    unittest.main()
