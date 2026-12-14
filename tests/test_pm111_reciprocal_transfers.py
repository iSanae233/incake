"""Disambiguate opposing declarations without inventing cash or fees."""
from decimal import Decimal

from core.journal import loader
from core.journal.core.data import Transaction
from flask import Flask

from core.application import extraction_versions
from scripts import api_ops, close_month


MONTH = "2026-08"
OUT = "Assets:Synthetic:Source"
BRIDGE = "Assets:Synthetic:Bridge"
DEST = "Assets:Synthetic:Destination"


def seed(root, monkeypatch, incoming):
    (root / "config").mkdir()
    (root / "ledger").mkdir()
    (root / "config/policy.yaml").write_text("currencies: [CNY, EUR]\n", encoding="utf-8")
    (root / "config/durables.yaml").write_text("[]\n", encoding="utf-8")
    declarations = [
        (OUT, "银行存款", "合成转出账户"), (BRIDGE, "银行存款", "合成中转账户"),
        (DEST, "其他货币资金", "合成转入账户"),
        ("Equity:Opening", "期初权益", "合成期初"),
        ("Expenses:Uncategorized", "待分类支出", "待分类支出"),
        ("Income:Uncategorized", "待分类收入", "待分类收入"),
    ]
    (root / "accounts.bean").write_text("\n".join(
        f'2026-01-01 open {account} EUR\n  cn_l1: "{cn_l1}"\n  cn_l2: "{name}"\n'
        for account, cn_l1, name in declarations), encoding="utf-8")
    (root / "main.bean").write_text(f'''
include "accounts.bean"
2026-07-31 * "Synthetic prior balance"
  {OUT} 1200 EUR
  {BRIDGE} 30 EUR
  Equity:Opening -1230 EUR
''', encoding="utf-8")
    path = root / "ledger" / f"extracted-{MONTH}.bean"
    versions = extraction_versions.manifest({"boc-2026-08.csv": "boc", "za-2026-08.csv": "za"}, {})
    path.write_text(f'''**** boc-2026-08.csv
2026-08-15 * "Synthetic debit"
  {OUT} -920.00 EUR
  Expenses:Uncategorized

**** za-2026-08.csv
2026-08-15 * "Synthetic receipt"
  {DEST} {incoming} EUR
  Income:Uncategorized
''' + extraction_versions.format_manifest(versions), encoding="utf-8")
    monkeypatch.setattr(close_month, "ROOT", root)
    generate(path)
    app = Flask(__name__)
    api_ops.register(app, root, scripts_root=root)
    return app.test_client(), path


def generate(path):
    close_month.generate_queue(MONTH, close_month.merged_extracted(MONTH, path))


def confirm(client, changes):
    response = client.get(f"/api/queue/{MONTH}")
    assert response.status_code == 200, response.json
    view = response.json
    ids = {g["rows"][0]["narration"]: g["id"] for g in view["groups"]}
    saved = client.patch(f"/api/queue/{MONTH}", json={
        "rev": view["rev"], "decisions": {ids[label]: values for label, values in changes.items()},
    })
    assert saved.status_code == 200, saved.json
    return {g["rows"][0]["narration"]: g for g in saved.json["queue"]["groups"]}


def movements(root):
    entries, errors, _ = loader.load_file(str(root / "main.bean"))
    assert not errors, errors
    return [e for e in entries if isinstance(e, Transaction)
            and e.narration in ("Synthetic debit", "Synthetic receipt")]


def test_mismatched_declarations_warn_then_standard_edit_routes_through_intermediary(tmp_path, monkeypatch):
    client, _ = seed(tmp_path, monkeypatch, "950.00")
    shown = confirm(client, {"Synthetic debit": {"transfer_account": DEST},
                             "Synthetic receipt": {"transfer_account": OUT}})
    for item in shown.values():
        assert item["resolved"] and item["decision_issue"] is None
        evidence = item["transfer_evidence"]
        assert evidence["state"] == "ambiguous" and evidence["counterpart_present"]
        assert all(part in evidence["detail"] for part in (
            "合成转出账户", "合成转入账户", "-920.00 EUR", "950.00 EUR", "差额 30.00 EUR"))
    corrected = confirm(client, {"Synthetic debit": {"transfer_account": BRIDGE},
                                 "Synthetic receipt": {"transfer_account": BRIDGE}})
    assert all(g["transfer_evidence"]["state"] == "user_declared" for g in corrected.values())
    close_month.stage_apply(MONTH)
    close_month.stage_apply(MONTH)
    booked = movements(tmp_path)
    assert len(booked) == 2 and all(t.meta.get("merged_round") is None for t in booked)
    assert [[(p.account, p.units.number) for p in t.postings] for t in booked] == [
        [(OUT, Decimal("-920.00")), (BRIDGE, Decimal("920.00"))],
        [(DEST, Decimal("950.00")), (BRIDGE, Decimal("-950.00"))],
    ]
    assert Decimal(30) + sum(p.units.number for t in booked for p in t.postings if p.account == BRIDGE) == 0


def test_unique_equal_reciprocal_declarations_post_once_and_keep_audit_records(tmp_path, monkeypatch):
    client, path = seed(tmp_path, monkeypatch, "920.00")
    shown = confirm(client, {"Synthetic debit": {"transfer_account": DEST, "note": "合成转出依据"},
                             "Synthetic receipt": {"transfer_account": OUT, "note": "合成到账依据"}})
    assert all(g["transfer_evidence"]["state"] == "paired" for g in shown.values())
    close_month.stage_apply(MONTH)
    generate(path)
    second = client.get(f"/api/queue/{MONTH}")
    assert second.status_code == 200, second.json
    assert {g["decision"]["note"] for g in second.json["groups"]} == {"合成转出依据", "合成到账依据"}
    close_month.stage_apply(MONTH)
    posted, = movements(tmp_path)
    assert posted.meta["merged_round"] == "transfer"
    assert posted.meta["merged_sources"] == "boc-2026-08.csv + za-2026-08.csv"
    assert [(p.account, p.units.number) for p in posted.postings] == [
        (OUT, Decimal("-920.00")), (DEST, Decimal("920.00")),
    ]
