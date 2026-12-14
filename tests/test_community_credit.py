"""Synthetic credit-card statements and bank-side repayment decisions."""
from datetime import date

import pytest


from core import accounting_audit, community_statements, accounts_registry, uploads, source_extract, statement_models
from core.adapters.root_lock import locked_workspace
from core.composition.ledger_queries import queries
from core.domain.account_vocabulary import cn_map
from core.domain import cashflow, decision_rules
from core.journal import loader
from core.journal.core import data
from importers import community_csv
from scripts import close_month
from test_community_pipeline import BANK, MONTH, client_for
from test_pm111_reciprocal_transfers import confirm
from test_wallet_accounts import root as wallet_root
from community_fixtures import synthetic_institutions

pytestmark = pytest.mark.usefixtures("synthetic_institutions")


CARD = "Liabilities:Manual:Card"
CC = "csv_harbor_card"
DD = "csv_harbor_deposit"
REPAY = dict(repayment=dict(mode="principal", liability_account=CARD))
PAYMENT = dict(transfer_account=BANK)
REFUND = dict(refund=dict(account="Expenses:Food", note="Returned part of purchase"))


def scope(card, currency="CNY"):
    return dict(account_id="acct-0002" if card else "acct-0001", account=CARD if card else BANK,
                currency=currency, product="credit_card" if card else "deposit", provider=CC if card else DD,
                format_id="harbor-card" if card else "harbor-deposit")


def translate(binding, movements, closing=None):
    name = f"{binding['provider']}-{binding['account_id']}-{MONTH}.csv"
    rows = [dict(row=i, booking_date=f"{MONTH}-{day:02}", description=description, native_id="same-reference",
                 account_delta=str(amount)) for i, (day, description, amount) in enumerate(movements, 2)]
    summary = dict(closing=closing, complete=closing is not None, declared=[dict(row=1, end=MONTH+"-31")])
    config = {"_rules": [dict(account="Income:Other", keywords=["Refund", "Payment"],
                              priority=1, direction="in", effective_from=None)]}
    return name, community_csv._entries(name, binding, {"transactions": rows}, summary,
                                       binding["provider"], "Synthetic", config, MONTH)


def test_card_signs_are_already_normalized_and_credits_cannot_learn_income():
    _, entries = translate(scope(True), [(4, "Purchase", -100), (7, "Refund", 20),
                                         (11, "Payment", 80), (12, "Fee", -3), (13, "Interest", -2)], "-5")
    assert [txn.postings[0].units.number for txn in entries[:-1]] == [-100, 20, 80, -3, -2]
    assert all(txn.postings[1].account == "Expenses:Uncategorized" for txn in entries[:-1])
    assert entries[-1].amount.number == -5 and entries[-1].account == CARD
    for txn in entries[1:3]:
        with pytest.raises(decision_rules.DecisionError):
            decision_rules.validate({**decision_rules.item_of(txn), "decision": {"account": "Income:Other"}}, txn=txn)
    _, deposit = translate(scope(False), [(11, "Payment", 80)])
    assert deposit[0].postings[1].account == "Income:Other"
    with pytest.raises(ValueError):
        translate(dict(scope(True), account=BANK), [(1, "Payment", 80)])


def prepare(root, monkeypatch, cards, banks, *, reverse=False):
    client = client_for(root)
    with (root / "accounts.bean").open("a", encoding="utf-8") as stream:
        stream.write(f'''2026-01-01 open {CARD} CNY
  cn_l1: "其他应付款"
  cn_l2: "Synthetic card"
  account_product: "credit_card"
2026-01-01 open Expenses:Interest CNY
  cn_l1: "金融与投资费用"
  cn_l2: "Interest"
2026-01-01 open Income:Other CNY
  cn_l1: "其他收入"
  cn_l2: "Other"
''')
    with locked_workspace(root):
        rows = accounts_registry.ensure(root)
        accounts = {a: row for row in rows for a in row['beancount_accounts']}
        for a, provider in ((CARD, CC), (BANK, DD)):
            community_statements.attach(root, accounts[a], provider, MONTH, currency="CNY")
    path = root / "ledger" / f"extracted-{MONTH}.bean"
    groups = [(CC, accounts[CARD]["id"], cards), (DD, accounts[BANK]["id"], banks)]
    if reverse:
        groups.reverse()
    for provider, account_id, items in groups:
        raw = ("Date,Description,Amount\n" + "".join(f"{MONTH}-{day:02},{desc},{amount}.00\n"
                                                        for day, desc, amount in items)).encode()
        upload(root, provider, account_id, raw, "CNY")
    monkeypatch.setattr(close_month, "ROOT", root)
    close_month.stage_extract(MONTH)
    return client, path


def upload(root, provider, account_id, raw, currency):
    b, _, summary = community_statements.validate_upload(root, MONTH, provider, account_id, raw, currency=currency)
    token = community_statements.preview_token(root, MONTH, b, summary)
    return uploads.save(root, MONTH, provider, "sample.csv", raw, account_id=account_id,
                        currency=currency, preview_token=token)


def test_one_side_or_amount_alone_cannot_fold_a_card_receipt(tmp_path, monkeypatch):
    client, path = prepare(tmp_path, monkeypatch, [(24, "Payment", 80)], [(24, "Unrelated", -80)])
    view = confirm(client, {"Payment": PAYMENT})
    assert not view["Payment"]["resolved"]
    assert view["Payment"]["decision_issue"]["code"] == "card_payment_unconfirmed"
    assert len(close_month.merged_extracted(MONTH, path)) == 2
    view = confirm(client, {"Payment": None, "Unrelated": REPAY})
    assert not view["Unrelated"]["resolved"]
    assert len(close_month.merged_extracted(MONTH, path)) == 2


@pytest.mark.parametrize("reverse", [False, True])
def test_purchase_refund_and_payment_replay_once(tmp_path, monkeypatch, reverse):
    client, path = prepare(tmp_path, monkeypatch,
        [(4, "Purchase", -100), (9, "Refund", 20), (24, "Payment", 80)], [(24, "Debit", -80)], reverse=reverse)
    view = confirm(client, {"Purchase": {"account": "Expenses:Food"}, "Refund": REFUND,
                            "Debit": REPAY, "Payment": PAYMENT})
    assert all(v["resolved"] for v in view.values()), view
    assert view["Payment"]["transfer_evidence"]["state"] == "paired"
    for attempt in range(2):
        if attempt:
            directory = source_extract.sources(tmp_path, MONTH, queries=queries)
            selected = [s["id"] for s in directory["sources"] if s["channel_id"] == CC]
            close_month.stage_extract(MONTH, {"source_ids": selected,
                                              "revision": directory["revision"]})
        close_month.stage_apply(MONTH)
        entries, errors, _ = loader.load_file(tmp_path / "main.bean")
        assert not errors
        posted = [t for t in entries if isinstance(t, data.Transaction) and t.date.month == 8]
        assert len(posted) == 3
        payment, = [t for t in posted if t.meta.get("merged_round") == "transfer"]
        assert CC in payment.meta["merged_sources"] and DD in payment.meta["merged_sources"]
        assert [p.units.number for t in posted for p in t.postings if p.account == CARD] == [-100, 20, 80]
        assert sum(p.units.number for t in posted for p in t.postings if p.account == "Expenses:Food") == 80
        assert not any(p.account.startswith("Income:") for t in posted for p in t.postings)
        flows, opening, closing = cashflow.compute_cashflow(entries, date(2026, 8, 1), date(2026, 9, 1))
        assert closing["CNY"] - opening["CNY"] == -80 and flows["CNY"]["筹资活动"] == -80
        assert CARD not in cashflow.cash_accounts(entries)
        assert not accounting_audit.negative_days(entries, date(2026, 8, 31), pol={})
        income = statement_models.is_model(entries, cn_map(entries), date(2026, 8, 1),
                                           date(2026, 9, 1), ccys=["CNY"])
        assert income.expense_cny == 80 and income.income_cny == 0
        assert statement_models.bs_model(entries, cn_map(entries), date(2026, 9, 1),
                                         ccys=["CNY"]).liabs_cny == 0


def test_fees_interest_and_overpayment_keep_the_card_out_of_cash(tmp_path, monkeypatch):
    client, _ = prepare(tmp_path, monkeypatch, [(3, "Fee", -4), (5, "Interest", -1),
                                              (24, "Payment", 20)], [(24, "Debit", -20)])
    view = confirm(client, {"Fee": {"account": "Expenses:Interest"}, "Interest": {"account": "Expenses:Interest"},
                            "Debit": REPAY, "Payment": PAYMENT})
    assert all(v["resolved"] for v in view.values())
    close_month.stage_apply(MONTH)
    entries, errors, _ = loader.load_file(tmp_path / "main.bean")
    assert not errors
    totals = statement_models.bs_model(entries, cn_map(entries), date(2026, 9, 1), ccys=["CNY"])
    assert totals.liabs_cny == -15 and totals.assets_cny == 80 and totals.check_cny == 0
    flows, _, _ = cashflow.compute_cashflow(entries, date(2026, 8, 1), date(2026, 9, 1))
    assert sum(flows["CNY"].values()) == -20


def test_mixed_interest_compares_only_the_card_principal(tmp_path, monkeypatch):
    client, _ = prepare(tmp_path, monkeypatch, [(24, "Payment", 80)], [(24, "Debit", -82)])
    split = dict(repayment=dict(mode="mixed", liability_account=CARD, principal="80", interest="2",
                                interest_account="Expenses:Interest"))
    view = confirm(client, {"Payment": PAYMENT, "Debit": split})
    assert all(v["resolved"] for v in view.values())
    close_month.stage_apply(MONTH)
    entries, errors, _ = loader.load_file(tmp_path / "main.bean")
    assert not errors
    payment, = [t for t in entries if isinstance(t, data.Transaction) and t.date.month == 8]
    assert {p.account: p.units.number for p in payment.postings} == {CARD: 80, BANK: -82, "Expenses:Interest": 2}
    flows, _, _ = cashflow.compute_cashflow(entries, date(2026, 8, 1), date(2026, 9, 1))
    assert flows["CNY"] == {"筹资活动": -80, "经营活动": -2}


def test_competing_claims_require_unique_ledger_bound_receipts(tmp_path, monkeypatch):
    client, _ = prepare(tmp_path, monkeypatch, [(24, "First", 20), (24, "Second", 20)],
                        [(24, "Left", -20), (24, "Right", -20)])
    view = confirm(client, {"First": PAYMENT, "Second": PAYMENT, "Left": REPAY, "Right": REPAY})
    assert not any(v["resolved"] for v in view.values())
    options = view["Left"]["transfer_evidence"]["candidates"]
    assert {row["row"] for row in options} == {2, 3}
    def choose(token):
        return {"repayment": {**REPAY["repayment"], "card_entry_id": token}}
    first, second = [choose(row["id"]) for row in options]
    url = f"/api/queue/{MONTH}"
    document = client.get(url).json
    for a, b in [(first, first), (first, choose("0"*64))]:
        response = client.patch(url, json={"rev": document["rev"], "decisions": {
            view["Left"]["id"]: a, view["Right"]["id"]: b}})
        assert response.status_code == 400, response.json
        assert client.get(url).json["rev"] == document["rev"]
    chosen = confirm(client, {"Left": first})
    assert all(v["resolved"] for v in chosen.values())
    close_month.stage_apply(MONTH)
    entries, errors, _ = loader.load_file(tmp_path / "main.bean")
    assert not errors
    assert len([t for t in entries if isinstance(t, data.Transaction) and t.date.month == 8]) == 2


def test_partial_wallet_credit_statement_needs_explicit_receipt_and_posts_one_leg(wallet_root):
    from core import booking, wallet_accounts, wallet_funding
    from core.application.channel_catalogue import by_id
    from core.domain.payment_reconciliation import build
    from importers import wallet_instances as wi
    from test_wallet_instance_importers import create, event, cfg
    from test_multi_funding import configure

    root = wallet_root
    (root / "config/policy.yaml").write_text("currencies: [CNY, HKD, USD]\n")
    booking.save_accounts(root, [dict(account=CARD, date="2026-01-01", currencies=["HKD", "USD"],
        cn_l1="其他应付款", cn_l2="Card", account_product="credit_card", note="")], queries=queries)
    with locked_workspace(root):
        owner, = [row for row in accounts_registry.ensure(root) if row["beancount_accounts"] == [CARD]]
        community_statements.attach(root, owner, CC, MONTH, currency="HKD")
    selection, = wallet_accounts.funding_choices(root)
    assert selection["sub_accounts"][0]["currencies"] == ["HKD"]
    wallet = create(root, "alipayhk")["account_id"]
    configure(root, wallet, [CARD])
    raw = b"Date,Description,Amount\n2026-08-05,AlipayHK*Synthetic Shop,-3.00\n"
    receipt = upload(root, CC, owner["id"], raw, "HKD")
    source = root / "imports" / MONTH / receipt["name"]
    entries = community_csv.Importer(root, MONTH, by_id(CC), cfg(root)).extract(source)
    def reconcile():
        claim = event(True, "-3", day="2026-08-05", source_id=wallet)
        return wi.reconcile_new_funding([("alipayhk", [claim]), (CC, entries)], cfg(root), MONTH, root)
    with pytest.raises(wi.WalletSourceError) as failure:
        reconcile()
    report = build(None, {"blocking": True, "items": failure.value.items})
    issue, = report["issues"]
    option, = issue["evidence"]["candidates"]
    wallet_funding.save_choice(root, MONTH, {"choice": option["choice"]}, report)
    output, result = reconcile()
    assert result["counts"] == {"matched": 1} and output[0][1] == []
    txn, = output[1][1]
    assert txn.postings[0].account == CARD and txn.postings == entries[0].postings
    assert txn.meta["wallet_source_account_id"] == wallet
    source.write_bytes(raw.replace(b"3.00", b"4.00"))
    with pytest.raises(wi.WalletSourceError):
        reconcile()
