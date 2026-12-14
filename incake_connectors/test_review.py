"""Isolated regression checks. All files created here are synthetic."""
from pathlib import Path
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
review = runpy.run_path(str(ROOT / "review.py"))


class Review(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        shutil.copytree(ROOT / "connectors", self.root / "connectors")
        self.first = self.root / "connectors/north-demo"
        self.sample = self.first / "fixtures/sample.csv"

    def proposal(self):
        return review["data_review"](self.root, proposal=True)

    def test_never_executes_proposal_tools(self):
        for name in ("review.py", "build_catalog.py", "check.py", "sitecustomize.py"):
            (self.root / name).write_text('raise SystemExit(19)\n', encoding="utf-8")
        subprocess.run([sys.executable, "-ISB", str(ROOT / "review.py"), "proposal", "."],
                       cwd=self.root, check=True, capture_output=True)

    def test_unapproved_file_rejected(self):
        (self.first / "notes.log").write_text("synthetic")
        with self.assertRaises(ValueError):
            self.proposal()

    def test_no_sensitive_error_output(self):
        self.sample.write_bytes(b"fabricated-marker\n")
        reply = subprocess.run([sys.executable, "-ISB", str(ROOT / "review.py"), "proposal", "."],
                               cwd=self.root, capture_output=True)
        self.assertNotEqual(reply.returncode, 0)
        self.assertNotIn(b"fabricated-marker", reply.stdout + reply.stderr)
        self.assertNotIn(b"Traceback", reply.stderr)

    def test_consistent_but_unmarked_sample_rejected(self):
        for p in [self.sample, self.first / "fixtures/expected.json"]:
            p.write_bytes(p.read_bytes().replace(b"DEMO-N", b"INVENTED"))
        with self.assertRaises(ValueError):
            self.proposal()

    def harbor(self, suffix):
        folder = self.root / "connectors" / ("harbor-" + suffix)
        mapping = (folder / "mapping.json").read_bytes()
        sample = (folder / "fixtures/sample.csv").read_bytes()
        expected = json.loads((folder / "fixtures/expected.json").read_bytes())
        return mapping, sample, expected

    def test_same_headings_do_not_determine_the_product(self):
        deposit, bank_rows, _ = self.harbor("deposit")
        card, card_rows, expected = self.harbor("card")
        self.assertEqual(bank_rows.splitlines()[0], card_rows.splitlines()[0])
        self.assertEqual(json.loads(deposit)["product"], "deposit")
        self.assertEqual(json.loads(card)["product"], "credit_card")
        facts = review["TOOLS"]["parse_fixture"](card, card_rows, expected)
        self.assertEqual([r["account_delta"] for r in facts["transactions"]],
                         ["-100.00", "20.00", "80.00"])
        self.assertIsNone(facts["identity_evidence"])
        self.assertEqual(facts["coverage"]["declared"], [])

    def test_fixture_context_cannot_supply_a_live_default(self):
        parse = review["TOOLS"]["reader"]["parse"]
        for suffix in ("deposit", "card", "identified"):
            with self.subTest(suffix=suffix):
                raw, rows, expected = self.harbor(suffix)
                self.assertEqual(review["TOOLS"]["parse_fixture"](raw, rows, expected), expected)
                with self.assertRaisesRegex(ValueError, "currency_required"):
                    parse(raw, rows)
                self.assertEqual(parse(raw, rows, currency_hint="CAD")["currency"], "CAD")

    def test_currency_column_is_authoritative(self):
        raw, rows, expected = self.harbor("currency")
        parse = review["TOOLS"]["reader"]["parse"]
        self.assertEqual(parse(raw, rows), expected)
        with self.assertRaises(ValueError):
            parse(raw, rows, currency_hint="EUR")

    def test_legacy_mapping_without_identity_remains_readable_but_cannot_be_listed(self):
        raw, rows, expected = self.harbor("currency")
        definition = json.loads(raw)
        del definition["product"]
        definition["revision"] += 1
        legacy = json.dumps(definition).encode()
        self.assertEqual(review["TOOLS"]["reader"]["parse"](legacy, rows), expected)
        (self.root / "connectors/harbor-currency/mapping.json").write_bytes(legacy)
        with self.assertRaisesRegex(ValueError, "invalid connector manifest"):
            self.proposal()

    def test_no_account_column_requires_explicit_null_in_expected(self):
        path = self.root / "connectors/harbor-deposit/fixtures/expected.json"
        wanted = json.loads(path.read_bytes())
        for fixture in (dict(wanted, identity_evidence="DEMO-WRONG"),
                        {k: v for k, v in wanted.items() if k != "identity_evidence"}):
            path.write_text(json.dumps(fixture), encoding="utf-8")
            with self.assertRaises(ValueError):
                self.proposal()

    def test_identity_column_cannot_be_omitted_or_unmarked_in_expected(self):
        folder = self.root / "connectors/harbor-identified/fixtures"
        path = folder / "expected.json"
        wanted = json.loads(path.read_bytes())
        for identity in (None, "", "INVENTED", 12):
            path.write_text(json.dumps(dict(wanted, identity_evidence=identity)), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "invalid synthetic identifier"):
                self.proposal()

    def test_secondary_account_column_is_also_synthetic(self):
        raw, sample, _ = self.harbor("identified")
        definition = json.loads(raw)
        definition["revision"] += 1
        definition["layout"] = dict(header=["Account", "Check", "Date", "Description", "Amount"],
                                    width=5, skip=0, footer=0, reverse=False)
        definition["columns"] = dict(identity=0, identity_check=1, booking_date=2,
                                     description=3, delta=4)
        folder = self.root / "connectors/harbor-identified"
        (folder / "mapping.json").write_text(json.dumps(definition), encoding="utf-8")
        file = folder / "fixtures/sample.csv"
        raw = sample.replace(b"Account,", b"Account,Check,").replace(b"DEMO-H,", b"DEMO-H,DEMO-S,")
        file.write_bytes(raw)
        self.proposal()
        file.write_bytes(raw.replace(b"DEMO-S", b"UNMARKED"))
        with self.assertRaisesRegex(ValueError, "invalid synthetic identifier"):
            self.proposal()

    def test_fixture_context_does_not_enter_the_catalog(self):
        catalog = self.proposal()
        for item in catalog["formats"]:
            self.assertEqual(set(item), {"id", "revision", "name", "name_en", "mapping_sha256"})
        self.assertEqual(catalog["version"], 1)
        self.assertNotIn("DEMO-H", json.dumps(catalog))

    def test_revision_required_for_changed_bytes(self):
        mapping = self.first / "mapping.json"
        mapping.write_bytes(mapping.read_bytes() + b"\n")
        with self.assertRaises(ValueError):
            self.proposal()

    def test_aliases_rejected(self):
        target = self.root / "alternate.csv"
        self.sample.rename(target)
        os.link(target, self.sample)
        with self.assertRaises(ValueError):
            self.proposal()
        if os.name == "posix":
            self.sample.unlink()
            self.sample.symlink_to(target)
            with self.assertRaises(ValueError):
                self.proposal()

    def test_catalog_and_examples_cannot_disappear(self):
        shutil.rmtree(self.first)
        with self.assertRaises(ValueError):
            self.proposal()

    def test_payload_has_no_unlisted_paths(self):
        (self.root / "notes.log").write_text("synthetic")
        with self.assertRaises(ValueError):
            review["inventory"](self.root, {"notes.log"})


if __name__ == "__main__":
    unittest.main()
