"""Standard three-column manual entries. No account, bank catalog or file I/O."""
import csv
from datetime import date
from decimal import Decimal
from io import StringIO
import re

HEADERS = {"zh": ("日期", "摘要", "金额"), "en": ("Date", "Description", "Amount")}
MAX_BYTES = 4 * 1024 * 1024
MAX_ROWS = 50_000
# Fit the host's existing exact decimal manual voucher fields without rounding.
_AMOUNT = re.compile(r"-?(?:0|[1-9][0-9]{0,14})(?:\.[0-9]{1,8})?")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class Invalid(ValueError):
    """A fixed category and optional logical CSV row. Never carries a cell value."""

    def __init__(self, code: str, row: int | None = None):
        self.code = code
        self.row = row
        super().__init__(code if row is None else f"{code} (row {row})")


def template(language: str) -> bytes:
    if language not in ("zh", "en"):
        raise Invalid("language")
    return (",".join(HEADERS[language]) + "\n").encode("utf-8-sig")


def _records(data):
    # Decode bad bytes into temporary sentinels so encoding errors can be
    # attributed to the correct logical record, even after a multiline field.
    stream = StringIO(data.decode("utf-8-sig", errors="surrogateescape"), newline="")
    reader = csv.reader(stream, strict=True)
    row = 1
    try:
        for cells in reader:
            if row > MAX_ROWS + 1:
                raise Invalid("record_limit", row)
            for cell in cells:
                if re.search(r"[\udc80-\udcff]", cell):
                    raise Invalid("encoding", row)
                if "\x00" in cell:
                    raise Invalid("nul", row)
            if row == 1:
                if tuple(cells) not in HEADERS.values():
                    raise Invalid("header", row)
            else:
                if len(cells) != 3:
                    raise Invalid("column_count", row)
                yield row, cells
            row += 1
    except csv.Error:
        raise Invalid("malformed_csv", row) from None


def parse(data: bytes, *, currency: str, product: str) -> dict:
    """Return every movement in source order. The caller checks scope and batch identity."""
    if not isinstance(currency, str) or not re.fullmatch("[A-Z]{3}", currency):
        raise Invalid("currency")
    if product not in ("deposit", "credit_card"):
        raise Invalid("product")
    if not isinstance(data, bytes) or len(data) > MAX_BYTES:
        raise Invalid("input_size")
    movements = []
    for row, (day, description, amount) in _records(data):
        if not _DATE.fullmatch(day):
            raise Invalid("date", row)
        try:
            date.fromisoformat(day)
        except ValueError:
            raise Invalid("date", row) from None
        if not description.strip() or len(description) > 4096:
            raise Invalid("description", row)
        if not _AMOUNT.fullmatch(amount) or Decimal(amount).is_zero():
            raise Invalid("amount", row)
        movements.append(dict(row=row, booking_date=day, description=description,
                              native_id=None, account_delta=amount))
    if not movements:
        raise Invalid("empty")
    observed = dict(start=min(m["booking_date"] for m in movements),
                    end=max(m["booking_date"] for m in movements))
    return dict(schema_version="1.0-draft.1", source_ref="source-1",
                identity_evidence=None, currency=currency,
                coverage=dict(declared=[], observed=observed),
                transactions=movements, record_count=len(movements))
