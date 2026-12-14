"""Read the saved queue decisions used by the nearby source workflows."""
from pathlib import Path

from core.adapters.review_queue_file import load_queue, queue_revision
from core.adapters.review_report_file import alipayhk_report, wallet_report
from core.domain import review_decisions


def saved_queue(root, month):
    return load_queue(root, month)


def revision_for(root, month):
    return queue_revision(root, month)


def saved_item_and_document(root, month, entry_id):
    """Keep the located item with the exact document used for validation."""
    document = load_queue(root, month)
    item = next((row for row in document.get("items", []) if row["id"] == entry_id), None)
    return item, document


def saved_item(root, month, entry_id):
    item, _ = saved_item_and_document(root, month, entry_id)
    return item


def saved_business_edit_ids(root, month):
    document = load_queue(root, month)
    return {item.get("id") for item in document.get("items", [])
            if item.get("business_edit") and review_decisions.has_decision(item.get("decision"))}


def queue_decisions(root, month):
    """Project saved decisions and overrides without validating or editing them."""
    return decisions_in(load_queue(Path(root), month))


def decisions_in(document):
    decisions = {item.get("id"): item.get("decision") or {}
                 for item in document.get("items") or [] if item.get("id")}
    for entry_id, override in review_decisions.overrides(document).items():
        if review_decisions.has_decision(override):
            decisions[entry_id] = {**decisions.get(entry_id, {}), **override}
    return decisions


def recorded_items(root, month):
    return load_queue(root, month).get("items") or []


def decisions_by_id(root, month):
    return {item["id"]: item.get("decision") for item in recorded_items(root, month)}


def effective_decisions(root, month):
    document = load_queue(root, month)
    decisions = {item["id"]: item.get("decision") or {} for item in document.get("items") or []}
    decisions.update(review_decisions.overrides(document))
    return decisions


def review_basis(root, month):
    """Saved fields that determine whether review decisions must be posted again."""
    document = load_queue(root, month)
    return {name: document.get(name) for name in ("items", "overrides", "balances", "balance_confirmations")}


def decision_stamps(root, month):
    document = load_queue(root, month)
    return review_decisions.decisions_digest(document), review_decisions.overrides_digest(document)


def saved_balance(root, month, account):
    return (load_queue(root, month).get("balances") or {}).get(account)



def read_overrides(root, month):
    return review_decisions.overrides(load_queue(Path(root), month))


def saved_alipayhk_report(root, month):
    return alipayhk_report(root, month)


def saved_wallet_report(root, month):
    return wallet_report(root, month)
