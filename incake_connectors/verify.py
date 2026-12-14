"""Run with python3.12 -ISB verify.py. Uses synthetic examples only."""
from pathlib import Path
import csv
import io
import json
import runpy
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parent
reader = runpy.run_path(str(ROOT / "check.py"))
parse, Invalid = reader["parse"], reader["Invalid"]


def sample(name):
    folder = ROOT / "connectors" / name
    if folder.is_symlink() or (folder / "fixtures").is_symlink():
        raise Invalid("directory")
    return (reader["read"](folder / "mapping.json", 16384),
            reader["read"](folder / "fixtures/sample.csv", 4 * 1024 * 1024))


M, CSV = sample("north-demo")
ALT, SOUTH = sample("south-demo")


class Contract(unittest.TestCase):
    def test_all_directories(self):
        for folder in sorted((ROOT / "connectors").iterdir()):
            if not folder.is_dir():
                continue
            with self.subTest(name=folder.name):
                m, data = sample(folder.name)
                self.assertEqual(reader["mapping"](m)["id"], folder.name)
                expected = reader["read"](folder / "fixtures/expected.json", 16 * 1024 * 1024)
                target = json.loads(expected, object_pairs_hook=reader["unique"])
                self.assertEqual(reader["parse_fixture"](m, data, target), target)

    def test_cli_redaction(self):
        result = subprocess.run([sys.executable, "-ISB", "check.py", "preview", "connectors/north-demo",
                                 "--file", "connectors/north-demo/fixtures/sample.csv"],
                                cwd=ROOT, capture_output=True, check=True)
        self.assertEqual(set(json.loads(result.stdout)), {
            "format", "revision", "mapping_sha256", "records", "periods", "transactions"})
        self.assertEqual(result.stderr, b"")

    def test_gap_and_empty(self):
        facts = parse(ALT, SOUTH)
        self.assertEqual(len(facts["coverage"]["declared"]), 2)
        empty = b"\n".join([SOUTH.splitlines()[0], SOUTH.splitlines()[-1]])
        self.assertIsNone(parse(ALT, empty)["coverage"]["observed"])

    def test_unknown_identity(self):
        config = json.loads(M)
        del config["columns"]["identity"]
        data = CSV.replace(b"Account,", b"").replace(b"DEMO-N,", b"")
        self.assertIsNone(parse(json.dumps(config).encode(), data)["identity_evidence"])

    def test_same_id_and_same_amount(self):
        data = CSV.replace(b"N2,", b"N1,")
        self.assertEqual(len(parse(M, data)["transactions"]), 3)

    def test_no_implicit_account_or_business_state(self):
        for key in ["account_id", "counter", "category", "posting", "script", "expression", "url"]:
            with self.subTest(key=key), self.assertRaisesRegex(Invalid, "mapping_keys"):
                parse(json.dumps({**json.loads(M), key:"ignored"}).encode(), CSV)

    def test_input_rejections(self):
        for bad, code in [
            (CSV.replace(b"DEMO-N", b"DEMO-B", 1), "mixed_scope"),
            (CSV.replace(b"USD", b"EUR", 1), "mixed_scope"),
            (CSV.replace(b"2026-01-03", b"2026-02-30"), "date"),
            (CSV.replace(b"N1", b"N1,extra"), "column_count"),
            (CSV.replace(b"Reference", b"Date"), "header"),
            (CSV.replace(b"12.50", b"1e10"), "amount"),
            (CSV.replace(b"12.50", b"NaN"), "amount"),
            (CSV.replace(b"3.25", b""), "amount"),
            (CSV.splitlines()[0], "empty_or_unaccounted"),
            (CSV + b"\n", "column_count"),
            (CSV + b'not,"closed', "malformed_csv"),
            (CSV + b"\xff", "encoding"),
            (CSV + b"\x00", "nul"),
            (b"x" * (4 * 1024 * 1024 + 1), "input_size")
        ]:
            with self.subTest(code=code), self.assertRaisesRegex(Invalid, "^"+code):
                parse(M, bad)

    def test_period_rejections(self):
        for old, new, code in [
            (b"94,60", b"94,61", "balance"),
            (b"20/01", b"11/01", "balance_chain"),
            (b"20/01", b"10/01", "period_overlap"),
            (b"10/01/2026", b"31/12/2025", "period_order"),
            (b"02/01", b"12/01", "outside_period"),
            (b"5,40;;", b"5,40;1,00;", "direction"),
            (b"5,40;;", b"-5,40;;", "direction"),
            (b"5,40;;", b"5,40;;1", "misplaced_balance"),
            (b"10/01/2026;;;;", b"10/01/2026;;unexpected;;", "mixed_row")
        ]:
            with self.subTest(code=code), self.assertRaisesRegex(Invalid, "^"+code):
                parse(ALT, SOUTH.replace(old, new, 1))

    def test_precision_and_credit(self):
        huge = b"999999999999999999999999,999999999999"
        data = SOUTH.replace(b"100,00", huge).replace(b"5,40", b"0,000000000001")
        data = data.replace(b"94,60", huge[:-1]+b"8")
        self.assertEqual(parse(ALT, data)["transactions"][0]["account_delta"], "-0.000000000001")
        data = SOUTH.replace(b"5,40;;", b";5,40;").replace(b"94,60", b"105,40")
        self.assertEqual(parse(ALT, data)["transactions"][0]["account_delta"], "5.40")

    def test_multiline_record_and_column_order(self):
        rows = list(csv.reader(io.StringIO(CSV.decode())))
        rows[1][4] = "line one\nline two"
        out = io.StringIO()
        csv.writer(out).writerows([row[::-1] for row in rows])
        facts = parse(M, out.getvalue().encode())
        self.assertEqual(facts["transactions"][0]["description"], rows[1][4])
        self.assertEqual([t["row"] for t in facts["transactions"]], [2,3,4])

    def test_repeated_key_rejected(self):
        with self.assertRaisesRegex(Invalid, "invalid_mapping_json"):
            parse(M.replace(b"{", b'{"id":"other",', 1), CSV)

    def test_no_private_error_text(self):
        with self.assertRaisesRegex(Invalid, r"^amount \(row 2\)$"):
            parse(M, CSV.replace(b"12.50", b"private text"))


if __name__ == "__main__":
    unittest.main()
