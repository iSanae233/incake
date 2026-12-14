"""Human-readable ledger validation, shared by booking and closing."""
import re
from core.journal.core.data import Open, Transaction


class LedgerValidationError(AssertionError):
    """Invalid ledger data; diagnostic readers may report it, engines must stop."""
    def __init__(self, errors, entries):
        self.errors = errors
        self.entries = entries
        super().__init__(errors[:3])

    def __str__(self):
        return "\n".join(detail for detail, _, _ in error_lines(self.errors, self.entries))


def error_lines(errors, entries):
    names = {e.account: (e.meta or {}).get("cn_l2") or e.account
             for e in entries if isinstance(e, Open)}
    for error in errors:
        message = str(getattr(error, "message", error))
        entry = getattr(error, "entry", None)
        context = ""
        if isinstance(entry, Transaction):
            title = (entry.narration if not entry.payee or entry.payee == "Unknown"
                     else entry.payee)
            first = entry.postings[0].units if entry.postings else None
            amount = f"（{first}）" if first is not None else ""
            context = f"{entry.date} {title or '交易'}{amount}："
        currency = re.search(r"Invalid currency (\S+) for account '([^']+)'", message)
        if currency:
            ccy, account = currency.groups()
            detail = f"账户「{names.get(account, account)}」尚未登记 {ccy} 币种，请核对账户与原始流水。"
        elif message.startswith("Transaction does not balance:"):
            residual = message.split(":", 1)[1].strip().strip("()")
            detail = f"交易借贷不平，差额 {residual}；请核对成交金额、费用及币种。"
        else:
            detail = message
        src = getattr(error, "source", None) or {}
        yield context + detail, message, src
