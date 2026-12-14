"""Account evidence required by brokers with a single settlement ledger."""
from core.contracts.source_errors import SourceAccountError
from core.contracts.source_formats import API_FILES


IBKR_ACCOUNT = "verifiedAccountId"
ZA_INVEST_PROOF = "za_invest_account_digest"


def flex_account(statements, *, expected=None):
    """Require one complete statement, including consistent account IDs on its rows."""
    if not statements or len(statements) != 1:
        raise SourceAccountError("ibkr_account_scope")
    statement = statements[0]
    account = getattr(statement, "accountId", None)
    if not isinstance(account, str) or not account.strip() or account != account.strip():
        raise SourceAccountError("ibkr_account_scope")
    if expected is not None and account != expected:
        raise SourceAccountError("ibkr_account_changed")
    for section in ("Trades", "CashTransactions", "OpenPositions", "CashReport"):
        for row in getattr(statement, section, ()) or ():
            if getattr(row, "accountId", None) not in (None, "", account):
                raise SourceAccountError("ibkr_account_scope")
    return account


def statement_owners(entries):
    """Only broker-originated records prove identity. A path or symbol on its own cannot."""
    for entry in entries:
        meta = entry.meta or {}
        if meta.get(ZA_INVEST_PROOF):
            yield "za_invest", meta[ZA_INVEST_PROOF]
        if meta.get("account") and (
            meta.get("source_file") == API_FILES["ibkr"] or "flex_trade_money" in meta
            or meta.get("dividend_source_same_currency") == "flex" or "tax_source_transaction" in meta
        ):
            yield "ibkr", meta["account"]


def check_statement_owners(incoming, existing):
    """A replacement connection may not merge accounts with previously posted evidence."""
    owners = {}
    for channel, identity in incoming:
        if owners.setdefault(channel, identity) != identity:
            raise SourceAccountError("ibkr_account_scope" if channel == "ibkr" else "za_invest_account_scope")
    for channel, identity in statement_owners(existing):
        if channel in owners and owners[channel] != identity:
            raise SourceAccountError("ibkr_account_changed" if channel == "ibkr" else "za_invest_account_mismatch")
