"""Offline examples for manual entries, independent of any catalog or ledger."""
from decimal import Decimal
from pathlib import Path
import runpy
import unittest

mod = runpy.run_path(str(Path(__file__).with_name("manual_csv.py")))
parse, Invalid, template = (mod[k] for k in ("parse", "Invalid", "template"))


class ManualCSV(unittest.TestCase):
    def read(self, body, *, language="zh", product="deposit", currency="CNY"):
        return parse(template(language) + body.encode(), product=product, currency=currency)

    def invalid(self, data, code, row=None, *, currency="CNY", product="deposit"):
        with self.assertRaises(Invalid) as caught:
            parse(data, currency=currency, product=product)
        error = caught.exception
        self.assertEqual((error.code, error.row), (code, row))
        self.assertEqual(str(error), code if row is None else f"{code} (row {row})")
        self.assertNotIn("PRIVATE", repr(error))

    def test_templates_match_the_documented_bytes(self):
        for tag, heading in (("zh", "日期,摘要,金额"), ("en", "Date,Description,Amount")):
            self.assertEqual(template(tag), (heading + "\n").encode("utf-8-sig"))
            self.invalid(template(tag), "empty")
        self.invalid(b"", "empty")
        with self.assertRaises(Invalid):
            template("unknown")

    def test_both_languages_both_products_with_and_without_bom(self):
        for lang in ("en", "zh"):
            for product in ("deposit", "credit_card"):
                raw = template(lang) + '2026-04-05,"Café, ""tea""",-20.00\n'.encode()
                for buf in (raw, raw[3:].replace(b"\n", b"\r\n")):
                    facts = parse(buf, currency="EUR", product=product)
                    self.assertEqual(facts, {
                        "schema_version": "1.0-draft.1", "source_ref": "source-1",
                        "identity_evidence": None, "currency": "EUR",
                        "coverage": {"declared": [], "observed": {"start": "2026-04-05", "end": "2026-04-05"}},
                        "transactions": [dict(row=2, booking_date="2026-04-05",
                                              description='Café, "tea"', native_id=None, account_delta="-20.00")],
                        "record_count": 1})

    def test_duplicate_rows_are_independent_and_balances_are_not_evidence(self):
        bank = self.read("2026-04-01,Income,1000.00\n2026-04-05,Lunch,-20.00\n"
                         "2026-04-05,Lunch,-20.00\n2026-04-12,Payment,-80.00\n")
        card = self.read("2026-04-03,Purchase,-100.00\n2026-04-06,Refund,20.00\n"
                         "2026-04-12,Payment,80.00\n", product="credit_card")
        for facts, total in ((bank, 880), (card, 0)):
            self.assertEqual(sum(Decimal(t["account_delta"]) for t in facts["transactions"]), total)
            self.assertEqual(facts["coverage"]["declared"], [])
        self.assertEqual([t["row"] for t in bank["transactions"]], [2, 3, 4, 5])
        self.assertEqual([t["account_delta"] for t in card["transactions"]], ["-100.00", "20.00", "80.00"])

    def test_caller_selects_month_no_silent_filtering(self):
        result = self.read('2026-05-01,"A\nB",0.00000001\n2026-04-30,C,-1\n')
        self.assertEqual(result["coverage"]["observed"], {"start":"2026-04-30", "end":"2026-05-01"})
        self.assertEqual([t["row"] for t in result["transactions"]], [2, 3])
        self.assertEqual(result["transactions"][0]["account_delta"], "0.00000001")

    def test_external_context_is_required_and_private(self):
        data = template("zh") + b"2026-04-01,PRIVATE,20\n"
        for cur in (None, "usd", "USD ", "USD,CNY", "", 1, "US\u0414"):
            self.invalid(data, "currency", currency=cur)
        for kind in (None, "broker", "credit", "PRIVATE", []):
            self.invalid(data, "product", product=kind)
        with self.assertRaises(TypeError):
            parse(data, product="deposit")

    def test_only_two_exact_three_column_headers(self):
        for s in ("Amount,Description,Date", "日期,Description,金额", "日期,摘要,金额,币种",
                  "Date,Description,Description", "PRIVATE", "Date;Description;Amount"):
            self.invalid((s+"\n2026-04-01,Test,1").encode(), "header", 1)

    def test_never_accept_empty_rows_as_a_no_activity_declaration(self):
        prefix = template("en") + b'2026-04-01,"A\nB",1\n'
        for body, code in ((b"\n","column_count"), (b"2026-02-29,PRIVATE,2","date"),
                           (b"2026-03-01, ,2","description"), (b"2026-03-01,PRIVATE,2,EUR","column_count"),
                           (b'2026-03-01,"PRIVATE,2', "malformed_csv"), (b"2026-04-06,\xff,1","encoding"),
                           (b"2026-04-06,PRIVATE\x00,1","nul")):
            self.invalid(prefix + body, code, 3)

    def test_reject_zero_and_unrepresentable_amounts_without_rounding(self):
        for value in ("0", "-0.00", "7.000000001", "1000000000000000", "1e2", "NaN",
                      "1 EUR", '"1,000"', "１２", "2026-01-02", "", "=10*2"):
            self.invalid(template("en")+f"2026-04-05,PRIVATE,{value}".encode(), "amount", 2)

    def test_limits(self):
        self.invalid(b"X" * (4*1024*1024 + 1), "input_size")
        self.invalid(template("zh") + b"2026-01-01," + b"X"*4097 + b",1", "description", 2)
        self.invalid(template("en") + b"2026-01-01,x,1\n"*50001, "record_limit", 50002)


if __name__ == "__main__":
    unittest.main()
