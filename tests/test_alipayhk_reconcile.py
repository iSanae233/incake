"""Synthetic cash-source regressions. Never reads a live ledger or real PDFs."""

from core.composition.ledger_queries import queries
import copy
from core.application import month_extract, month_review, scoped_sources
import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from core.journal.core import amount, data
from core.journal.parser import parser, printer
from tests.fixtures import pdf_writer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from functools import partial
from core.application.source_history import alipayhk_dependencies as _alipayhk_dependencies
from core.composition.source_reads import files as source_reads
alipayhk_dependencies = partial(_alipayhk_dependencies, source_reads=source_reads)
from core.queue import txn_id, txn_ids
from importers import alipayhk, alipayhk_reconcile as rec, diagnose, month_window, za

ACCOUNT = "Assets:Test:Bank"
from core.composition.wallet_imports import wallet_reads

CONFIG = {"_wallet_reads": wallet_reads, "importers": {"alipayhk": {"funding_account": ACCOUNT},
                        "za": {"account": ACCOUNT, "mirror_keywords": ["ALIPAY", "AlipayHK", "Wise Payments"]}},
          "unknown_expense_account": "Expenses:Uncategorized",
          "unknown_income_account": "Income:Uncategorized", "detail_mappings": []}


def tx(day, value, *, wallet=False, merchant="Sample Shop", refund=False,
       currency="HKD", account=ACCOUNT, serial="", source=None):
    meta = data.new_metadata(source or ("alipayhk-2026-08.pdf" if wallet else "za-2026-08.pdf"), 8)
    meta["time"] = "12:34:56"
    if serial:
        meta["serial"] = serial
    units = amount.Amount(Decimal(value), currency)
    return data.Transaction(meta, date.fromisoformat(day), "*", merchant if wallet else None,
                            ("退款" if refund else "支付") if wallet else "AlipayHK*" + merchant,
                            {"refund"} if refund else set(), data.EMPTY_SET,
                            [data.Posting(account, units, None, None, None, None),
                             data.Posting("Expenses:Uncategorized", None, None, None, None, None)])


def run(wallets, banks, month="2026-08", **kwargs):
    return rec.reconcile([("alipayhk", wallets), ("za", banks)], CONFIG, month, **kwargs)


def test_conflicting_amount_uses_bank_cash_and_identity_and_leaves_review_evidence():
    w = tx("2026-08-29", "-127.50", wallet=True, serial="WALLET")
    b = tx("2026-08-29", "-119.50", serial="BANK")
    original = copy.deepcopy([w, b])
    groups, report = run([w], [b])
    result = groups[1][1][0]
    assert groups[0][1] == []
    assert result.date == b.date and result.postings == b.postings
    assert txn_id(result) == txn_id(b)
    assert result.meta["serial"] == "BANK"
    assert result.meta["alipayhk_serial"] == "WALLET"
    assert result.meta["alipayhk_wallet_amount"] == "-127.50 HKD"
    assert result.meta["alipayhk_event_date"] == w.date
    assert result.meta["alipayhk_source"] == "alipayhk-2026-08.pdf"
    assert "confirmation-needed" in result.tags
    assert report["counts"] == {"amount_conflict": 1}
    assert [w, b] == original

    entries, errors, _ = parser.parse_string(printer.format_entry(result))
    assert not errors
    assert entries[0].meta["alipayhk_event_date"] == w.date


def test_month_boundary_refund_only_posts_actual_receipt_month():
    w = tx("2026-08-30", "48.60", wallet=True, refund=True)
    opening = data.Balance(data.new_metadata("za-2026-08.pdf", 0), date(2026, 9, 1),
                           ACCOUNT, amount.Amount(Decimal("500"), "HKD"), None, None)
    august, report = run([w], [opening])
    assert not august[0][1]
    assert august[1][1] == [opening]
    assert report["counts"] == {"refund_pending": 1}
    receipt = tx("2026-09-01", "48.60", merchant="Sample Shop", refund=True)
    september, report = run([], [receipt], "2026-09", prior_refunds=[w])
    result = september[1][1][0]
    assert result.date == date(2026, 9, 1)
    assert result.postings == receipt.postings
    assert result.meta["alipayhk_event_date"] == date(2026, 8, 30)
    assert txn_id(result) == txn_id(receipt)
    assert "refund" in result.tags
    assert report["counts"] == {"matched": 1}


@pytest.mark.parametrize("bank_changes", [
    {"account": "Assets:Test:Other"}, {"currency": "CNY"},
    {"value": "48.60"}, {"day": "2026-08-20"},
])
def test_no_match_across_accounts_currencies_directions_or_distant_dates(bank_changes):
    w = tx("2026-08-29", "-48.60", wallet=True)
    args = dict(day="2026-08-29", value="-48.60")
    args.update(bank_changes)
    b = tx(**args)
    _, report = run([w], [b])
    assert not report["counts"].get("matched")
    assert not report["counts"].get("amount_conflict")


def test_crossed_amounts_from_different_known_merchants_are_not_associated():
    a = tx("2026-08-29", "-37.50", wallet=True, merchant="Shop A")
    b = tx("2026-08-29", "-42.50", wallet=True, merchant="Shop B")
    banks = [tx("2026-08-29", "-37.50", merchant="Shop B"),
             tx("2026-08-29", "-42.50", merchant="Shop A")]
    output, report = run([a, b], banks)
    assert report["counts"] == {"merchant_conflict": 2, "bank_unmatched": 2}
    assert [e.payee for e in output[1][1]] == [None, None]
    assert [e.postings for e in output[1][1]] == [e.postings for e in banks]


def test_equal_amount_known_different_merchant_is_not_associated():
    w = tx("2026-08-29", "-37.50", wallet=True, merchant="Shop A")
    b = tx("2026-08-29", "-37.50", merchant="Shop B")
    output, report = run([w], [b])
    assert report["counts"] == {"merchant_conflict": 1, "bank_unmatched": 1}
    assert output[1][1][0].payee is None


def test_original_amount_is_preferred_when_merchant_also_matches():
    w = tx("2026-08-29", "-37.50", wallet=True)
    banks = [tx("2026-08-29", "-37.50"), tx("2026-08-29", "-32.50")]
    output, report = run([w], banks)
    assert report["counts"] == {"matched": 1, "bank_unmatched": 1}
    assert output[1][1][0].payee == "Sample Shop"
    assert output[1][1][1].payee is None


@pytest.mark.parametrize("same_amount", [True, False])
def test_two_way_ambiguity_is_reported_and_never_greedily_paired(same_amount):
    wallets = [tx("2026-08-29", "-37.50", wallet=True) for _ in range(2)]
    banks = [tx("2026-08-29", "-37.50" if same_amount else "-32.50")]
    output, report = run(wallets, banks)
    assert report["counts"] == {"ambiguous": 2, "bank_unmatched": 1}
    assert output[1][1][0].payee is None
    assert output[1][1][0].postings == banks[0].postings


def test_amount_conflict_requires_same_day_and_same_merchant():
    w = tx("2026-08-29", "-37.50", wallet=True)
    for b in [tx("2026-08-30", "-32.50"), tx("2026-08-29", "-32.50", merchant="Other")]:
        _, report = run([w], [b])
        assert not report["counts"].get("amount_conflict")


def test_refund_must_not_explain_a_receipt_before_the_event():
    w = tx("2026-08-30", "48.60", wallet=True, refund=True)
    b = tx("2026-08-29", "48.60", refund=True)
    _, report = run([w], [b])
    assert report["counts"] == {"refund_pending": 1, "bank_unmatched": 1}


def test_independent_wallet_preserves_original_semantics():
    config = copy.deepcopy(CONFIG)
    config["importers"]["alipayhk"]["funding_account"] = "Assets:Test:Wallet"
    groups = [("alipayhk", [tx("2026-08-29", "-37.50", wallet=True, account="Assets:Test:Wallet")])]
    output, report = rec.reconcile(groups, config, "2026-08")
    assert output is groups and report is None


@pytest.mark.parametrize("reverse_wallets", [False, True])
@pytest.mark.parametrize("reverse_banks", [False, True])
@pytest.mark.parametrize("reverse_groups", [False, True])
def test_report_is_byte_stable_for_reversed_entries_and_groups_without_reordering_cash(
        reverse_wallets, reverse_banks, reverse_groups):
    wallets = [
        tx("2026-08-04", "-11.20", wallet=True, merchant="Shop A"),
        tx("2026-08-07", "-13.20", wallet=True, merchant="Shop B"),
        tx("2026-08-08", "-21.30", wallet=True, merchant="Shop C"),
        tx("2026-08-09", "7.80", wallet=True, merchant="Shop D", refund=True),
        tx("2026-08-10", "-8.90", wallet=True, merchant="Shop E"),
        tx("2026-08-11", "-9.10", wallet=True, merchant="Shop F"),
        tx("2026-08-11", "-9.10", wallet=True, merchant="Shop F"),
        tx("2026-08-12", "-15.10", wallet=True, merchant="Shop G"),
    ]
    banks = [
        tx("2026-08-05", "-11.20", merchant="Shop A"),
        tx("2026-08-06", "-13.20", merchant="Shop B"),
        tx("2026-08-08", "-19.30", merchant="Shop C"),
        tx("2026-08-11", "-9.10", merchant="Shop F"),
        tx("2026-08-04", "-14.10", merchant="Shop H"),
        tx("2026-08-12", "-15.10", merchant="Shop I"),
    ]
    groups = [("alipayhk", wallets[::2]), ("za", banks[::2]),
              ("alipayhk", wallets[1::2]), ("za", banks[1::2])]
    original = copy.deepcopy(groups)
    reference_output, reference_report = rec.reconcile(groups, CONFIG, "2026-08")
    order = list(range(len(groups)))
    if reverse_groups:
        order.reverse()
    def reordered(value):
        result = []
        for index in order:
            cid, entries = value[index]
            reverse = reverse_wallets if cid == "alipayhk" else reverse_banks
            result.append((cid, list(reversed(entries)) if reverse else list(entries)))
        return result
    inputs = reordered(groups)
    output, report = rec.reconcile(inputs, CONFIG, "2026-08")
    assert output == reordered(reference_output)
    assert groups == original
    for (cid, before), (_, after) in zip(inputs, output):
        if cid == "za":
            assert txn_ids(after) == txn_ids(before)
            assert [(e.date, e.narration, e.postings) for e in after] == [
                (e.date, e.narration, e.postings) for e in before]
        else:
            assert after == []
    assert report == reference_report
    assert json.dumps(report, ensure_ascii=False) == json.dumps(reference_report, ensure_ascii=False)
    assert report["counts"] == {"matched": 2, "amount_conflict": 1,
                                "refund_pending": 1, "wallet_unmatched": 1,
                                "ambiguous": 2, "merchant_conflict": 1,
                                "bank_unmatched": 3}
    dates = [(item.get("bank") or item["wallet"])["date"] for item in report["items"]]
    assert dates == sorted(dates)
    # Bank dates, not the earlier/later wallet event dates, place these items.
    assert [item["status"] for item in report["items"][:3]] == ["bank_unmatched", "matched", "matched"]


def test_report_order_uses_sources_numeric_lines_and_complete_fields_to_break_ties():
    def sourced(day, value, file, line, *, wallet=False):
        entry = tx(day, value, source=file, wallet=wallet, refund=wallet)
        return entry._replace(meta={**entry.meta, "lineno": line})
    banks = [sourced("2026-08-06", "-17.20", "za-b.pdf", 1),
             sourced("2026-08-06", "-13.20", "za-a.pdf", 10),
             sourced("2026-08-06", "-19.20", "za-a.pdf", 2),
             sourced("2026-08-06", "-11.20", "za-a.pdf", 2)]
    pending = [sourced("2026-08-05", "7.80", "wallet-z.pdf", 9, wallet=True)]
    _, report = run(pending, banks)
    _, reverse = run(list(reversed(pending)), list(reversed(banks)))
    assert json.dumps(report, ensure_ascii=False) == json.dumps(reverse, ensure_ascii=False)
    assert report["items"][0]["status"] == "refund_pending"
    facts = [item["bank"] for item in report["items"][1:]]
    assert [(f["source"]["file"], f["source"]["line"]) for f in facts] == [
        ("za-a.pdf", 2), ("za-a.pdf", 2), ("za-a.pdf", 10), ("za-b.pdf", 1)]
    assert [f["amount"] for f in facts[:2]] == ["-11.20", "-19.20"]


def test_missing_or_wrong_month_bank_source_blocks_instead_of_booking_wallet():
    w = tx("2026-08-29", "-37.50", wallet=True)
    for banks in [[], [tx("2026-09-01", "-37.50")]]:
        output, report = run([w], banks)
        assert report["blocking"] and report["code"] == "bank_source_missing"
        assert output[0][1] == [w]  # caller must refuse the whole extraction


def wallet_pdf(path, rows, *, coverage=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with pdf_writer.write_pdf(path) as doc:
        page = doc.new_page()
        lines = ["AlipayHK Transaction Statement"]
        if coverage is not None:
            lines += ["Time Range", coverage, "Transaction Type", "All Types"]
        for date_text, sign, value, merchant, refund in rows:
            lines += [date_text, "12:34:56", "1234567890123456789",
                      "退款" if refund else "支付", "Refund" if refund else "Payment",
                      merchant, f"{sign} HKD {value}"]
        for i, line in enumerate(lines):
            page.text(40, 40 + i * 16, line, fontsize=10)


def bank_pdf(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with pdf_writer.write_pdf(path) as doc:
        page = doc.new_page()
        for y, text in [(30, "ZA Bank CONSOLIDATED MONTHLY STATEMENT"),
                        (50, "Statement Date : 30 Sep 2026"), (80, "HKD Savings")]:
            page.text(40, y, text, fontsize=9)
        for x, text in [(50,"Date"),(120,"Transaction Details"),(375,"Deposit"),(440,"Withdrawal"),(515,"Balance")]:
            page.text(x, 110, text, fontsize=8)
        for x, text in [(50,"01 Sep 2026"),(120,"AlipayHK*Sample Shop"),(375,"48.60"),(515,"548.60")]:
            page.text(x, 140, text, fontsize=8)
        page.text(120, 152, "ZA Card refund", fontsize=8)
        page.text(120, 164, "ZA Card 消费退回", fontsize=8)


def test_synthetic_pdf_hook_and_diagnosis_share_cross_month_evidence(tmp_path, monkeypatch):
    root = tmp_path / "root"
    prior = root / "imports/2026-08/alipayhk-2026-08.pdf"
    source = root / "imports/2026-09/za-2026-09.pdf"
    wallet_pdf(prior, [("30 Aug 2026", "+", "48.60", "Sample Shop", True)])
    bank_pdf(source)
    monkeypatch.setenv("LEDGER_ROOT", str(root))
    monkeypatch.setenv("LEDGER_MONTH", "2026-09")
    monkeypatch.setattr("importers.rules.classify", lambda _c, _n, _p, default, month=None, **kwargs: default)
    wallet_imp, bank_imp = alipayhk.Importer(CONFIG), za.Importer(CONFIG)
    month_window.wrap(wallet_imp)
    month_window.wrap(bank_imp)
    registry = [("alipayhk", wallet_imp, alipayhk.VERSION), ("za", bank_imp, za.VERSION)]
    bank_entries = bank_imp.extract(str(source))
    cash = next(e for e in bank_entries if isinstance(e, data.Transaction))
    assert cash.postings[0].units.number == Decimal("48.60")
    assert "refund" in cash.tags and cash.postings[1].account == "Income:Uncategorized"
    report_path = tmp_path / "report.json"
    monkeypatch.setenv(rec.REPORT_ENV, str(report_path))
    output = rec.make_hook(CONFIG, registry, history_dependencies=alipayhk_dependencies)([(str(source), bank_entries, ACCOUNT, bank_imp)], [])
    actual_report = json.loads(report_path.read_text(encoding="utf8"))
    files = [diagnose.diagnose_file(source, registry, CONFIG)]
    preview = diagnose.alipayhk_preview(files, CONFIG, [str(source)], history_dependencies=alipayhk_dependencies)
    assert preview == actual_report
    assert preview["counts"] == {"matched": 1}
    assert files[0]["_entries"] == output[0][1]
    receipt = next(e for e in output[0][1] if isinstance(e, data.Transaction))
    assert receipt.date == date(2026, 9, 1) and txn_id(receipt) == txn_id(cash)
    assert receipt.meta["alipayhk_event_date"] == date(2026, 8, 30)
    assert any("imports/2026-08/alipayhk-2026-08.pdf" in k for k in preview["dependencies"])
    assert prior.is_file()


def test_declared_partial_coverage_survives_scoped_aggregation(tmp_path):
    from core.contracts.source_job import SourceReports
    from importers.scoped import combine, parse_part
    from types import SimpleNamespace

    wallet = tmp_path / "imports/2026-09/alipayhk-2026-09.pdf"
    bank = tmp_path / "imports/2026-09/za-2026-09.pdf"
    wallet_pdf(wallet, [("30 Sep 2026", "-", "9.90", "Sample Shop", False),
                        ("01 Oct 2026", "-", "2.20", "Another Shop", False)],
               coverage="30 Sep 2026 - 08 Oct 2026")
    bank_pdf(bank)
    imp = alipayhk.Importer(CONFIG)
    bank_imp = za.Importer(CONFIG)
    window = month_window.MonthWindow("2026-09")
    window.wrap(imp)
    registry = [("alipayhk", imp, alipayhk.VERSION), ("za", bank_imp, za.VERSION)]
    run_for_month = SimpleNamespace(registry=registry, window=window)
    wallet_part = parse_part({"channel_id": "alipayhk", "kind": "file", "paths": [str(wallet)]}, run_for_month)
    bank_part = parse_part({"channel_id": "za", "kind": "file", "paths": [str(bank)]}, run_for_month)
    assert wallet_part["coverage"] == {"kind": "declared", "from": "2026-09-30", "to": "2026-10-08"}
    assert len(wallet_part["groups"][0]["entries"]) == 1
    reports = SourceReports()
    combine({"month": "2026-09", "work": str(tmp_path / "work"),
             "output": str(tmp_path / "out.bean"), "groups": wallet_part["groups"] + bank_part["groups"]},
            CONFIG, tmp_path, {}, history_dependencies=alipayhk_dependencies, reports=reports)
    report = reports.alipayhk
    gap = next(item for item in report["items"] if item["status"] == "bank_unmatched")
    assert gap["code"] == "wallet_coverage_gap"
    assert gap["coverage"] == [{"file": wallet.name, "from": "2026-09-30", "to": "2026-10-08"}]
    assert gap["evidence"]["candidates"] == []
    assert gap["bank"]["amount"] == "48.60"
    assert gap["required_evidence"]


def test_undated_wallet_document_does_not_prove_a_coverage_gap():
    b = tx("2026-08-03", "-35")
    names_and_intervals = [("explicit.pdf", ((date(2026, 8, 31), date(2026, 9, 4)),)),
                           ("undated.pdf", ())]
    _, report = run([], [b], wallet_coverage=names_and_intervals)
    assert report["items"][0]["code"] == "wallet_missing_evidence"


def test_type_filtered_wallet_statement_does_not_prove_full_coverage():
    assert alipayhk.declared_coverage(
        ["Time Range", "01 Aug 2026 - 31 Aug 2026", "Transaction Type", "Payments"]
    ) == ()


def test_missing_bank_hook_raises_and_diagnose_reports_block(tmp_path, monkeypatch):
    path = tmp_path / "alipayhk-2026-08.pdf"
    wallet_pdf(path, [("29 Aug 2026", "-", "37.50", "Sample Shop", False)])
    monkeypatch.setenv("LEDGER_MONTH", "2026-08")
    monkeypatch.setenv("LEDGER_ROOT", str(tmp_path))
    monkeypatch.setattr("importers.rules.classify", lambda _c, _n, _p, default, month=None, **kwargs: default)
    imp = alipayhk.Importer(CONFIG)
    registry = [("alipayhk", imp, alipayhk.VERSION)]
    entries = imp.extract(str(path))
    with pytest.raises(ValueError, match="缺少本月"):
        rec.make_hook(CONFIG, registry, history_dependencies=alipayhk_dependencies)([(str(path), entries, ACCOUNT, imp)], [])
    files = [diagnose.diagnose_file(path, registry, CONFIG)]
    preview = diagnose.alipayhk_preview(files, CONFIG, [str(path)], history_dependencies=alipayhk_dependencies)
    assert preview["blocking"] and files[0]["code"] == "parse_failed"


def test_dependencies_track_replacement_removal_addition_and_version(tmp_path, monkeypatch):
    initial = alipayhk_dependencies(tmp_path, "2026-09")
    p = tmp_path / "imports/2026-08/alipayhk-2026-08.pdf"
    wallet_pdf(p, [("30 Aug 2026", "+", "48.60", "Sample Shop", True)])
    added = alipayhk_dependencies(tmp_path, "2026-09")
    assert len(added) == len(initial)+1
    wallet_pdf(tmp_path / "second.pdf", [("30 Aug 2026", "+", "39.50", "Sample Shop", True)])
    p.write_bytes((tmp_path / "second.pdf").read_bytes())
    changed = alipayhk_dependencies(tmp_path, "2026-09")
    assert changed != added
    p.unlink()
    assert alipayhk_dependencies(tmp_path, "2026-09") == initial
    from core.contracts import importer_versions
    versions = {**importer_versions.snapshot(), "alipayhk_reconcile": rec.VERSION + 1}
    monkeypatch.setattr(importer_versions, "snapshot", lambda: versions)
    assert alipayhk_dependencies(tmp_path, "2026-09") != initial


def test_dependencies_track_funding_configuration(tmp_path):
    initial = alipayhk_dependencies(tmp_path, "2026-09")
    from tests.fixtures.instance_setup import write_setup
    write_setup(tmp_path, [{"channel": "za", "tail": "9144"}])
    assert alipayhk_dependencies(tmp_path, "2026-09") != initial


@pytest.mark.parametrize("suffix", ["ZA Card refund ZA Card 消费退回", "ZA Card refund ZA Card 消費退回"])
def test_bilingual_refund_continuations_are_not_merchant_names(suffix):
    w = tx("2026-08-30", "48.60", wallet=True, merchant="Sample Shop Limited", refund=True)
    b = tx("2026-09-01", "48.60", merchant="Sample Shop", refund=True)
    b = b._replace(narration=b.narration + " " + suffix)
    output, report = run([], [b], "2026-09", prior_refunds=[w])
    assert report["counts"] == {"matched": 1}
    assert output[1][1][0].postings == b.postings


def test_repeated_bank_table_header_is_not_a_merchant_name():
    w = tx("2026-08-29", "-37.50", wallet=True)
    b = tx("2026-08-29", "-37.50")
    b = b._replace(narration=b.narration + " 日期 收支详情 存入 支出 结余")
    output, report = run([w], [b])
    assert report["counts"] == {"matched": 1}
    assert output[1][1][0].narration == b.narration
    assert output[1][1][0].postings == b.postings
    other = w._replace(payee="Different Shop")
    _, report = run([other], [b])
    assert report["counts"] == {"merchant_conflict": 1, "bank_unmatched": 1}


def test_snapshot_dependencies_do_not_expose_internal_keys_or_loop_after_learning(tmp_path):
    from core import month_state as ms
    from tests.fixtures.instance_setup import write_setup
    root = tmp_path
    write_setup(root, [{"channel": "za", "tail": "9144"}])
    current = root / "imports/2026-09/za-2026-09.pdf"
    bank_pdf(current)
    prior = root / "imports/2026-08/alipayhk-2026-08.pdf"
    wallet_pdf(prior, [("30 Aug 2026", "+", "48.60", "Sample Shop", True)])
    (root / "ledger").mkdir()
    extracted = root / "ledger/extracted-2026-09.bean"
    def snapshot():
        from core import extract_versions
        inputs = ms.input_snapshot(root, "2026-09")
        capability = extract_versions.manifest({current.name: "za"}, inputs)
        extracted.write_text(ms.format_extract_trailer(inputs, "0"*16)
                             + extract_versions.format_manifest(capability), encoding="utf8")
    snapshot()
    original = ms.input_snapshot(root, "2026-09")
    (root / "accounts.bean").write_text('; automatic account metadata rewrite\n', encoding="utf8")
    (root / "config/rules.yaml").write_text('rules: []\n', encoding="utf8")
    write_setup(root, [{"channel": "za", "tail": "9144", "label": "Renamed bank"}])
    assert ms.input_snapshot(root, "2026-09") == original
    assert not ms.month_state(root, "2026-09", queries=queries)["stale"]["extract"]["flag"]
    wallet_pdf(root / "replacement.pdf", [("30 Aug 2026", "+", "39.50", "Sample Shop", True)])
    prior.write_bytes((root / "replacement.pdf").read_bytes())
    state = ms.month_state(root, "2026-09", queries=queries)["stale"]["extract"]
    assert state["flag"] and state["why"] == "AlipayHK 核对依据有变动"
    assert state["changes"] == {"added": [], "removed": [], "replaced": []}
    assert "@alipayhk" not in json.dumps(state)
    snapshot()
    assert not ms.month_state(root, "2026-09", queries=queries)["stale"]["extract"]["flag"]


def test_report_persists_to_queue_and_reports_and_frozen_archive_then_clears(tmp_path, monkeypatch):
    import close_month
    from core import close_archive, queue_api, review_query
    monkeypatch.setattr(close_month, "ROOT", tmp_path)
    _, report = run([tx("2026-08-29", "-127.50", wallet=True)],
                    [tx("2026-08-29", "-119.50")])
    path = close_month.write_alipayhk_report("2026-08", report)
    # API reads the persisted report even with no financial queue items.
    monkeypatch.setattr(review_query, "account_names", lambda _root: {})
    def no_transfer_accounts(_root, *, policy_files):
        assert policy_files is queries.report_files.policy_files
        return []

    monkeypatch.setattr(review_query, "transfer_accounts", no_transfer_accounts)
    monkeypatch.setattr(review_query, "overrides_pending", lambda _root, _month, *, queries: {})
    assert queue_api.read_queue(tmp_path, "2026-08", queries=queries)["alipayhk_reconcile"] == report
    close_month.archive_review("2026-08")
    target = tmp_path / "reports/2026-08/alipayhk-2026-08.yaml"
    assert target.read_bytes() == path.read_bytes()
    def empty_statements(_root, month, _today, *, issued_scope):
        assert (issued_scope.month, issued_scope.archive) == (month, "v1")
        return {}

    monkeypatch.setattr(close_archive, "_statements", empty_statements)
    archive = close_archive.snapshot(tmp_path, "2026-08")
    frozen = archive / "outputs/alipayhk-2026-08.yaml"
    assert frozen.read_bytes() == path.read_bytes()
    close_month.write_alipayhk_report("2026-08", None)
    assert not path.exists()
    assert queue_api.read_queue(tmp_path, "2026-08", queries=queries)["alipayhk_reconcile"] is None
    close_month.archive_review("2026-08")
    assert not target.exists() and frozen.exists()


@pytest.mark.parametrize("fails", [False, True])
def test_extract_bridge_publishes_structured_reconciliation_only_on_success(tmp_path, monkeypatch, fails):
    import close_month
    root = tmp_path
    (root / "imports/2026-08").mkdir(parents=True)
    monkeypatch.setattr(close_month, "ROOT", root)
    monkeypatch.setattr(month_extract, "cleanup_stale_secret_copies", lambda _root, _m, *, log, credential_delivery: None)
    monkeypatch.setattr(month_extract, "activate_api_sources", lambda _root, _m, *, log, credential_delivery: [])
    monkeypatch.setattr(month_extract, "deactivate_api_sources", lambda _c: None)
    monkeypatch.setattr(month_extract, "bill_inputs", lambda _root, _m: ([], []))
    monkeypatch.setattr(month_extract, "prior_extract_state", lambda *_a, **_kw: None)
    from core.adapters import extraction_archive
    monkeypatch.setattr(extraction_archive, "archive_extract", lambda *_a, **_kw: None)
    monkeypatch.setattr(scoped_sources, "merged_extracted", lambda *_a, **_kw: {"txns": []})
    monkeypatch.setattr(month_review, "generate_queue", lambda *_a, **_kw: [])
    monkeypatch.setattr(month_review, "unresolved_count", lambda _root, _m, *, refund_files: 0)
    monkeypatch.setattr(month_extract, "reconcile_line", lambda _root, _m, *, say: None)
    monkeypatch.setattr(month_review, "write_matching_report", lambda *_a, **_kw: None)
    report = {"version": rec.VERSION, "month": "2026-08", "mode": "za_bank_cash",
              "blocking": fails, "code": "bank_source_missing" if fails else "ok",
              "counts": {}, "items": [], "dependencies": {}, "notice": "需要本月银行账单"}
    from core.adapters import source_process
    from core.contracts.source_job import SourceJobResult, SourceReports

    emitted = True
    def job(_root, _code, action, request):
        assert request["month"] == "2026-08"
        if action == "identify":
            return SourceJobResult(0, {})
        reports = SourceReports(versions={"sources": {}, "versions": {}}, alipayhk=report if emitted else None)
        return SourceJobResult(int(fails and emitted), {}, reports)

    monkeypatch.setattr(source_process, "run", job)
    if fails:
        # A failed legacy run must preserve the prior publication, including diagnostics.
        close_month.write_alipayhk_report("2026-08", {**report, "notice": "已发布的核对结果"})
        previous = rec.report_path(root, "2026-08").read_bytes()
        with pytest.raises(close_month.CloseError) as exc:
            close_month.stage_extract("2026-08")
        assert exc.value.exit_arg() == 1
        assert rec.report_path(root, "2026-08").read_bytes() == previous
    else:
        assert close_month.stage_extract("2026-08") == 0
        assert rec.read_report(root, "2026-08") == report
    emitted = False
    assert close_month.stage_extract("2026-08") == 0
    assert rec.read_report(root, "2026-08") is None


@pytest.mark.parametrize("code,notice", [
    ("bank_source_missing", "缺少本月可读的众安银行账单，请补充后重新识别"),
    ("history_unreadable", "请到前月补传原始钱包账单，再重新识别本月"),
])
def test_uploads_preserves_report_and_actionable_error_detail(tmp_path, monkeypatch, code, notice):
    from core import uploads
    import subprocess
    folder = tmp_path / "imports/2026-09"
    folder.mkdir(parents=True)
    (folder / "alipayhk-2026-09.pdf").write_bytes(b"synthetic")
    report = {"blocking": True, "code": code, "notice": notice, "counts": {}}
    doc = {"files": [{"name": "alipayhk-2026-09.pdf", "recognized": True,
                       "channel": "alipayhk", "code": "parse_failed",
                       "alipayhk_reconcile": report}], "alipayhk_reconcile": report}
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw:
                        subprocess.CompletedProcess([], 0, "DIAGNOSE " + json.dumps(doc), ""))
    result = uploads.identify(tmp_path, "2026-09")
    assert result["blocking"] and result["alipayhk_reconcile"] == report
    row = result["files"][0]
    assert row["alipayhk_reconcile"] == report
    assert row["reason"]["detail"] == notice
    assert row["notice"] is None  # batch notice is exposed once at the top level


def test_unreadable_prior_pdf_blocks_both_hook_and_diagnose_with_specific_action(tmp_path, monkeypatch, capsys):
    root = tmp_path
    bad = root / "imports/2026-08/alipayhk-2026-08.pdf"
    bad.parent.mkdir(parents=True)
    bad.write_bytes(b"broken source")
    source = root / "imports/2026-09/za-2026-09.pdf"
    bank_pdf(source)
    monkeypatch.setenv("LEDGER_ROOT", str(root))
    monkeypatch.setenv("LEDGER_MONTH", "2026-09")
    report_path = root / "report.json"
    monkeypatch.setenv(rec.REPORT_ENV, str(report_path))
    imp = za.Importer(CONFIG)
    registry = [("za", imp, za.VERSION)]
    entries = imp.extract(str(source))
    with pytest.raises(rec.ReconcileError, match="前月"):
        rec.make_hook(CONFIG, registry, history_dependencies=alipayhk_dependencies)([(str(source), entries, ACCOUNT, imp)], [])
    assert json.loads(report_path.read_text(encoding="utf8"))["code"] == "history_unreadable"
    diagnose.main([str(source)], registry, CONFIG, history_dependencies=alipayhk_dependencies)
    doc = json.loads(capsys.readouterr().out.split("DIAGNOSE ")[-1])
    assert doc["alipayhk_reconcile"]["code"] == "history_unreadable"
    assert "前月" in doc["files"][0]["alipayhk_reconcile"]["notice"]
