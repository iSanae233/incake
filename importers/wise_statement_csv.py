"""Read ordinary Wise currency statements and native multi-currency ZIP exports."""

import csv
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import io
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

from core.contracts.source_errors import SourceError
from core.contracts.source_formats import wise_statement_period
from core.wise_statement import Movement, validate_period


_DAY = r"\d{4}-\d{2}-\d{2}"
_CSV = re.compile(rf"statement_(\d+)_([A-Z]{{3}})_({_DAY})_({_DAY})\.csv", re.IGNORECASE)
_ZIP = re.compile(rf"statement_({_DAY})_({_DAY})_csv\.zip", re.IGNORECASE)
_FIELDS = {"TransferWise ID", "Date", "Amount", "Currency", "Running Balance", "Description"}
_NUMBER = r"[+-]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
_CARD_MONEY = re.compile(rf"^(?:Card transaction of|Card refund of) (?P<amount>{_NUMBER}) "
                         r"(?P<currency>[A-Z]{3})(?: issued by (?P<merchant>.+))?(?:\s|$)", re.IGNORECASE)
_CARD_MONEY_ZH = re.compile(rf"^由\s*(?P<merchant>.+?)\s*发起的\s*(?P<amount>{_NUMBER})\s*"
                            r"(?P<currency>[A-Z]{3})\s*的卡片交易(?:[\s(（]|$)")
_MAX_BYTES = 32 * 1024 * 1024
_MAX_MEMBERS = 90


def identifies(name):
    return wise_statement_period(Path(name).name) is not None


def _decimal(value):
    result = Decimal(value)
    if not result.is_finite():
        raise ValueError("nonfinite balance or transaction")
    return result


def _dates(row):
    day = datetime.strptime(row["Date"].strip(), "%d-%m-%Y").date()
    line_time = (row.get("Date Time") or "").strip()
    if not line_time:
        return datetime.combine(day, time.min)
    template = "%d-%m-%Y %H:%M:%S"
    stamp = datetime.strptime(line_time, template + (".%f" if "." in line_time else ""))
    if stamp.date() != day:
        raise ValueError("statement dates disagree")
    return stamp


def _statement(content, name, start, end):
    matched = _CSV.fullmatch(name)
    if not matched:
        raise ValueError("unrecognized statement filename")
    account_id, currency, before, through = matched.groups()
    currency = currency.upper()
    if date.fromisoformat(before) != start or date.fromisoformat(through) != end - timedelta(days=1):
        raise ValueError("statement is for a different period")
    rows = []
    with io.TextIOWrapper(io.BytesIO(content), encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if (not _FIELDS <= set(reader.fieldnames or ())
                or len(set(reader.fieldnames)) != len(reader.fieldnames)):
            raise ValueError("unrecognized statement columns")
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError("broken statement CSV row")
            raw_reference = row["TransferWise ID"].strip()
            signed = _decimal(row["Amount"])
            ccy = row["Currency"].strip().upper()
            if not raw_reference or ccy != currency:
                raise ValueError("invalid reference or statement currency")
            direction = (row.get("Transaction Type") or "").upper()
            if (direction == "CREDIT" and signed < 0) or (direction == "DEBIT" and signed > 0):
                raise ValueError("invalid statement transaction direction")
            merchant_money = ((_CARD_MONEY.match(row["Description"]) or _CARD_MONEY_ZH.match(row["Description"]))
                              if raw_reference.startswith("CARD-") else None)
            merchant = row.get("Merchant") or (merchant_money["merchant"] if merchant_money else "") or ""
            rows.append(Movement(_dates(row), signed, _decimal(row["Running Balance"]),
                                 raw_reference, ccy, _decimal(row.get("Total fees") or "0"),
                                 row.get("Transaction Details Type", ""), row["Description"],
                                 merchant.strip(),
                                 _decimal(merchant_money["amount"].replace(",", "")).copy_abs() if merchant_money else None,
                                 merchant_money["currency"].upper() if merchant_money else ""))
    if not rows:
        return None  # This format carries no opening/closing number when empty.

    # Wise emits statement rows in either display order. For tied moments the
    # first/last in provider order still carries one of the two boundary values.
    boundary = max(row.instant for row in rows)
    at_boundary = [row for row in rows if row.instant == boundary]
    outcomes = []
    for closing in {at_boundary[0].running, at_boundary[-1].running}:
        try:
            outcomes.append(validate_period(account_id, currency, start, end, closing, rows))
        except ValueError:
            continue
    if len(outcomes) != 1:
        raise ValueError("closing running balance is ambiguous or incomplete")
    return outcomes[0]


def _content(path):
    if _ZIP.fullmatch(path.name):
        with ZipFile(path) as archive:
            members = [member for member in archive.infolist() if not member.is_dir()]
            if (not members or len(members) > _MAX_MEMBERS
                    or sum(member.file_size for member in members) > _MAX_BYTES
                    or len({member.filename for member in members}) != len(members)):
                raise ValueError("invalid statement archive")
            for member in members:
                if not _CSV.fullmatch(member.filename):
                    raise ValueError("statement archive contains a different document")
                yield member.filename, archive.read(member)
    else:
        with path.open("rb") as stream:
            blob = stream.read(_MAX_BYTES + 1)
        if len(blob) > _MAX_BYTES:
            raise ValueError("oversized statement CSV")
        yield path.name, blob


def load_statements(paths, start, end):
    statements = {}
    try:
        for path in map(Path, paths):
            for name, blob in _content(path):
                stmt = _statement(blob, name, start, end)
                if stmt is None:
                    continue
                if stmt.currency in statements and statements[stmt.currency] != stmt:
                    raise SourceError("Wise", f"{start:%Y-%m} {stmt.currency} 两份期间结单冲突")
                statements[stmt.currency] = stmt
    except (OSError, ValueError, ArithmeticError, UnicodeError, csv.Error, BadZipFile, RuntimeError) as exc:
        if isinstance(exc, SourceError):
            raise
        raise SourceError("Wise", f"{start:%Y-%m} 分币种结单 CSV 或 ZIP", "protocol") from None
    return statements
