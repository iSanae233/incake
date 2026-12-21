import unittest

from tools.ci_checks import backend_shard, select


class SuiteSelection(unittest.TestCase):
    def test_affected_suites(self):
        manifest = "packaging/mac-source-sha256.json"
        full = "backend docs frontend native"
        cases = [
            ([], full),
            (["README.md"], "docs"),
            (["docs/build.md"], "docs"),
            (["docs/screenshots/import-en.png"], "docs"),
            (["README.md", "docs/screenshots/overview-zh.png"], "docs"),
            (["docs/screenshots/import-en.png", "web/src/App.tsx"], "docs frontend"),
            (["docs/screenshots/update.py"], full),
            (["web/src/App.tsx"], "frontend"),
            (["tests/frontend_alipayhk_runner.mjs"], "frontend"),
            (["tests/frontend_first_statement.test.mjs", "SECURITY.md"], "docs frontend"),
            (["tests/test_enrich.py"], "backend"),
            (["tests/integration/test_import.py"], "backend"),
            (["tests/accounts_test.py"], "backend"),
            (["core/adapters/csv_trials.json"], "backend frontend native"),
            (["core/engines/fx_reval.py"], "backend"),
            (["tests/fixtures/build_pdfs.py"], "backend"),
            (["core/dividend_tax.py"], "backend native"),
            (["packaging/csv_xpc.m"], "backend native"),
            (["tools/prepare_csv_xpc.py"], "backend native"),
            (["tests/test_account_reconciliation.py"], "backend native"),
            (["tests/test_community_pipeline.py"], "backend native"),
            (["tests/test_scoped_extraction.py"], "backend native"),
            (["tests/test_mcp_install_binding.py"], "backend native"),
            (["scripts/ledger_mcp.py"], "backend native"),
            (["docs/interfaces/local-mcp.md"], "backend docs native"),
            (["scripts/statement_format_routes.py"], "backend frontend native"),
            (["web/old.ts", "core/new.py"], "backend frontend native"),
            ([".github/workflows/ci.yml"], full),
            (["README.md", "new/unknown"], full),
        ]
        for paths, expected in cases:
            with self.subTest(paths=paths):
                self.assertEqual(select([*paths, manifest], manifest), set(expected.split()))

    def test_shards_cover_both_pytest_patterns_once(self):
        files = ["tests/test_a.py", "tests/unit/b_test.py", "tests/unit/test_c.py",
                 "tests/d_test.py", "tests/test_both_test.py"]
        paths = files + ["tests/conftest.py", "tests/unit/helper.py", "tools/test_other.py"]
        first = backend_shard(paths, 1, 2)
        second = backend_shard(reversed(paths), 2, 2)
        self.assertCountEqual(first + second, files)
        self.assertEqual((len(first), len(second)), (3, 2))

    def test_invalid_or_empty_shard_fails(self):
        for shard, total in [(0, 2), (3, 2), (2, 2), (1, 0)]:
            with self.subTest(shard=shard, total=total), self.assertRaises(ValueError):
                backend_shard(["tests/test_one.py"], shard, total)
