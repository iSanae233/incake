"""Bank-confirmed Wise funding retains both statement records and posts only once."""
from decimal import Decimal

from core.journal.parser import parser, printer
import pytest

from core.application import extraction_versions
from core.contracts import queue_identity
from core.contracts.identity import QueueItemKey, SourceRecordKey
from core.contracts.source_bindings import revision, transaction_revision
from core.wise_review_identity import same_topup_review_basis, topup_metadata_upgrade
from core.wise_topup_transfers import pairs_with_receipts
from importers.za import WISE_LOCAL_TRANSFER
from test_pm111_reciprocal_transfers import MONTH, OUT, DEST, seed, confirm, generate, movements, close_month

BANK_FILE = "za-2026-08.pdf"
WALLET_FILE = "statement_3_EUR_2026-08-01_2026-08-31.csv"


def statements():
    bank = f'''2026-08-15 * "Synthetic debit"
  payment_method: "ZA Bank"
  za_transfer_payee: "Wise Payments Limited"
  {OUT} -31.42 EUR
  Expenses:Uncategorized
'''
    wallet = f'''2026-08-16 * "Synthetic receipt" #confirmation-needed
  payment_method: "Wise"
  wise_statement_ref: "TRANSFER-example"
  wise_funding_event: "topup"
  {DEST} 31.42 EUR
  Income:Uncategorized -31.42 EUR
'''
    return bank, wallet


@pytest.mark.parametrize("saved", [False, True])
def test_standard_review_and_repeated_booking(tmp_path, monkeypatch, saved):
    client, path = seed(tmp_path, monkeypatch, "31.42")
    bank, wallet = statements()
    version = extraction_versions.format_manifest(
        extraction_versions.manifest({BANK_FILE: "za", WALLET_FILE: "wise"}, {}))
    def capture(files):
        path.write_text("\n".join(f"**** {name}\n\n{text}" for name, text in files) + version)
        generate(path)
    if saved:
        capture([(WALLET_FILE, wallet.replace('  wise_funding_event: "topup"\n', ''))])
        old = confirm(client, {"Synthetic receipt": {"transfer_account": OUT, "note": "verified"}})
    capture([(BANK_FILE, bank), (WALLET_FILE, wallet)])
    groups = client.get(f"/api/queue/{MONTH}").get_json()["groups"]
    primary = next(row for row in groups if row["rows"][0]["narration"] == "Synthetic receipt")
    bank_group = next(row for row in groups if row["rows"][0]["narration"] == "Synthetic debit")
    assert bank_group["covered_by"]["group_id"] == primary["id"]
    assert bank_group["resolved"] and primary["resolved"]
    assert primary["transfer_evidence"]["state"] == "paired"
    assert sorted(primary["merge"]["sources"]) == sorted([BANK_FILE, WALLET_FILE])
    if saved:
        assert primary["id"] == old["Synthetic receipt"]["id"]
        assert primary["decision"]["note"] == "verified"
    else:
        assert not primary["decision"].get("transfer_account")
    close_month.stage_apply(MONTH)
    month = tmp_path / "ledger/2026/08.bean"
    first = month.read_bytes()
    close_month.stage_apply(MONTH)
    assert month.read_bytes() == first
    txn, = movements(tmp_path)
    assert txn.meta["wise_topup_pair"] and txn.meta["merged_round"] == "transfer"
    assert [(p.account, p.units.number) for p in txn.postings] == [(DEST, Decimal("31.42")), (OUT, Decimal("-31.42"))]


def test_ambiguous_duplicate_and_other_receipts_are_not_claimed():
    bank, wallet = (parser.parse_string(t)[0][0] for t in statements())
    def matches(banks, wallets, choices=None):
        pairs = [(BANK_FILE, t) for t in banks] + [(WALLET_FILE, t) for t in wallets]
        return pairs_with_receipts(pairs, queue_identity.txn_ids([t for _, t in pairs]), choices or {}, set())
    assert len(matches([bank], [wallet])) == 2
    assert not matches([bank,bank], [wallet])
    assert not matches([bank], [wallet,wallet])
    assert not matches([], [wallet])
    assert not matches([bank], [])
    assert not matches([bank], [wallet._replace(meta={"payment_method":"Wise"})])
    assert not matches([bank._replace(meta={"payment_method":"ZA Bank"})], [wallet])
    assert not matches([bank], [wallet], {queue_identity.txn_id(wallet):{"account":"Income:Salary"}})
    assert not matches([bank], [wallet], {queue_identity.txn_id(wallet):{"transfer_account":"Assets:Other"}})
    assert not matches([bank], [wallet._replace(meta={**wallet.meta,"merged_round":"transfer"})])


def test_topup_marker_only_is_compatible_with_previous_identity():
    wallet = parser.parse_string(statements()[1])[0][0]
    text = printer.format_entry(wallet)
    old = wallet._replace(meta={k:v for k,v in wallet.meta.items() if k != "wise_funding_event"})
    old_revision = transaction_revision(old)
    before = SourceRecordKey("r", "wise", old_revision)
    new, = topup_metadata_upgrade([{"channel":"wise", "entries":[text]}], [before])
    assert new.record_id == before.record_id and new.content_revision == revision(text)
    key = QueueItemKey("q", ("r",), "v1", old_revision)
    assert same_topup_review_basis(key, key, wallet)
    assert not same_topup_review_basis(key, key, wallet._replace(payee="changed"))


@pytest.mark.parametrize(("detail","expected"), [
    ("Local transfer 本地轉賬 Wise Payments Limited 123****456", True),
    ("Local transfer 本地轉賬 Wise Payments Limited North America 123****456", False),
    ("Card purchase Wise Payments Limited 123****456", False),
    ("Local transfer 本地轉賬 Wise Payments Limited", False),
])
def test_bank_payee_uses_transfer_channel_legal_name_and_masked_account(detail, expected):
    assert bool(WISE_LOCAL_TRANSFER.fullmatch(detail)) == expected


@pytest.mark.parametrize("fault", ["", "line", "reordered", "unmarked", "account", "other_version"])
def test_za_upgrade_proves_old_duplicate_slots_in_order(fault):
    from core.source_identity_index import _za_inserted_remittances
    bank, _ = statements()
    old = dict(channel="za", version=5, account=OUT, entries=["same", "same", "different"],
               lines=[13, 26, 37], native_proofs=[None] * 3, identity_records=["first", "second", "third"])
    fresh = dict(channel="za", version=6, account=OUT, entries=["same", bank, "same", "different"],
                 lines=[13, 16, 26, 37], native_proofs=[None] * 4)
    if fault == "line":
        fresh["lines"][2] = 13
    elif fault == "reordered":
        fresh["lines"][0], fresh["lines"][2] = fresh["lines"][2], fresh["lines"][0]
    elif fault == "unmarked":
        fresh["entries"][1] = "extra"
    elif fault == "account":
        fresh["account"] = DEST
    elif fault == "other_version":
        old["version"] = 4
    expected = None if fault else {0:"first", 2:"second", 3:"third"}
    assert _za_inserted_remittances(fresh, old) == expected


def test_bank_receipt_joins_the_existing_wise_voucher_identity(tmp_path):
    import json
    from core import source_identity_index, voucher_identity
    from core.contracts.month_files import AUTO_MARK_IN, AUTO_MARK_OUT
    from core.source_membership import attach, without_members

    path = tmp_path / "08.bean"
    bank, wallet = (parser.parse_string(t)[0][0] for t in statements())
    bank_key = SourceRecordKey("bank-row", "bank", transaction_revision(bank))
    wallet_key = SourceRecordKey("wallet-row", "wallet", transaction_revision(wallet))
    qid = QueueItemKey("wallet-item", ("wallet-row",), "source-members-v1", transaction_revision(wallet))

    def receipt(txn, records, previous):
        source_index = {"version":2, "identity_manifest":source_identity_index.manifest(records, [qid], "sha256:batch"),
                        "sources":{"bank":{"descriptor":{"channel_id":"za"}}, "wallet":{"descriptor":{"channel_id":"wise"}}}}
        text = printer.format_entry(without_members(txn)).rstrip()
        path.write_text(AUTO_MARK_IN.format(month=MONTH) + "\n\n" + text + "\n\n" + AUTO_MARK_OUT.format(month=MONTH) + "\n")
        entries, errors, _ = parser.parse_file(str(path))
        assert not errors
        block = voucher_identity.build_comment(path, MONTH, [txn], [text], [text], entries, source_index, previous)
        return json.loads(block.removeprefix(voucher_identity.PREFIX))

    before = receipt(attach(wallet, ["wallet-row"]), [wallet_key], None)
    paired = wallet._replace(meta={**wallet.meta, "merged_round":"transfer", "wise_topup_pair":True},
                             postings=[wallet.postings[0],wallet.postings[1]._replace(account=OUT)])
    both = attach(paired, ["bank-row","wallet-row"])
    after = receipt(both, [wallet_key,bank_key], before)
    old, new = before["postings"][0], after["postings"][0]
    assert old["voucher"]["voucher_id"] == new["voucher"]["voucher_id"]
    assert new["members"] == ["bank-row","wallet-row"]
    assert receipt(both, [wallet_key,bank_key], after) == after
