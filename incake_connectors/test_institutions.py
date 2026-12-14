"""Synthetic directory lifecycles. No user selections, credentials or network."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
api = runpy.run_path(str(ROOT / "institutions.py"))
Unavailable = api["Unavailable"]


class Directory(unittest.TestCase):
    def setUp(self):
        location = tempfile.TemporaryDirectory()
        self.addCleanup(location.cleanup)
        self.root = Path(location.name).resolve()
        self.catalog = {"version": 1, "formats": []}
        self.directory = {"version": 1, "formats": []}
        self.buffers = {}
        for product, slug in (("deposit", "checking"), ("credit_card", "card")):
            definition = dict(id=slug, revision=1, product=product, encoding="utf-8",
                              delimiter=",", decimal=".", date="YMD",
                              columns=dict(booking_date="When", description="What", delta="Change"))
            raw = json.dumps(definition).encode()
            self.buffers[slug] = raw
            path = self.mapping_file(slug)
            path.parent.mkdir(parents=True)
            path.write_bytes(raw)
            common = dict(revision=1, mapping_sha256=sha256(raw).hexdigest())
            self.catalog["formats"].append(dict(id=slug, name=slug, name_en=slug, **common))
            self.directory["formats"].append(dict(
                institution_id="test-lake", region="GB", name="湖畔", name_en="Lake",
                aliases=["Lake Export"], product=product, format_id=slug,
                export_name="信用卡" if slug == "card" else "存款",
                export_name_en=slug, status="active", holder_verified=True,
                posting_verified=True, distribution_reviewed=True, **common))
        self.write()

    def mapping_file(self, slug):
        return self.root / "connectors" / slug / "mapping.json"

    def write(self):
        for name, data in (("catalog", self.catalog), ("institutions", self.directory)):
            (self.root / (name + ".json")).write_text(json.dumps(data), encoding="utf-8")

    def offered(self, **filters):
        return api["available"](root=self.root, **filters)

    def fetch(self, slug="checking", **changes):
        proof = dict(revision=1, mapping_sha256=sha256(self.buffers[slug]).hexdigest())
        return api["lookup"](slug, root=self.root, **{**proof, **changes})

    def test_no_examples_in_live_results(self):
        self.assertEqual(api["available"](), [])
        self.assertEqual(len(api["examples"]()), 6)
        example = api["examples"]()[0]
        with self.assertRaisesRegex(Unavailable, "example"):
            api["lookup"](example["format_id"], revision=example["revision"],
                          mapping_sha256=example["mapping_sha256"])

    def test_filters_and_capabilities_are_per_export(self):
        self.assertEqual(len(self.offered()), 2)
        self.assertEqual(self.offered(region="US"), [])
        self.assertEqual(self.offered(product="broker"), [])
        card, = self.offered(region="GB", product="credit_card")
        self.assertEqual(card["format_id"], "card")
        self.assertTrue(card["currency_required"])
        self.assertFalse(card["identity_required"])
        self.assertFalse(card["capabilities"]["period"])
        self.assertEqual(self.fetch("card"), self.buffers["card"])
        card["aliases"].clear()
        self.assertEqual(self.offered(product="credit_card")[0]["aliases"], ["Lake Export"])

    def test_partial_review_and_wrong_product_fail_closed(self):
        first = self.directory["formats"][0]
        for key, value in (("holder_verified", False), ("posting_verified", 1),
                           ("distribution_reviewed", False), ("product", "credit_card"),
                           ("status", "withdrawn"), ("region", "ZZ")):
            before = first[key]
            first[key] = value
            self.write()
            self.assertEqual([x["format_id"] for x in self.offered()], ["card"])
            with self.assertRaises(Unavailable):
                self.fetch()
            first[key] = before

    def test_mapping_recovery_uses_actual_bytes_on_every_read(self):
        path = self.mapping_file("checking")
        initial = self.fetch()
        for bad in (b"", b"broken", initial + b"\n"):
            path.write_bytes(bad)
            with self.assertRaises(Unavailable):
                self.fetch()
            self.assertEqual([x["format_id"] for x in self.offered()], ["card"])
        path.unlink()
        self.assertEqual(len(self.offered()), 1)
        path.write_bytes(initial)
        self.assertEqual(self.fetch(), initial)
        self.assertEqual(len(self.offered()), 2)

    def test_retired_version_replays_only_with_exact_pin(self):
        raw = self.fetch()
        pin = dict(format_id="checking", revision=1, mapping_sha256=sha256(raw).hexdigest(), product="deposit")
        new = json.dumps({**json.loads(raw), "revision":2}).encode()
        for doc in (self.directory, self.catalog):
            doc["formats"][0].update(revision=2, mapping_sha256=sha256(new).hexdigest())
        self.mapping_file("checking").write_bytes(new)
        self.write()
        with self.assertRaisesRegex(Unavailable, "revision"):
            self.fetch()
        self.assertEqual(self.fetch(revision=2, mapping_sha256=sha256(new).hexdigest()), new)
        self.directory["formats"][0]["status"] = "withdrawn"
        self.write()
        self.assertEqual(len(self.offered()), 1)
        with self.assertRaisesRegex(Unavailable, "withdrawn"):
            self.fetch(revision=2, mapping_sha256=sha256(new).hexdigest())
        self.assertEqual(api["read_pinned"](raw, **pin), raw)
        for override in (dict(product="credit_card"), dict(revision=True), dict(format_id="card"),
                         dict(mapping_sha256="0"*64)):
            with self.assertRaises(Unavailable):
                api["read_pinned"](raw, **{**pin, **override})

    def test_one_bad_or_duplicate_item_does_not_hide_neighbors(self):
        for doc in (self.directory, self.catalog):
            before = doc["formats"][0]
            doc["formats"][0] = None
            self.write()
            self.assertEqual([r["format_id"] for r in self.offered()], ["card"])
            doc["formats"][0] = before
            doc["formats"].append(before)
            self.write()
            self.assertEqual([r["format_id"] for r in self.offered()], ["card"])
            doc["formats"].pop()

    def test_proof_mismatch_blocks_only_that_export(self):
        self.directory["formats"][0]["mapping_sha256"] = "a"*64
        self.write()
        self.assertEqual([r["format_id"] for r in self.offered()], ["card"])
        with self.assertRaisesRegex(Unavailable, "digest"):
            self.fetch()

    def test_empty_or_broken_index_and_private_error_handling(self):
        for name in ("catalog.json", "institutions.json"):
            self.write()
            (self.root / name).write_bytes(b'{"PRIVATE":')
            self.assertEqual(self.offered(), [])
            with self.assertRaises(Unavailable) as err:
                self.fetch()
            self.assertNotIn("PRIVATE", str(err.exception))
            self.assertNotIn(str(self.root), str(err.exception))
        with self.assertRaises(Unavailable):
            api["lookup"]("../PRIVATE", root=self.root, revision=1, mapping_sha256="0"*64)

    def test_synthetic_formats_cannot_be_promoted_by_metadata(self):
        row = self.directory["formats"][0]
        current = self.catalog["formats"][0]
        slug = "harbor-deposit"
        row["format_id"] = current["id"] = slug
        buf = json.dumps({**json.loads(self.buffers["checking"]), "id": slug}).encode()
        path = self.mapping_file(slug)
        path.parent.mkdir()
        path.write_bytes(buf)
        row["mapping_sha256"] = current["mapping_sha256"] = sha256(buf).hexdigest()
        self.write()
        with self.assertRaisesRegex(Unavailable, "example"):
            api["lookup"](slug, root=self.root, revision=1, mapping_sha256=row["mapping_sha256"])
        self.assertEqual(len(self.offered()), 1)
        with self.assertRaises(Unavailable):
            api["validate_directory"](root=self.root)

    def test_damaged_catalog_blocks_new_use_but_not_prior_receipt(self):
        raw = self.fetch()
        pin = dict(format_id="checking", revision=1, mapping_sha256=sha256(raw).hexdigest(), product="deposit")
        (self.root / "catalog.json").write_bytes(b"{")
        self.assertEqual(self.offered(), [])
        with self.assertRaisesRegex(Unavailable, "invalid_directory"):
            self.fetch()
        self.assertEqual(api["read_pinned"](raw, **pin), raw)
        self.write()
        self.assertEqual(self.fetch(), raw)

    def test_bad_descriptor_or_forged_mapping_is_never_executable(self):
        malformed = json.dumps({**json.loads(self.buffers["checking"]), "script": "PRIVATE"}).encode()
        self.mapping_file("checking").write_bytes(malformed)
        for doc in (self.directory, self.catalog):
            doc["formats"][0]["mapping_sha256"] = sha256(malformed).hexdigest()
        self.write()
        with self.assertRaisesRegex(Unavailable, "invalid_mapping"):
            self.fetch(mapping_sha256=sha256(malformed).hexdigest())
        self.assertEqual([r["format_id"] for r in self.offered()], ["card"])

    def test_release_rejects_unlisted_or_duplicate_exports(self):
        api["validate_directory"](root=self.root)
        row = self.catalog["formats"].pop()
        self.write()
        with self.assertRaisesRegex(Unavailable, "catalog_mismatch"):
            api["validate_directory"](root=self.root)
        self.catalog["formats"].extend([row, row])
        self.write()
        with self.assertRaisesRegex(Unavailable, "duplicate_format"):
            api["validate_directory"](root=self.root)

    def test_mapping_link_is_not_a_recovery(self):
        path = self.mapping_file("checking")
        target = self.root / "target.json"
        path.rename(target)
        try:
            path.symlink_to(target)
        except OSError:
            self.skipTest("Symlinks unavailable")
        self.assertEqual([r["format_id"] for r in self.offered()], ["card"])
        with self.assertRaises(Unavailable):
            self.fetch()


if __name__ == "__main__":
    unittest.main()
