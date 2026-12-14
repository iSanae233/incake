"""Canonical posted cash and closing proof for each Wise currency balance."""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import hashlib
import json

from core.journal.core import data
from core.journal.core.amount import Amount
from core.journal.parser import parser

from core.contracts.source_errors import SourceError
from core.contracts.source_formats import BALANCE_BASIS_META, BALANCE_WISE_STATEMENT
from core.contracts.errors import CloseError
from core.domain import wise_funding_facts


@dataclass(frozen=True)
class Movement:
    instant: datetime
    cash: Decimal
    running: Decimal
    reference: str
    currency: str
    fee: Decimal = Decimal(0)
    kind: str = ""
    description: str = ""
    merchant: str = ""
    merchant_amount: Decimal | None = None
    merchant_currency: str = ""

    @property
    def group(self):
        return self.reference.removeprefix("FEE-")

    @property
    def day(self):
        return self.instant.date()

    @property
    def row_id(self):
        return _digest([self.currency, self.instant.isoformat(), self.reference,
                        _decimal_key(self.cash), _decimal_key(self.running)])


@dataclass(frozen=True)
class PeriodStatement:
    account_id: str
    currency: str
    start: date
    end: date
    opening: Decimal
    closing: Decimal
    rows: tuple[Movement, ...]

    def balance(self, account, filepath):
        receipt = _digest([self.account_id, self.currency, self.start.isoformat(),
                           self.end.isoformat(), _decimal_key(self.closing),
                           [row.row_id for row in self.rows]])
        metadata = data.new_metadata(filepath, 0, {
            BALANCE_BASIS_META: BALANCE_WISE_STATEMENT,
            "wise_statement_opening": Amount(self.opening, self.currency),
            "wise_statement_receipt": receipt,
        })
        return data.Balance(metadata, self.end, account,
                            Amount(self.closing, self.currency), Decimal(0), None)


def statement_interval(start, end):
    start_at = datetime.combine(start, time.min, timezone.utc)
    end_at = datetime.combine(end, time.min, timezone.utc) - timedelta(milliseconds=1)
    return start_at, end_at


def _instant(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("UTC offset required")
    return stamp.astimezone(timezone.utc)


def _money(value, currency):
    if value["currency"] != currency:
        raise ValueError("currency mismatch")
    number = Decimal(str(value["value"]))
    if not number.is_finite():
        raise ValueError("non-finite amount")
    return number


def _api_row(item, currency, start, end):
    instant = _instant(item["date"])
    cash = _money(item["amount"], currency)
    running = _money(item["runningBalance"], currency)
    reference = item["referenceNumber"]
    direction = item["type"]
    if (not start <= instant <= end or not isinstance(reference, str) or not reference.strip()
            or direction not in ("CREDIT", "DEBIT")
            or (cash > 0 and direction != "CREDIT") or (cash < 0 and direction != "DEBIT")):
        raise ValueError("inconsistent statement movement")
    fee = _money(item["totalFees"], currency) if item.get("totalFees") is not None else Decimal(0)
    details = item.get("details") or {}
    merchant = (details.get("merchant") or {}).get("name", "")
    merchant_money = details.get("amount") or {}
    merchant_currency = str(merchant_money.get("currency") or "")
    merchant_amount = _money(merchant_money, merchant_currency).copy_abs() if merchant_currency else None
    return Movement(instant.replace(tzinfo=None), cash, running, reference, currency, fee,
                    str(details.get("type") or ""), str(details.get("description") or ""), str(merchant or ""),
                    merchant_amount, merchant_currency)


def _decimal_key(value):
    # Do not round source precision when serializing a deterministic receipt.
    if not value:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _digest(facts):
    return hashlib.sha256(json.dumps(facts, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def validate_period(account_id, currency, start, end, closing, rows):
    if len({row.row_id for row in rows}) != len(rows):
        raise ValueError("duplicate movement")
    same_time = {}
    for row in rows:
        if not start <= row.day < end or row.currency != currency:
            raise ValueError("movement outside its period or currency")
        same_time.setdefault(row.instant, []).append(row)
    ordered = []
    running = closing
    for instant in sorted(same_time, reverse=True):
        bucket = same_time[instant]
        while bucket:
            matching = [row for row in bucket if row.running == running]
            if len(matching) != 1:
                raise ValueError("ambiguous or broken running balance")
            row = matching[0]
            bucket.remove(row)
            ordered.append(row)
            running -= row.cash
    return PeriodStatement(str(account_id), currency, start, end, running, closing,
                           tuple(reversed(ordered)))


def parse_api(body, *, account_id, currency, start, end):
    start_at, end_at = statement_interval(start, end)
    phase = f"{start:%Y-%m} {currency} 期间结单"
    try:
        query = body["query"]
        if (query["currency"] != currency or str(query["accountId"]) != str(account_id)
                or _instant(query["intervalStart"]) != start_at
                or _instant(query["intervalEnd"]) != end_at
                or not isinstance(body["transactions"], list)):
            raise ValueError("statement identity mismatch")
        closing = _money(body["endOfStatementBalance"], currency)
        rows = [_api_row(item, currency, start_at, end_at) for item in body["transactions"]]
        return validate_period(account_id, currency, start, end, closing, rows)
    except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError):
        raise SourceError("Wise", phase, "protocol") from None


def verified_balance(body, *, account_id, currency, start, end, activity_cash, account, filepath):
    """Compatibility path for older activity-and-statement comparison."""
    statement = parse_api(body, account_id=account_id, currency=currency, start=start, end=end)
    statement_cash = Counter((row.day, row.cash) for row in statement.rows if row.cash)
    if activity_cash != statement_cash:
        discrepancy = (activity_cash - statement_cash) + (statement_cash - activity_cash)
        day = min(date for date, _value in discrepancy)
        raise SourceError("Wise", f"{start:%Y-%m} {currency} 期间结单与活动流水不符（{day}）")
    return statement.balance(account, filepath)


def previous_entries(extracted):
    if extracted is None:
        return []
    return parser.parse_string(extracted.decode("utf-8"))[0]


def prior_currencies(entries, account, end):
    return {entry.amount.currency for entry in entries
            if isinstance(entry, data.Balance) and entry.account == account and entry.date == end
            and entry.meta.get(BALANCE_BASIS_META) == BALANCE_WISE_STATEMENT}


def bind_refund_categories(entries):
    """Keep statement-proven exact refunds on their reviewed original expense."""
    purchases = {}
    for entry in entries:
        meta = entry.meta or {}
        if meta.get("wise_statement_event") == "purchase":
            purchases.setdefault(meta.get("wise_statement_ref"), []).append(entry)
    result = []
    for entry in entries:
        meta = entry.meta or {}
        if meta.get("wise_statement_event") == "full_refund":
            candidate = purchases.get(meta.get("wise_refund_of"), [])
            previous = meta.get("wise_refund_category")
            original = candidate[0] if len(candidate) == 1 else None
            target = original.meta.get("wise_funding_purchase_account") if original else None
            if (not isinstance(previous, str) or not isinstance(target, str)
                    or not target.startswith("Expenses:") or target == "Expenses:Uncategorized"
                    or not wise_funding_facts.statement_refund_evidence(entry, original)):
                raise CloseError("Wise 全额退款对应的原消费已变更用途，请核对退款与原消费后重新识别。")
            if target != previous:
                entry = entry._replace(postings=[posting._replace(account=target)
                                       if posting.account == previous else posting for posting in entry.postings])
        result.append(entry)
    return result
