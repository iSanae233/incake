"""Isolated conversion tests. Every bank, section and row is fictional."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent
convert = runpy.run_path(str(ROOT / "convert.py"))["convert"]
parse = runpy.run_path(str(ROOT / "check.py"))["parse"]
MARKER = "SYNTHETIC-PRIVATE-VALUE"
BASIC = ["date_transaction", "description", "amount"]
INI = """[DEFAULT]
Source CSV Delimiter = ;
Source Filename Extension = .csv
Header Rows = 2
Footer Rows = 1
Source Path = SYNTHETIC-PRIVATE-VALUE
Delete Source File = True
[Example]
Input Columns = memo, date, outflow, skip
Date Format = %d.%m.%Y
[Other]
Plugin = SYNTHETIC-PRIVATE-VALUE
Date Format = %Y%m%d
Input Columns = date, payee, inflow
"""


def firefly(roles=BASIC, **fields):
    return json.dumps({"version": 3, "date": "Y-m-d", "delimiter": "comma",
                       "headers": False, "roles": roles, **fields}).encode()


def facts(mapping, rows, currency=None):
    return parse(json.dumps(mapping).encode(), rows.encode(), currency_hint=currency)


def fire(raw, **options):
    return convert(raw, source="firefly", format_id="example-bank", **options)


def bank(raw, **options):
    return convert(raw.encode(), source="bank2ynab", format_id="example-card", section="Example", **options)


class Conversion(unittest.TestCase):
    def test_booking_date_wins_without_row_fallback(self):
        raw = firefly(["date_transaction", "account-iban", "opposing-iban", "description",
                       "amount", "date_book", "currency-code", "external-id"], headers=True,
                      mapping={"0": MARKER}, default_account=MARKER, rules=True,
                      access_token=MARKER, connection=MARKER)
        names = ["Bought", "Own", "Other", "Details", "Change", "Posted", "Unit", "Reference"]
        draft = fire(raw, header=names)
        self.assertNotIn(MARKER, json.dumps(draft))
        self.assertEqual(draft["columns"], dict(booking_date=5, identity=1, description=3, delta=4,
                                                currency=6, native_id=7))
        text = ",".join(names) + "\n2026-01-31,X,Y,Paper,-8.50,2026-02-01,USD,SAME\n"
        result = facts(draft, text)
        self.assertEqual(result["identity_evidence"], "X")
        self.assertEqual(result["transactions"], [
            dict(booking_date="2026-02-01", description="Paper", account_delta="-8.50",
                 native_id="SAME", row=2)])
        for changed in (text.replace("2026-02-01", ""), text.replace("Own,Other", "Other,Own"),
                        text.replace("USD", ""), text.replace(",X,", ",,")):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                facts(draft, changed, "USD")

    def test_metadata_never_supplies_currency_or_ownership(self):
        draft = fire(firefly(BASIC + ["opposing-number", "account-name"], default_account=MARKER,
                             currency="USD", note=MARKER))
        self.assertEqual(draft["columns"], dict(booking_date=0, description=1, delta=2))
        rows = "2026-01-03,Tea,-3,BANK-77,Display\n"
        with self.assertRaisesRegex(ValueError, "currency_required"):
            facts(draft, rows)
        self.assertIsNone(facts(draft, rows, "EUR")["identity_evidence"])

    def test_two_id_fields_preserve_secondary_evidence(self):
        for secondary in ("account-iban", "account-number"):
            raw = firefly(BASIC + ["account-number", "opposing-iban", secondary])
            for index in (None, True, 4, 6):
                with self.subTest(index=index), self.assertRaises(ValueError):
                    fire(raw, identity_index=index)
            draft = fire(raw, identity_index=5)
            self.assertEqual(draft["columns"]["identity_check"], 3)
            rows = "2026-01-02,Food,-1,LOCAL-X,Other1,IB-X\n2026-01-03,Paper,-3,LOCAL-X,Other2,IB-X\n"
            self.assertEqual(facts(draft, rows, "USD")["identity_evidence"], "IB-X")
            for value in ("", "LOCAL-Y"):
                with self.assertRaises(ValueError):
                    facts(draft, rows.replace("LOCAL-X", value, 1), "USD")

    def test_currency_name_is_never_silently_dropped(self):
        raw = firefly(BASIC + ["currency-name"])
        with self.assertRaisesRegex(ValueError, "confirm_currency_name_is_code"):
            fire(raw)
        draft = fire(raw, currency_name_is_code=True)
        self.assertEqual(facts(draft, "2026-04-02,Book,-5,EUR")["currency"], "EUR")
        for value in ("", "Euro", "USD"):
            with self.assertRaises(ValueError):
                facts(draft, "2026-04-02,Book,-5," + value, "EUR")
        with self.assertRaises(ValueError):
            fire(firefly(BASIC + ["currency-name", "currency-code"]), currency_name_is_code=True)

    def test_signed_and_split_amounts_with_no_double_negation(self):
        draft = fire(firefly(["date_book", "amount_credit", "description", "amount_debit"],
                             delimiter="tab"), product="credit_card")
        self.assertFalse(draft["layout"]["reverse"])
        result = facts(draft, "2026-02-01\t\tOrder\t100\n2026-02-02\t20\tRefund\t\n"
                             "2026-02-03\t80\tPayment\t\n", "GBP")
        self.assertEqual([x["account_delta"] for x in result["transactions"]], ["-100", "20", "80"])
        with self.assertRaises(ValueError):
            facts(draft, "2026-02-01\t20\tConflicting\t100\n", "GBP")

    def test_bank2ynab_layout_and_outflow(self):
        header = ["Text", "Day", "Change", "Other"]
        draft = bank(INI, header=header, decimal=",", product="credit_card")
        self.assertEqual(draft["layout"], dict(width=4, skip=1, header=header, footer=1, reverse=True))
        self.assertNotIn(MARKER, json.dumps(draft))
        text = "Example only\nText;Day;Change;Other\nPaper;17.02.2026;7,00;x\nReturn;18.02.2026;-3,25;y\nEnd\n"
        data = facts(draft, text, "EUR")
        self.assertEqual([(t["row"], t["account_delta"]) for t in data["transactions"]],
                         [(3, "-7.00"), (4, "3.25")])
        with self.assertRaises(ValueError):
            facts(draft, text.replace("End", "Food;19.02.2026;5,25;z"), "EUR")

    def test_explicit_date_formats(self):
        dates = [
            ("Y-m-d", "%Y-%m-%d", "2026-03-04"), ("d/m/Y", "%d/%m/%Y", "04/03/2026"),
            ("d.m.Y", "%d.%m.%Y", "04.03.2026"), ("d-m-Y", "%d-%m-%Y", "04-03-2026"),
            ("Ymd", "%Y%m%d", "20260304"), ("m/d/Y", "%m/%d/%Y", "03/04/2026"),
            ("Y/m/d", "%Y/%m/%d", "2026/03/04"),
        ]
        for php, strftime, value in dates:
            raw = f"[Example]\nHeader Rows=0\nDate Format={strftime}\nInput Columns=Date,Payee,Inflow\n"
            for draft in (fire(firefly(date=php)), bank(raw)):
                with self.subTest(date=value, source=draft['id']):
                    result = facts(draft, value + ",Tea,-1.20\n", "CAD")
                    self.assertEqual(result["transactions"][0]["booking_date"], "2026-03-04")
                    self.assertEqual(result["transactions"][0]["account_delta"], "-1.20")

    def test_date_extensions_read_the_printed_calendar_day(self):
        examples = [
            ("fr:d/m/Y", None, "04/03/2026"), ("d/n/Y", None, "04/3/2026"),
            ("j/m/Y", None, "4/03/2026"), ("n/j/Y", None, "3/4/2026"),
            ("m#d#Y", None, "03-04-2026"), ("d/m/y", "%d/%m/%y", "04/03/26"),
            ("d.m.y", "%d.%m.%y", "04.03.26"), ("d M y", "%d %b %y", "04 MAR 26"),
            ("d M Y", "%d %b %Y", "04 Mar 2026"), (None, "%d-%b-%Y", "04-mar-2026"),
            ("d M, Y", None, "04 Mar, 2026"), ("M d, Y", None, "Mar 04, 2026"),
            (None, "%Y.%m.%d", "2026.03.04"), (None, "%Y.%m.%d.", "2026.03.04."),
            ("Y-m-d H:i:s", "%Y-%m-%d %H:%M:%S", "2026-03-04 23:59:59"),
            ("Y-m-d H:i:s.v", None, "2026-03-04 00:00:00.001"),
            (None, "%Y-%m-%d %H:%M:%S +0000", "2026-03-04 23:59:59 +0000"),
            ("H:i, d/m/Y", None, "00:01, 04/03/2026"), ("d/m/Y H:i", None, "04/03/2026 23:59"),
            (None, "%d-%m-%Y / %H:%M", "04-03-2026 / 01:12"),
            ("m/d/Y g:i:s a", None, "03/04/2026 9:02:04 pm"),
        ]
        for php, fmt, value in examples:
            with self.subTest(php=php, fmt=fmt):
                drafts = []
                if php:
                    drafts.append(fire(firefly(date=php)))
                if fmt:
                    drafts.append(bank(f"[Example]\nHeader Rows=0\nDate Format={fmt}\nInput Columns=Date,Payee,Inflow\n"))
                for draft in drafts:
                    result = facts(draft, f'"{value}",Tea,-1.20\n', "CAD")
                    self.assertEqual(result["transactions"][0]["booking_date"], "2026-03-04")

    def test_fixed_two_digit_year_windows(self):
        php = fire(firefly(date="d/m/y"))
        ini = bank("[Example]\nHeader Rows=0\nDate Format=%d/%m/%y\nInput Columns=Date,Payee,Inflow\n")
        for draft, boundary in ((php, 2069), (ini, 1969)):
            for yy, year in (("00", 2000), ("68", 2068), ("69", boundary), ("70", 1970), ("99", 1999)):
                result = facts(draft, f"31/12/{yy},Tea,-2\n", "CAD")
                self.assertEqual(result["transactions"][0]["booking_date"], f"{year}-12-31")

    def test_only_unset_bank_dates_can_be_supplied(self):
        raw = "[Example]\nHeader Rows=0\nInput Columns=Date,Payee,Inflow\n"
        for missing in (raw, raw + "Date Format=\n"):
            with self.assertRaisesRegex(ValueError, "date_format"):
                bank(missing)
            draft = bank(missing, missing_date_format="%d/%m/%Y")
            self.assertEqual(draft["date"], "DMY")
        for fmt in ("%d.%m", "%Y-%m-%d", "unknown"):
            with self.assertRaisesRegex(ValueError, "unexpected_date_format"):
                bank(raw + f"Date Format={fmt}\n", missing_date_format="%Y%m%d")
        with self.assertRaisesRegex(ValueError, "date_format"):
            bank(raw + "Date Format=%d.%m\n")
        with self.assertRaisesRegex(ValueError, "date_format"):
            bank(raw, missing_date_format=".*")

    def test_format_rejections(self):
        for raw in (firefly(headers=1), firefly(version=2), firefly(version=3.0), firefly(flow="api"),
                    firefly(content_type="xml"), firefly(delimiter="pipe"), firefly(date="d/m"),
                    firefly(BASIC + ["account-number"] * 3), firefly(BASIC + ["date_transaction"]),
                    firefly(BASIC + ["amount_debit"]), firefly(BASIC + ["foreign-currency-code"]),
                    firefly(BASIC + ["description"]), firefly({"0": "date_transaction"}),
                    firefly(BASIC + ["external-id"] * 2), firefly(BASIC + ["_ignore"] * 254),
                    b"\xff", b"[]", b'{"roles":0,"roles":1}', b'{"unsafe":NaN}', b"X" * 262145):
            with self.subTest(length=len(raw)), self.assertRaises(ValueError):
                fire(raw)

    def test_reject_unusable_headers(self):
        for header in (None, [], ["a", "b"], ["a", "a", "b"], ["a", 1, "c"], ["a", "", "c"]):
            with self.subTest(header=header), self.assertRaises(ValueError):
                fire(firefly(headers=True), header=header)
        with self.assertRaises(ValueError):
            fire(firefly(), header=["A", "B", "C"])

    def test_unsupported_or_ambiguous_sections_do_not_fall_back(self):
        valid = "[Example]\nInput Columns=date,payee,credit\nDate Format=%Y%m%d\nHeader Rows=0\n"
        with self.assertRaises(ValueError):
            bank(valid)
        valid = valid.replace("credit", "inflow")
        for extra in ("Plugin=run", "Plugin Arguments=command", "Currency Conversion Factor=2",
                      "Inflow or Outflow Indicator=3,D,C", "Source Filename Extension=.xls",
                      "Source CSV Delimiter=|", "Footer Rows=65", "Date Format=%Y%m%d",
                      "[Example]\nPath=sample", "Input Columns=Date,Date,Memo,Inflow"):
            with self.subTest(option=extra), self.assertRaises(ValueError):
                bank(valid + extra + "\n")
        with self.assertRaises(ValueError):
            bank(valid.replace("[Example]", "[Other]"))
        with self.assertRaises(ValueError):
            bank(valid.replace("[Example]", "[DEFAULT]") + "[Example]\n")

    def test_cli_reads_only_selected_config_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            conf, out = root / "data.conf", root / "result.json"
            conf.write_text(INI)
            (root / "check.py").write_text(f'raise RuntimeError("{MARKER}")')
            args = [sys.executable, "-ISB", str(ROOT / "convert.py"), "--source", "bank2ynab",
                    "--config", str(conf), "--section", "Example", "--format-id", "demo",
                    "--product", "credit_card", "--header-json", '["A","B","C","D"]']
            run = lambda *a: subprocess.run([*args, *a], cwd=root, capture_output=True, text=True)
            self.assertFalse(json.loads(run().stdout)["written"])
            first = run("--output", str(out))
            data = out.read_bytes()
            self.assertEqual(json.loads(first.stdout)["mapping_sha256"], sha256(data).hexdigest())
            self.assertNotIn(MARKER, data.decode())
            for extra in (("--output", str(out)), ("--section", MARKER), ("--revision", MARKER),
                          ("--output", str(root / MARKER / "not-found"))):
                reply = run(*extra)
                self.assertNotEqual(reply.returncode, 0)
                self.assertNotIn(MARKER, reply.stdout + reply.stderr)
                self.assertNotIn("Traceback", reply.stderr)
            self.assertEqual(data, out.read_bytes())
            self.assertEqual(conf.read_text(), INI)


if __name__ == "__main__":
    unittest.main()
