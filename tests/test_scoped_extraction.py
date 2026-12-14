"""Scoped source HTTP and real importer-worker regressions with synthetic data."""
from core.composition.ledger_queries import queries
from pathlib import Path
import sys
import time

import pytest
from flask import Flask
import yaml

MONTH = "2026-08"
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import api_ops
from core import correction_guard, corrections, runs, setup, source_extract
from month_workflow_fixture import seed_root, wechat_statement


def statement(path, amount, account="Assets:CN:BOC"):
    path.write_text(
        "# ledger-demo v1\n"
        "type,date,payee,narration,account,counter,amount,currency\n"
        f"txn,2026-08-14,Sample vendor,Synthetic purchase,{account},Expenses:Food,{amount},CNY\n",
        encoding="utf-8",
    )


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("LEDGER_DATA_HOME", str(tmp_path / "data-home"))
    root = tmp_path / "workspace"
    folder = seed_root(root)
    app = Flask(__name__)
    app.config["TESTING"] = True
    api_ops.register(app, root, scripts_root=REPO)
    return root, folder, app.test_client()


def launch(client, *, ids=None, revision=None):
    body = {"month": MONTH, "stage": "extract"}
    if ids is not None:
        body["scope"] = {"source_ids": ids, "revision": revision}
    return client.post("/api/runs", json=body)


def wait(client, response):
    assert response.status_code == 201, response.get_json()
    run_id = response.json["run_id"]
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        value = client.get(f"/api/runs/{run_id}").get_json()
        if not value["running"]:
            return value
        time.sleep(0.05)
    pytest.fail(f"worker did not finish: {run_id}")


def test_local_default_runs_real_worker_without_implicit_wise(workspace):
    root, folder, client = workspace
    statement(folder / "boc-2026-08.csv", "5.25")
    sources = client.get(f"/api/sources/{MONTH}").json
    local, = [row for row in sources["sources"] if row["channel_id"] == "boc"]
    online, = [row for row in sources["sources"] if row["channel_id"] == "wise"]
    assert sources["default_source_ids"] == [local["id"]]
    assert online["kind"] == "online" and not online["selectable"]
    result = wait(client, launch(client))
    assert result["exit_code"] == 0, result
    assert result["extract_outcome"] == "complete"
    outcomes = {row["source_id"]: row["outcome"] for row in result["source_results"]}
    assert outcomes[local["id"]] == "success"
    assert outcomes[online["id"]] == "not_selected"
    assert runs.history(root, MONTH)[0]["source_results"] == result["source_results"]
    assert "Synthetic purchase" in (root / "ledger" / f"extracted-{MONTH}.bean").read_text(encoding="utf-8")
    state = client.get(f"/api/sources/{MONTH}").json
    assert state["default_source_ids"] == []
    assert state["completeness"]["can_review"] and state["completeness"]["can_apply"]
    assert state["completeness"]["can_close"]
    assert any(item["source_id"] == online["id"] and item["code"] == "source_not_adopted"
               for item in state["completeness"]["advisories"])
    assert launch(client).status_code == 400


def test_scope_validates_revision_and_rejects_other_stages(workspace):
    _, folder, client = workspace
    path = folder / "boc-2026-08.csv"
    statement(path, "1.00")
    sources = client.get(f"/api/sources/{MONTH}").json
    ids = sources["default_source_ids"]
    assert launch(client, ids=[], revision=sources["revision"]).status_code == 400
    assert launch(client, ids=["src-unknown"], revision=sources["revision"]).status_code == 400
    assert client.post("/api/runs", json={"month": MONTH, "stage": "apply",
                       "scope": {"source_ids": ids, "revision": sources["revision"]}}).status_code == 400
    statement(path, "2.00")
    assert launch(client, ids=ids, revision=sources["revision"]).status_code == 409


def test_effective_activity_does_not_bypass_scoped_source_gates(workspace, monkeypatch):
    from core import month_activity

    root, _, client = workspace
    # This case simulates activity belonging to a corrected source month;
    # scheduled service releases are covered separately and do not prove a source.
    monkeypatch.setattr(month_activity, "has_source_activity", lambda root, month, *, queries: True)
    url = f"/api/sources/{MONTH}"
    assert client.get(url).json["completeness"]["can_close"]

    corrections.atomic_json(source_extract.attempt_path(root, MONTH), {"sources": {}, "blockers": []})
    incomplete = client.get(url).json["completeness"]
    assert not incomplete["can_close"]
    assert incomplete["blockers"][0]["code"] == "source_extraction_required"

    corrections.atomic_json(source_extract.index_path(root, MONTH),
                            {"version": 1, "month": MONTH, "sources": {}})
    incomplete = client.get(url).json["completeness"]
    assert not incomplete["can_review"] and not incomplete["can_close"]
    assert incomplete["blockers"][0]["code"] == "source_publication_incomplete"


def test_csv_alias_requires_proven_ownership_and_never_combines_two_originals(workspace):
    root, folder, client = workspace
    setup.save(root, [{"channel": "wise"}, {"channel": "boc", "tail": "0000"}])
    (folder / "boc-2026-08.pdf").write_bytes(b"synthetic listing-only document")
    alias = "boc-2026-08.csv"
    statement(folder / alias, "5.25", account="Assets:CN:BOC:0000")

    directory = client.get(f"/api/sources/{MONTH}").json
    source, = [row for row in directory["sources"] if alias in row["files"]]
    assert source["channel_id"] == "boc" and source["selectable"]
    assert source["files"] == [alias]
    unproven, = [r for r in directory["sources"] if "boc-2026-08.pdf" in r["files"]]
    assert not unproven["selectable"] and unproven["disabled_reason"]
    assert any(row["code"] == "statement_owner" for row in directory["completeness"]["blockers"])


def test_partial_worker_retains_wechat_and_its_confirmation(workspace):
    root, folder, client = workspace
    # The invalid credential is explicitly selected later and cannot trigger an HTTP call.
    credential = folder / "transferwise.yaml"
    credential.write_text("{}\n", encoding="utf-8")
    wechat = folder / "wechat-main-2026-08.csv"
    wechat_statement(wechat, "11.00")
    initial = client.get(f"/api/sources/{MONTH}").json
    rows = {row["channel_id"]: row for row in initial["sources"]}
    assert rows["wise"]["selectable"]
    first = wait(client, launch(client))
    assert first["exit_code"] == 0, first
    queue_path = root / "review" / f"{MONTH}.yaml"
    before = yaml.safe_load(queue_path.read_text(encoding="utf-8"))
    item, = before["items"]
    queue_payload = client.get(f"/api/queue/{MONTH}").json
    edit = client.patch(f"/api/queue/{MONTH}", json={"rev": queue_payload["rev"],
                         "decisions": {item["id"]: {"account": "Expenses:Food"}}})
    assert edit.status_code == 200, edit.json
    source_before = source_extract.read_index(root, MONTH)["sources"][rows["wechat"]["id"]]

    statement(folder / "boc-2026-08.csv", "4.25")
    snapshot = client.get(f"/api/sources/{MONTH}").json
    boc, = [row["id"] for row in snapshot["sources"] if row["channel_id"] == "boc"]
    result = wait(client, launch(client, ids=[boc, rows["wise"]["id"]], revision=snapshot["revision"]))
    assert result["exit_code"] == 0, result
    assert result["extract_outcome"] == "partial"
    results = {row["source_id"]: row for row in result["source_results"]}
    assert results[rows["wechat"]["id"]]["retained_previous"]
    assert results[rows["wise"]["id"]]["outcome"] == "failed"
    assert results[boc]["published"]
    after = yaml.safe_load(queue_path.read_text(encoding="utf-8"))
    assert [(row["id"], row["decision"]["account"]) for row in after["items"]] == [(item["id"], "Expenses:Food")]
    assert source_extract.read_index(root, MONTH)["sources"][rows["wechat"]["id"]] == source_before
    assert client.get(f"/api/months/{MONTH}").json["source_completeness"]["can_apply"]
    assert client.post("/api/runs", json={"month": MONTH, "stage": "book"}).status_code == 409
    assert client.post("/api/runs", json={"month": MONTH, "stage": "close"}).status_code == 409

    # No successful selected source means a nonzero result and intact aggregate.
    aggregate = root / "ledger" / f"extracted-{MONTH}.bean"
    previous_bytes = aggregate.read_bytes(), queue_path.read_bytes()
    snapshot = client.get(f"/api/sources/{MONTH}").json
    failure = wait(client, launch(client, ids=[rows["wise"]["id"]], revision=snapshot["revision"]))
    assert failure["exit_code"] != 0 and failure["extract_outcome"] == "failed"
    assert (aggregate.read_bytes(), queue_path.read_bytes()) == previous_bytes


def test_coverage_is_read_only_but_replaced_adopted_input_still_blocks(workspace):
    root, folder, client = workspace
    path = folder / "boc-2026-08.csv"
    statement(path, "3.00")
    assert wait(client, launch(client))["exit_code"] == 0
    snapshot = client.get(f"/api/sources/{MONTH}").json
    boc, = [row["id"] for row in snapshot["sources"] if row["channel_id"] == "boc"]
    notice, = [row for row in snapshot["completeness"]["advisories"] if row["source_id"] == boc]
    assert notice["code"] == "source_coverage_unverified"
    assert snapshot["completeness"]["can_close"]
    url = f"/api/sources/{MONTH}/coverage"
    claim = {"source_id": boc, "revision": snapshot["revision"], "from": "2026-08-01", "to": "2026-08-31"}
    epoch = root / correction_guard.EPOCH
    before_epoch = epoch.read_bytes()
    index = source_extract.index_path(root, MONTH)
    before_index = index.read_bytes()
    accepted = client.post(url, json=claim)
    assert accepted.status_code == 410, accepted.get_json()
    assert accepted.get_json()["code"] == "coverage_declaration_retired"
    assert epoch.read_bytes() == before_epoch and index.read_bytes() == before_index
    assert not (root / source_extract.PUBLICATION).exists()
    statement(path, "4.00")
    changed = client.get(f"/api/sources/{MONTH}").json
    assert any(b["source_id"] == boc and b["code"] == "source_stale" for b in changed["completeness"]["blockers"])
    assert changed["completeness"]["can_apply"]


def test_publication_recovers_only_verified_targets(tmp_path, monkeypatch):
    review = tmp_path / f"review/{MONTH}.yaml"
    review.parent.mkdir()
    review.write_bytes(b"old review")
    aggregate = tmp_path / f"ledger/extracted-{MONTH}.bean"
    marker = tmp_path / source_extract.PUBLICATION
    from core import source_publication
    real_atomic = source_publication._replace_bytes

    def interrupted(path, blob):
        if path == review:
            raise OSError("simulated power loss")
        real_atomic(path, blob)

    monkeypatch.setattr(source_publication, "_replace_bytes", interrupted)
    with pytest.raises(OSError):
        source_extract.publish(tmp_path, {aggregate.relative_to(tmp_path).as_posix(): b"new ledger",
                                         review.relative_to(tmp_path).as_posix(): b"new review"})
    assert aggregate.read_bytes() == b"new ledger"
    assert review.read_bytes() == b"old review" and marker.is_file()
    with pytest.raises(corrections.CorrectionError) as blocked:
        correction_guard.require(tmp_path)
    assert blocked.value.status == 503
    monkeypatch.setattr(source_publication, "_replace_bytes", real_atomic)
    review.write_bytes(b"outside write")
    with pytest.raises(corrections.CorrectionError):
        source_extract.recover(tmp_path)
    assert marker.is_file() and review.read_bytes() == b"outside write"
    review.write_bytes(b"old review")
    assert source_extract.recover(tmp_path)
    assert not source_extract.recover(tmp_path)
    assert review.read_bytes() == b"new review"


@pytest.mark.parametrize("stage, exit_code", [("extract", 0), ("all", -1)])
def test_terminal_extraction_can_be_read_after_service_restart(tmp_path, stage, exit_code):
    run_id = f"{MONTH}-{stage}-123"
    corrections.atomic_json(runs.meta_path(tmp_path, run_id), {
        "run_id": run_id, "month": MONTH, "stage": stage, "running": True,
        "cmd": ["close_month.py", MONTH, stage, "--sources-json", "{}"],
    })
    corrections.atomic_json(source_extract.result_path(tmp_path, run_id),
                            {"extract_outcome": "partial", "source_results": [{"outcome": "success"}]})
    result = runs.read_meta(tmp_path, run_id)
    assert result["exit_code"] == exit_code and not result["running"]
    assert result["extract_outcome"] == "partial"
    assert runs.tail(tmp_path, run_id)["source_results"] == [{"outcome": "success"}]


def test_legacy_online_section_is_retained_without_request_and_keeps_old_version(workspace):
    from core.journal.core import data
    from core.journal.parser import parser
    from core import extract_versions, month_state

    root, folder, client = workspace
    ledger = root / "ledger"
    ledger.mkdir()
    extracted = ledger / f"extracted-{MONTH}.bean"
    old = ('**** transferwise.yaml\n\n'
           '2026-08-04 * "Synthetic old online transaction"\n'
           '  Assets:CN:BOC      -7 CNY\n'
           '  Expenses:Food       7 CNY\n\n')
    current = extract_versions.current_versions()
    older = current["wise"] - 1
    manifest = extract_versions.manifest({"transferwise.yaml": "wise"}, {}, {**current, "wise": older})
    extracted.write_text(old + month_state.format_extract_trailer({}, "old-aggregate")
                         + extract_versions.format_manifest(manifest), encoding="utf-8")
    (folder / "transferwise.yaml").write_text("{}\n", encoding="utf-8")
    wechat_statement(folder / "wechat-main-2026-08.csv", "12.00")

    before = client.get(f"/api/sources/{MONTH}").json
    old_online = next(row for row in before["sources"] if row["channel_id"] == "wise")
    assert old_online["last_success"]["published"]
    result = wait(client, launch(client))
    assert result["exit_code"] == 0, result
    assert any(row["source_id"] == old_online["id"] and row["outcome"] == "not_selected"
               and row["retained_previous"] for row in result["source_results"])
    entries, errors, _ = parser.parse_file(str(extracted))
    assert not errors
    assert sum(isinstance(e, data.Transaction) for e in entries) == 2
    assert extract_versions.read_manifest(extracted)["versions"]["wise"] == older
    assert not client.get(f"/api/sources/{MONTH}").json["completeness"]["can_apply"]


def test_failed_first_scoped_retry_preserves_legacy_review_but_blocks_close(workspace):
    from core import extract_versions, month_state

    root, folder, client = workspace
    ledger = root / "ledger"
    ledger.mkdir()
    aggregate = ledger / f"extracted-{MONTH}.bean"
    manifest = extract_versions.manifest({"transferwise.yaml": "wise"}, {})
    aggregate.write_text(
        '**** transferwise.yaml\n\n'
        '2026-08-04 * "Synthetic old payment"\n'
        '  Assets:CN:BOC      -7 CNY\n'
        '  Expenses:Food       7 CNY\n\n'
        + month_state.format_extract_trailer({}, "old-aggregate")
        + extract_versions.format_manifest(manifest), encoding="utf-8",
    )
    (folder / "transferwise.yaml").write_text("{}\n", encoding="utf-8")
    original = aggregate.read_bytes()
    url = f"/api/sources/{MONTH}"
    before = client.get(url).json
    assert before["completeness"]["can_close"]
    wise = next(row for row in before["sources"] if row["channel_id"] == "wise")

    failed = wait(client, launch(client, ids=[wise["id"]], revision=before["revision"]))
    assert failed["exit_code"] != 0 and failed["extract_outcome"] == "failed"
    assert aggregate.read_bytes() == original and source_extract.read_index(root, MONTH) is None
    assert not extract_versions.check(root, MONTH, for_write=True)["flag"]
    assert not month_state.month_state(root, MONTH, queries=queries)["stale"]["extract"]["flag"]
    after = client.get(url).json["completeness"]
    assert after["can_review"] and after["can_apply"] and not after["can_close"]
    blocker, = after["blockers"]
    assert (blocker["code"], blocker["source_id"], blocker["stages"]) == ("source_attempt_failed", wise["id"], ["close"])
    assert client.get(f"/api/months/{MONTH}").json["source_completeness"] == after
    assert client.get(f"/api/queue/{MONTH}").status_code == 200
    refused = client.post("/api/runs", json={"month": MONTH, "stage": "close"})
    assert refused.status_code == 409 and refused.json["code"] == "source_attempt_failed"


def test_bad_wise_csv_does_not_hide_legacy_month_or_stop_local_worker(workspace):
    from io import BytesIO
    from core import extract_versions, month_state

    root, folder, client = workspace
    previous = "2026-07"
    ledger = root / "ledger"
    ledger.mkdir()
    aggregate = ledger / f"extracted-{previous}.bean"
    aggregate.write_text(
        '**** transferwise.yaml\n\n'
        '2026-07-04 * "Synthetic old payment"\n'
        '  Assets:CN:BOC      -7 CNY\n'
        '  Expenses:Food       7 CNY\n\n'
        + month_state.format_extract_trailer(month_state.input_snapshot(root, previous), "old")
        + extract_versions.format_manifest(extract_versions.manifest({"transferwise.yaml": "wise"}, {})),
        encoding="utf-8",
    )
    old_revision = month_state.review_input_snapshot(root, previous)
    bad = b"ID,Source amount\nCARD_TRANSACTION-bad,1\n"
    uploaded = client.post(f"/api/uploads/{MONTH}", data={
        "channel": "wise_funding_csv", "file": (BytesIO(bad), "unsupported-columns.csv"),
    })
    assert uploaded.status_code == 201, uploaded.json
    for url in (f"/api/months/{previous}", "/api/months", f"/api/sources/{MONTH}",
                f"/api/source-review/{previous}"):
        response = client.get(url)
        assert response.status_code == 200, (url, response.json)
    assert month_state.review_input_snapshot(root, previous) == old_revision
    assert not client.get(f"/api/months/{previous}").json["stale"]["extract"]["flag"]

    wechat_statement(folder / "wechat-main-2026-08.csv", "11.00")
    directory = client.get(f"/api/sources/{MONTH}").json
    wechat = next(row for row in directory["sources"] if row["channel_id"] == "wechat")
    result = wait(client, launch(client, ids=[wechat["id"]], revision=directory["revision"]))
    assert result["exit_code"] == 0 and result["extract_outcome"] == "complete", result
    assert any(row["source_id"] == wechat["id"] and row["published"] for row in result["source_results"])
    assert all(row["outcome"] == "not_selected" for row in result["source_results"] if row["source_id"] != wechat["id"])


def test_bank_late_rebuilds_the_wallet_from_raw_cache_without_duplicate_cash(tmp_path, monkeypatch):
    from core.journal.core import data
    from core.journal.parser import parser, printer
    from functools import partial
    from core.application.source_history import alipayhk_dependencies as _alipayhk_dependencies
    from core.composition.source_reads import files as source_reads
    alipayhk_dependencies = partial(_alipayhk_dependencies, source_reads=source_reads)
    from importers.scoped import combine
    from test_alipayhk_reconcile import ACCOUNT, CONFIG, tx

    output = tmp_path / "extracted.bean"
    report = tmp_path / "alipayhk.json"
    reports = {"LEDGER_ALIPAYHK_REPORT": report}
    spec = {"month": MONTH, "work": str(tmp_path / "work"), "output": str(output)}

    def group(cid, txn):
        return dict(channel=cid, name=f"{cid}-{MONTH}.pdf", account=ACCOUNT, version=1,
                    entries=[printer.format_entry(txn)], lines=[8], evidence=[])

    wallet = group("alipayhk", tx("2026-08-29", "-37.50", wallet=True, serial="SYNTHETIC-WALLET"))
    bank = group("za", tx("2026-08-29", "-37.50", serial="SYNTHETIC-BANK"))
    combine({**spec, "groups": [wallet]}, CONFIG, tmp_path, reports, history_dependencies=alipayhk_dependencies)
    pending, errors, _ = parser.parse_file(str(output))
    assert not errors and not any(isinstance(row, data.Transaction) for row in pending)
    assert corrections.read_json(report)["code"] == "bank_source_missing"

    combine({**spec, "groups": [wallet, bank]}, CONFIG, tmp_path, reports, history_dependencies=alipayhk_dependencies)
    linked, errors, _ = parser.parse_file(str(output))
    assert not errors
    txn, = [row for row in linked if isinstance(row, data.Transaction)]
    assert str(txn.postings[0].units) == "-37.50 HKD"
    assert txn.meta["serial"] == "SYNTHETIC-BANK"
    assert txn.meta["alipayhk_serial"] == "SYNTHETIC-WALLET"


def test_two_wallets_can_be_retried_or_removed_independently(workspace):
    from core.journal.core import data
    from core.journal.parser import parser

    root, folder, client = workspace
    main = folder / "wechat-main-2026-08.csv"
    alternate = folder / "wechat-alt-2026-08.csv"
    wechat_statement(main, "11.00")
    wechat_statement(alternate, "12.00")
    aggregate = root / "ledger" / f"extracted-{MONTH}.bean"

    def sources():
        payload = client.get(f"/api/sources/{MONTH}").json
        return payload, {name: next(row for row in payload["sources"] if name in row["files"])
                         for name in (main.name, alternate.name) if (folder / name).exists()}

    def cash():
        entries, errors, _ = parser.parse_file(str(aggregate))
        assert not errors
        return sorted(str(row.postings[0].units) for row in entries if isinstance(row, data.Transaction))

    before, rows = sources()
    assert rows[main.name]["id"] != rows[alternate.name]["id"]
    assert wait(client, launch(client, ids=[rows[main.name]["id"]], revision=before["revision"]))["exit_code"] == 0
    assert cash() == ["-11.00 CNY"]
    snapshot, _ = sources()
    assert wait(client, launch(client, ids=[rows[alternate.name]["id"]], revision=snapshot["revision"]))["exit_code"] == 0
    assert cash() == ["-11.00 CNY", "-12.00 CNY"]
    snapshot, _ = sources()
    assert wait(client, launch(client, ids=[rows[alternate.name]["id"]], revision=snapshot["revision"]))["exit_code"] == 0
    assert cash() == ["-11.00 CNY", "-12.00 CNY"]
    main.unlink()
    snapshot, _ = sources()
    removed = next(row for row in snapshot["sources"] if row["id"] == rows[main.name]["id"])
    assert removed["status"] == "stale" and removed["selectable"] and not removed["files"]
    assert removed["id"] in snapshot["default_source_ids"]
    assert wait(client, launch(client, ids=[removed["id"]], revision=snapshot["revision"]))["exit_code"] == 0
    assert cash() == ["-12.00 CNY"]


def test_candidate_copies_allowed_originals_and_archive_bytes(workspace, tmp_path):
    from core import candidate_book

    root, folder, _ = workspace
    original = folder / "candidate-synthetic.csv"
    original.write_bytes(b"synthetic approved input\r\n")
    historical = root / "archives" / "2026-07" / "v1" / "outputs" / "summary.json"
    historical.parent.mkdir(parents=True)
    historical.write_bytes(b'{"synthetic":true}\n')
    legacy = folder / "transferwise.yaml"
    legacy.write_bytes(b"synthetic never copied")
    candidate = tmp_path / "candidate"
    candidate_book.copy_inputs(root, candidate)
    for allowed in (root / "main.bean", original, historical):
        assert (candidate / allowed.relative_to(root)).read_bytes() == allowed.read_bytes()
    assert not (candidate / legacy.relative_to(root)).exists()


@pytest.mark.parametrize("alias_kind", ["legacy", "stored", "outside", "unlisted"])
def test_candidate_rejects_disguised_sources_before_copying(workspace, tmp_path, alias_kind):
    import os

    from core import candidate_book
    from core.contracts.errors import CorrectionError

    if os.name == "nt":
        pytest.skip("file symlink creation needs the host's Windows privilege")
    root, folder, _ = workspace
    review = root / "review" / "candidate-synthetic.yaml"
    review.parent.mkdir(exist_ok=True)
    if alias_kind == "legacy":
        protected = folder / "transferwise.yaml"
        alias = folder / "candidate-synthetic.csv"
    elif alias_kind == "stored":
        protected = root / "config" / "secrets" / "transferwise.yaml"
        alias = review
    elif alias_kind == "outside":
        protected = tmp_path / "external-synthetic.csv"
        alias = folder / "candidate-synthetic.csv"
    else:
        protected = root / "private-synthetic.txt"
        alias = review
    protected.parent.mkdir(parents=True, exist_ok=True)
    protected.write_bytes(b"synthetic excluded contents")
    alias.symlink_to(protected)
    candidate = tmp_path / "candidate"
    with pytest.raises(CorrectionError) as raised:
        candidate_book.copy_inputs(root, candidate)
    assert raised.value.code == "source_path_invalid"
    assert not candidate.exists()
    assert protected.read_bytes() == b"synthetic excluded contents"


def test_candidate_never_reads_an_include_aliased_to_legacy_credentials(workspace, tmp_path, monkeypatch):
    import os

    from core import candidate_book
    from core.adapters.ledger_files import _archive_reader
    from core.contracts.archive_paths import ArchiveError

    if os.name == "nt":
        pytest.skip("file symlink creation needs the host's Windows privilege")
    root, folder, _ = workspace
    credential = folder / "transferwise.yaml"
    credential.write_bytes(b"synthetic contents must never be read")
    alias = root / "candidate-include.bean"
    alias.symlink_to(credential)
    with (root / "main.bean").open("a") as main:
        main.write('\ninclude "candidate-include.bean"\n')
    read_blob = _archive_reader.storage.read_blob

    def no_credential_reads(ref):
        assert Path(ref.physical_path) != credential, "candidate attempted a credential read"
        return read_blob(ref)

    monkeypatch.setattr(_archive_reader.storage, "read_blob", no_credential_reads)
    candidate = tmp_path / "candidate"
    with pytest.raises(ArchiveError, match="不能读取来源凭据"):
        candidate_book.copy_inputs(root, candidate)
    assert not candidate.exists()


def test_candidate_rechecks_include_binding_before_reading(workspace, tmp_path, monkeypatch):
    import os

    from core import candidate_book
    from core.adapters import beancount_read
    from core.contracts.storage_values import ReadChangedError

    if os.name == "nt":
        pytest.skip("file symlink creation needs the host's Windows privilege")
    root, folder, _ = workspace
    allowed = root / "allowed.bean"
    allowed.write_bytes(b"; synthetic include\n")
    alias = root / "candidate-include.bean"
    alias.symlink_to(allowed)
    credential = folder / "transferwise.yaml"
    credential.write_bytes(b"synthetic contents must never be read")
    with (root / "main.bean").open("a") as main:
        main.write('\ninclude "candidate-include.bean"\n')
    actual_ref = beancount_read.file_ref

    def replace_includer(path, **values):
        if Path(path) == alias:
            alias.unlink()
            alias.symlink_to(credential)
        return actual_ref(path, **values)

    monkeypatch.setattr(beancount_read, "file_ref", replace_includer)
    candidate = tmp_path / "candidate"
    with pytest.raises(ReadChangedError, match="归档输入位置在核实期间变化"):
        candidate_book.copy_inputs(root, candidate)
    assert not candidate.exists()


def test_candidate_keeps_a_valid_relative_include_alias(workspace, tmp_path):
    import os

    from core import candidate_book

    if os.name == "nt":
        pytest.skip("file symlink creation needs the host's Windows privilege")
    root, _, _ = workspace
    allowed = root / "allowed-native-input.txt"
    allowed.write_bytes(b"; valid synthetic Beancount bytes\n")
    alias = root / "candidate-include.bean"
    alias.symlink_to(allowed)
    with (root / "main.bean").open("a") as main:
        main.write('\ninclude "candidate-include.bean"\n')

    candidate = tmp_path / "candidate"
    candidate_book.copy_inputs(root, candidate)
    materialized = candidate / alias.name
    assert materialized.read_bytes() == allowed.read_bytes()
    assert not materialized.is_symlink()


def test_source_staging_is_distinct_from_publication_and_rejects_foreign_artifacts(workspace, tmp_path):
    import os

    from core.adapters.source_candidate_files import StagedSourceFiles
    from core.contracts.errors import CorrectionError

    root, _, _ = workspace
    filename = f"extracted-{MONTH}.bean"
    internal_work = root / "misplaced-candidate"
    with pytest.raises(CorrectionError, match="候选输出位置"):
        StagedSourceFiles.stage(root, MONTH, internal_work, internal_work / filename)
    assert not internal_work.exists()

    work = tmp_path / "separate-work"
    work.mkdir()
    output = work / filename
    output.write_bytes(b"; dedicated synthetic candidate\n")
    files = StagedSourceFiles.stage(root, MONTH, work, output)
    assert files.publication_bytes(scoped=False)[f"ledger/{filename}"] == output.read_bytes()
    assert not (root / "ledger" / filename).exists()
    index = {"version": 1, "month": MONTH, "sources": {}}
    files.save_index(index)
    assert index["aggregate"]
    assert files.publication_bytes(scoped=True)[f"ledger/source-extraction/{MONTH}.json"]
    assert not (root / "ledger" / "source-extraction" / f"{MONTH}.json").exists()

    if os.name != "nt":
        foreign = tmp_path / "foreign-synthetic.yaml"
        foreign.write_text("synthetic outside candidate")
        masquerading = files.root / "review" / f"{MONTH}-matching.yaml"
        masquerading.parent.mkdir(exist_ok=True)
        masquerading.symlink_to(foreign)
        with pytest.raises(CorrectionError, match="候选发布文件位置"):
            files.publication_bytes(scoped=False)
