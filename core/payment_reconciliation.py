"""Unified exception view projected from saved review diagnostics."""
from core.application.saved_review import saved_alipayhk_report, saved_wallet_report
from core.domain.payment_reconciliation import build


def read(root, month, *, alipayhk=...):
    wallet = saved_wallet_report(root, month)
    saved = saved_alipayhk_report(root, month) if alipayhk is ... else alipayhk
    return build(wallet, saved)
