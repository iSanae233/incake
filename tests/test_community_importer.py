"""Synthetic public facts exercise both ingestion paths and per-book policies."""
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

import pytest

from click.testing import CliRunner

from core.contracts import importer_versions, queue_identity
from core.contracts.statement_csv import StatementError
from core.journal.core import data
from core.journal.parser import parser
from importers import assembly, community_csv, demo_csv, diagnose, ingestion, native_events, scoped
from importers.month_window import MonthWindow
from community_fixtures import synthetic_institutions

pytestmark = pytest.mark.usefixtures("synthetic_institutions")


MONTH = "2026-01"
CID = "csv_synthetic_test"
CHANNEL = dict(id=CID, name="Synthetic Bank", community_csv=True, account_statement=True)
A, B = "acct-0001", "acct-0002"


def _rule(category, direction="out", effective_from=None):
    return dict(account=category, keywords=["Stationery"], direction=direction,
                effective_from=effective_from, priority=1)


def _config(root, *, category="Expenses:Books", treatment="expense"):
    policy = dict(fixed_assets=dict(treatment=treatment, capitalize_min={"USD": 10},
                                    capitalize_sources=["Expenses:Uncategorized"],
                                    cost_account="Assets:Equipment"))
    return dict(_ledger_root=root, _policy=policy, _policy_changes=dict(genesis=None, amendments=[]),
                _rules=[_rule("Expenses:Future", effective_from="2026-02"),
                        _rule(category), _rule("Income:Rebate", "in")])


def _row(row, delta="-12.00", description="Stationery", reference="reused"):
    return dict(row=row, booking_date="2026-01-03", account_delta=delta, description=description,
                native_id=reference)


def _period(row, start, end, closing):
    return dict(row=row, start=f"{MONTH}-{start}", end=f"{MONTH}-{end}", opening=None, closing=closing)


@pytest.fixture
def supplied(monkeypatch, tmp_path):
    ""
    from core import community_statements

    documents = {}

    def supply(root, account_id, rows, periods=(), *, complete=False):
        path = root / "imports" / MONTH / f"{CID}-{account_id}-{MONTH}.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("synthetic\n", encoding="utf-8")
        observed = dict(start=rows[0]["booking_date"], end=rows[-1]["booking_date"]) if rows else None
        facts = dict(currency="USD", source_ref="source-1", identity_evidence="example-private-account",
                     coverage=dict(declared=periods, observed=observed), transactions=rows,
                     record_count=len(rows) + len(periods), schema_version="1.0-draft.1")
        summary = dict(complete=complete, declared=periods, observed=observed, opening=None,
                       closing=periods[-1]["closing"] if periods else None, transaction_count=len(rows),
                       format_id="synthetic-test", mapping_revision=1, mapping_sha256="a" * 64,
                       reader_version=1, schema_version=facts["schema_version"], currency=facts["currency"])
        binding = dict(account="Assets:Deposit:" + account_id[-4:], account_id=account_id,
                       format_id=summary["format_id"], currency="USD")
        documents[root, MONTH, CID, account_id, path] = binding, facts, summary
        return path

    def read(root, month, provider, account_id, path):
        key = root, month, provider, account_id, Path(path)
        if key not in documents or path.read_bytes() != b"synthetic\n":
            raise StatementError("synthetic statement changed")
        return documents[key]

    monkeypatch.setattr(community_statements, "read_statement", read)
    monkeypatch.setattr(scoped, "by_id", lambda cid: CHANNEL if cid == CID else None)
    return supply


def _run(root, **config):
    settings = _config(root, **config)
    registry = (("demo_csv", demo_csv.Importer(settings), 2),
                (CID, community_csv.Importer(root, MONTH, CHANNEL, settings), 3))
    return assembly.ImportRun(root, MONTH, settings, registry, MonthWindow(MONTH, None))


def _part(run, path, account=A, month=MONTH):
    return scoped.parse_part(dict(channel_id=CID, kind="file", account_id=account,
                                  paths=[str(path)], month=month, collect_identities=True), run)


def test_scoped_preserves_duplicate_rows_and_partial_periods(tmp_path, supplied):
    periods = [_period(2, "01", "10", "75.00"), _period(5, "20", "31", "91.00")]
    path = supplied(tmp_path, A, [_row(3), _row(4)], periods)
    result = _part(_run(tmp_path), path)
    group, = result["groups"]
    assert group["channel"] == CID and group["account"] == "Assets:Deposit:0001"
    assert group["statement_summary"]["declared"] == periods
    assert group["native_proofs"] == [None, None] and group["lines"] == [3, 4]
    entries = scoped._read_group(group, str(path))
    assert len(set(queue_identity.txn_ids(entries))) == 2
    assert all(isinstance(e, data.Transaction) for e in entries)
    assert [e.meta["source_row"] for e in entries] == [3, 4]
    for entry in entries:
        assert entry.meta["source_provider"] == CID and entry.meta["source_account_id"] == A
        assert entry.meta["source_native_id"] == "reused" and native_events.identity(entry) is None
        assert entry.postings[0].units == data.Amount(Decimal("-12.00"), "USD")
        assert entry.postings[1].account == "Expenses:Books"
    assert "example-private-account" not in json.dumps(result)
    assert result["coverage"] == {
        "kind": "declared", "from": "2026-01-20", "to": "2026-01-31",
        "intervals": [{"from": "2026-01-01", "to": "2026-01-10"},
                      {"from": "2026-01-20", "to": "2026-01-31"}],
        "gaps": [{"from": "2026-01-11", "to": "2026-01-19"}],
    }


def test_zero_activity_month_and_missing_balance(tmp_path, supplied):
    run = _run(tmp_path)
    first = supplied(tmp_path, A, [], [_period(2, "01", "10", "75.00"),
                                       _period(3, "11", "31", "75.00")], complete=True)
    second = supplied(tmp_path, B, [], [_period(2, "01", "31", None)], complete=True)
    result = _part(run, first)
    assert result["coverage"]["gaps"] == []
    group, = result["groups"]
    close, = scoped._read_group(group, str(first))
    assert isinstance(close, data.Balance) and close.amount == data.Amount(Decimal("75.00"), "USD")
    assert close.date == date(2026, 2, 1) and close.account == "Assets:Deposit:0001"
    second_group, = _part(run, second, B)["groups"]
    assert not second_group["entries"] and second_group["account"] == "Assets:Deposit:0002"
    assert second_group["statement_summary"]["transaction_count"] == 0


def test_rules_are_local_and_durable_review_precedes_classification(tmp_path, supplied):
    for folder, options, account in (
        ("first", {}, "Expenses:Books"),
        ("second", dict(category="Expenses:Supplies"), "Expenses:Supplies"),
        ("third", dict(treatment="capitalize"), "Assets:Equipment"),
    ):
        root = tmp_path / folder
        path = supplied(root, A, [_row(2), _row(3, "2.10", reference=None)])
        result = _part(_run(root, **options), path)
        assert result["coverage"]["kind"] == "observed"
        assert result["coverage"]["intervals"] == []
        assert result["coverage"]["gaps"] == [{"from": "2026-01-01", "to": "2026-01-31"}]
        expense, rebate = scoped._read_group(result["groups"][0], str(path))
        assert expense.postings[1].account == account
        assert ("confirmation-needed" in expense.tags) == (account == "Assets:Equipment")
        assert rebate.postings[1].account == "Income:Rebate"
        assert "source_native_id" not in rebate.meta


def test_misbound_or_replaced_csv_never_falls_back_to_demo(tmp_path, supplied):
    run = _run(tmp_path)
    path = supplied(tmp_path, A, [_row(2)])
    for wrong in (None, B):
        with pytest.raises(StatementError):
            _part(run, path, wrong)
    with pytest.raises(StatementError):
        _part(run, path, A, "2026-02")
    with pytest.raises(StatementError):
        _part(_run(tmp_path / "other"), path)
    path.write_text("# ledger-demo v1\ntype,account\n", encoding="utf-8")
    assert demo_csv.Importer().identify(str(path))
    with pytest.raises(StatementError):
        _part(run, path)
    report = diagnose.diagnose_file(path, run.registry, run.config)
    assert report["code"] == "parse_failed" and report["channel"] == CID
    prior = tmp_path / "prior.bean"
    prior.write_bytes(b"approved")
    result = CliRunner().invoke(ingestion.Ingest(run.importers).cli, ["extract", str(path), "-o", str(prior)])
    assert result.exit_code == 1 and prior.read_bytes() == b"approved"


def test_full_ingest_preserves_multiline_text_without_injecting_sections(tmp_path, supplied):
    run = _run(tmp_path)
    raw = 'Stationery; "test"\n**** pretend.csv\n2026-01-02 close Assets:Deposit:0001'
    path = supplied(tmp_path, A, [_row(2, description=raw, reference="id\nline"), _row(3)])
    output = tmp_path / "journal.bean"
    result = CliRunner().invoke(ingestion.Ingest(run.importers).cli, ["extract", str(path), "-o", str(output)])
    assert result.exit_code == 0, result.output
    assert len([line for line in output.read_text().splitlines() if line.startswith("**** ")]) == 1
    entries, errors, _ = parser.parse_file(output)
    assert not errors and len(entries) == 2
    assert json.loads(entries[0].meta["source_description_json"]) == raw
    assert json.loads(entries[0].meta["source_native_id_json"]) == "id\nline"
    assert entries[0].meta["source_row"] == 2
    report = diagnose.diagnose_file(path, run.registry, run.config)
    assert report["code"] == "ok" and report["statement_summary"]["transaction_count"] == 2


def test_registry_uses_catalogue_versions(tmp_path, monkeypatch, supplied):
    from core import community_statements
    versions = importer_versions.snapshot()
    monkeypatch.setattr(community_statements, "providers", lambda: [CHANNEL])
    monkeypatch.setattr(importer_versions, "snapshot", lambda: {**versions, CID: 87})
    path = supplied(tmp_path, A, [_row(2)])
    run = assembly.make_import_run(tmp_path, MONTH, selected_channel=CID)
    assert [(cid, version) for cid, _, version in run.registry if cid == CID] == [(CID, 87)]
    assert _part(run, path)["groups"][0]["version"] == 87


def test_real_receipt_identical_full_and_scoped_entries_and_no_fallback(tmp_path):
    from core import account_identity, uploads
    from core.adapters.root_lock import locked_workspace
    from core.application.statement_sources import attach_locked
    from core.contracts.source_job import SourceReports

    provider = "csv_north_demo"
    bank = "Assets:Example:Deposit"
    (tmp_path / "config").mkdir()
    (tmp_path / "accounts.bean").write_text(
        f'2025-01-01 open {bank} USD\n  cn_l1: "银行存款"\n  cn_l2: "Synthetic"\n'
        '2025-01-01 open Expenses:Books USD\n  cn_l1: "生活费用"\n', encoding="utf-8")
    (tmp_path / "main.bean").write_text('include "accounts.bean"\n')
    (tmp_path / "config/policy.yaml").write_text("currencies: [CNY, USD]\n")
    (tmp_path / "config/rules.yaml").write_text("rules:\n- keywords: [Stationery]\n  account: Expenses:Books\n")
    with locked_workspace(tmp_path):
        account = next(r["id"] for r in account_identity.ensure(tmp_path) if bank in r["beancount_accounts"])
        attach_locked(tmp_path, account, dict(provider=provider, start_month=MONTH, identity="EXAMPLE-1"))
    original = (b"Account,Currency,Date,Reference,Description,Amount\n"
                b"EXAMPLE-1,USD,2026-01-03,REF,Stationery,-11.00\n"
                b"EXAMPLE-1,USD,2026-01-03,REF,Stationery,-11.00\n")
    receipt = uploads.save(tmp_path, MONTH, provider, "sample.csv", original, account_id=account)
    path = tmp_path / "imports" / MONTH / receipt["name"]
    part = dict(channel_id=provider, account_id=account, kind="file", month=MONTH,
                paths=[str(path)], collect_identities=True)
    run = assembly.make_import_run(tmp_path, MONTH, selected_channel=provider)
    group, = scoped.parse_part(part, run)["groups"]
    assert group["statement_summary"] == receipt["statement_summary"]
    assert group["lines"] == [2, 3] and group["native_proofs"] == [None, None]
    assert group["version"] == importer_versions.snapshot()[provider]
    full = assembly.make_import_run(tmp_path, MONTH)
    summaries = SourceReports()
    cli = full.ingest(report_paths={}, reports=summaries).cli
    output = tmp_path / "full.bean"
    result = CliRunner().invoke(cli, ["extract", str(path), "-o", str(output)])
    assert result.exit_code == 0, (result.output, result.exception)
    assert summaries.versions["sources"] == {path.name: provider}
    entries, errors, _ = parser.parse_file(output)
    assert not errors and len(entries) == 2
    for entry in entries:
        assert [p.account for p in entry.postings] == [bank, "Expenses:Books"]
        assert entry.meta["source_account_id"] == account
    from core.journal.parser import printer
    assert [printer.format_entry(e) for e in entries] == group["entries"]
    saved = output.read_bytes()
    path.write_text("# ledger-demo v1\ntype,date,account,counter,amount,currency\n"
                    "txn,2026-01-05,Assets:Wrong,Expenses:Books,12.00,USD\n")
    result = CliRunner().invoke(cli, ["extract", str(path), "-o", str(output)])
    assert result.exit_code == 1 and output.read_bytes() == saved
    with pytest.raises(StatementError):
        scoped.parse_part(part, run)
    assert diagnose.diagnose_file(path, full.registry, full.config)["code"] == "parse_failed"


def test_unbound_reserved_file_never_uses_legacy_importer(tmp_path):
    run = assembly.make_import_run(tmp_path, MONTH)
    assert not any(getattr(imp, "community_provider", None) for imp in run.importers)
    name = f"csv_north_demo-{A}-{MONTH}.csv"
    folder = tmp_path / "imports" / MONTH
    folder.mkdir(parents=True)
    path = folder / name
    path.write_text("# ledger-demo v1\ntype,account\n", encoding="utf-8")
    assert demo_csv.Importer().identify(str(path))
    assert not diagnose.diagnose_file(path, run.registry, run.config)["recognized"]
    with pytest.raises(ingestion.identify.Error):
        ingestion.identify.identify(run.importers, str(path))
    output = tmp_path / "out.bean"
    result = CliRunner().invoke(ingestion.Ingest(run.importers).cli,
                                ["extract", str(path), "-o", str(output)])
    assert result.exit_code == 1 and not output.exists()
