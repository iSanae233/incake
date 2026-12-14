"""N26 Italian EUR monthly statement: booked rows, bank totals and account identity."""
import calendar
import hashlib
import re
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from core.adapters import statement_pdf
from core.journal.core import amount, data
from importers.ingestion import Importer as BaseImporter

from core.contracts.importer_versions import IMPORTER_VERSIONS
from importers.rules import classify

VERSION = IMPORTER_VERSIONS["n26"]
DAY = r"[0-9]{2}\.[0-9]{2}\.[0-9]{4}"
PERIOD = re.compile(rf"({DAY}) fino al ({DAY})")
MONEY = re.compile(r"([+−-]?)\s*((?:[0-9]{1,3}(?:\.[0-9]{3})+|[0-9]+),[0-9]{2})\s*€")
ACCOUNT_LINE = re.compile(r"IBAN:\s*([A-Z0-9 ]+?)\s*[•·]\s*BIC:\s*([A-Z0-9]{8}(?:[A-Z0-9]{3})?)\b")
COUNTERPARTY_LINE = re.compile(r"IBAN:\s*([A-Z0-9 ]+?)\s*[•·]\s*BIC:\s*([A-Z0-9]{8}(?:[A-Z0-9]{3})?)?")
SUMMARY = ("Saldo precedente", "Operazioni in uscita", "Operazioni in entrata", "Il tuo nuovo saldo")


class InspectionError(ValueError):
    """Only controlled, account-number-free details may reach the source status."""
    def __init__(self, code, detail):
        self.reason_code = code
        super().__init__(detail)


def _invalid(page, detail):
    return InspectionError("n26_statement_invalid", f"N26 第 {page} 页：{detail}")


def _day(value, page):
    try:
        return datetime.strptime(value, "%d.%m.%Y").date()
    except ValueError:
        raise _invalid(page, "日期无效。") from None


def _money(value, page):
    match = MONEY.fullmatch(value)
    if not match:
        raise _invalid(page, "欧元金额格式无法识别。")
    number = Decimal(match[2].replace(".", "").replace(",", "."))
    return -number if match[1] in ("-", "−") else number


def _lines(page):
    grouped = []
    for word in sorted(page.get_text("words"), key=lambda item: (item[1], item[0])):
        if not grouped or word[1] - grouped[-1][0] > 3:
            grouped.append((word[1], []))
        grouped[-1][1].append(word)
    return [sorted(words, key=lambda word: word[0]) for _, words in grouped]


def _text(words):
    return " ".join(word[4] for word in words)


def _iban(value, page):
    iban = value.replace(" ", "")
    if not re.fullmatch(r"[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}", iban):
        raise _invalid(page, "IBAN 格式无效。")
    digits = "".join(str(ord(ch) - 55) if ch.isalpha() else ch for ch in iban[4:] + iban[:4])
    if int(digits) % 97 != 1:
        raise _invalid(page, "IBAN 校验未通过。")
    return hashlib.sha256(iban.encode("ascii")).hexdigest(), iban[-4:]


def _safe_description(text):
    # Bank-provided free text can repeat an account or card number.
    text = re.sub(r"\b[A-Za-z]{2}\s*[0-9]{2}(?:\s*[A-Za-z0-9]){11,30}\b", "[IBAN]", text)
    return re.sub(r"\b(?:[0-9][ -]?){12,18}[0-9]\b", "[…]", text)


def _page_parts(page, number, total):
    lines = _lines(page)
    texts = [_text(line) for line in lines]
    footer = next((i for i, text in enumerate(texts) if text.endswith("Emesso in data")), None)
    if footer is None or not texts or not re.fullmatch(rf"{number}\s*/\s*{total}", texts[-1]):
        raise _invalid(number, "页码、总页数或签发栏不完整，请上传全部原页。")
    accounts = [m for line in texts[footer:] if (m := ACCOUNT_LINE.match(line))]
    if len(accounts) != 1 or not accounts[0][2].startswith("NTSB"):
        raise _invalid(number, "缺少 N26 本户 IBAN 和银行标识。")
    identity = _iban(accounts[0][1], number)
    dates = [m[0] for line in texts[footer:footer + 2] if (m := re.search(rf"{DAY}$", line))]
    periods = [m for text in texts[:footer] if (m := PERIOD.fullmatch(text))]
    if len(periods) != 1 or len(dates) != 1:
        raise _invalid(number, "月结期间或签发日期不完整。")
    period = tuple(_day(v, number) for v in periods[0].groups())
    # A single issue may have transaction, summary and notes pages.
    issue = [m[1] for line in texts[footer:] if (m := re.search(r"\bN\.\s*([0-9]+/[0-9]{4})$", line))]
    if len(issue) != 1:
        raise _invalid(number, "缺少结单编号。")
    return lines[:footer], (identity, period, _day(dates[0], number), issue[0])


def _detail_rows(lines, index, page, rows, pending):
    header = lines[index]
    # Reports right-align dates and amounts; a wide amount may start in the date column.
    date_right = next(word[2] for word in header if word[4] == "Data")
    for line in lines[index + 1:]:
        desc = _text([w for w in line if w[2] < date_right - 65])
        booking = _text([w for w in line if date_right - 65 <= w[2] <= date_right + 8])
        price = _text([w for w in line if w[2] > date_right + 8])
        if pending and pending.get("needs_bic"):
            if booking or price or not re.fullmatch(r"[A-Z0-9]{8}(?:[A-Z0-9]{3})?", desc):
                raise _invalid(page, "交易对手银行栏的续行不完整。")
            pending["needs_bic"] = False
            continue
        if booking or price:
            if pending or not desc or not re.fullmatch(DAY, booking):
                raise _invalid(page, "交易行的描述、过账日或前一行的价值日不完整。")
            pending = dict(page=page, payee=_safe_description(desc), date=_day(booking, page),
                           amount=_money(price, page), details=[], counterparty=None)
        elif match := re.fullmatch(rf"Valuta\s+({DAY})", desc):
            if pending is None:
                raise _invalid(page, "价值日缺少对应交易。")
            pending["value_date"] = _day(match[1], page)
            rows.append(pending)
            pending = None
        elif pending is None:
            raise _invalid(page, "明细中存在无法归属的行。")
        elif desc.startswith("IBAN:"):
            match = COUNTERPARTY_LINE.fullmatch(desc)
            if not match or pending["counterparty"]:
                raise _invalid(page, "交易对手银行栏无法识别。")
            pending["counterparty"] = _iban(match[1], page)
            pending["needs_bic"] = match[2] is None
        else:
            pending["details"].append(_safe_description(desc))
    return pending


def parse(filepath, *, month=None, expected_digest=None):
    facts = pending = totals = None
    txns = []
    detail_pages = 0
    notes_started = False
    try:
        document = statement_pdf.open(str(filepath))
    except (RuntimeError, ValueError, OSError):
        raise _invalid(1, "无法读取 PDF。") from None
    with document:
        if document.needs_pass or not document.page_count:
            raise _invalid(1, "无法读取未加密的月结单。")
        for number, page in enumerate(document, 1):
            lines, page_facts = _page_parts(page, number, document.page_count)
            if facts is None:
                facts = page_facts
            if facts != page_facts:
                raise _invalid(number, "与首页的账户、期间或签发信息不同。")
            texts = [_text(line) for line in lines]
            title = texts[0] if texts else ""
            role = next((i for i, value in enumerate(texts)
                         if value in ("Descrizione Data Importo", "Descrizione", "Note")), None)
            if role is None:
                raise _invalid(number, "缺少已支持的月结单页标题。")
            if texts[role] == "Descrizione Data Importo" and re.fullmatch(r"Estratto conto(?: N\. [0-9]+/[0-9]{4})?", title):
                if totals is not None or notes_started:
                    raise _invalid(number, "交易明细页顺序无效。")
                pending = _detail_rows(lines, role, number, txns, pending)
                detail_pages += 1
            elif texts[role] == "Descrizione" and re.fullmatch(r"Panoramica(?: N\. [0-9]+/[0-9]{4})?", title):
                if pending or totals is not None or notes_started:
                    raise _invalid(number, "汇总页重复或上一笔交易不完整。")
                totals = {}
                for text in texts[role + 1:]:
                    label = next((key for key in SUMMARY if text.startswith(key + " ")), None)
                    if label is None or label in totals:
                        raise _invalid(number, "无法识别或重复的汇总行。")
                    totals[label] = _money(text[len(label):].strip(), number)
                if totals.keys() != set(SUMMARY):
                    raise _invalid(number, "缺少期初、流入、流出或期末合计。")
            elif texts[role] == "Note" and title == "Estratto conto" and totals is not None:
                notes_started = True
            else:
                raise _invalid(number, "月结单页顺序或版式无法识别。")

    if totals is None or pending:
        raise _invalid(1, "缺少完整的月结汇总。")
    identity, (start, end), issued, _ = facts
    if start.day != 1 or end != start.replace(day=calendar.monthrange(start.year, start.month)[1]):
        raise _invalid(1, "请上传一个完整自然月的月结 PDF。")
    actual_month = start.strftime("%Y-%m")
    if month and actual_month != month:
        raise InspectionError("n26_wrong_month", f"N26 结单属于 {actual_month}，所选月份为 {month}。")
    if expected_digest and identity[0] != expected_digest:
        raise InspectionError("n26_wrong_account", "N26 结单本户 IBAN 与已关联账户不符。")
    if any(not start <= tx["date"] <= end for tx in txns):
        raise _invalid(1, "有过账日落在结单期间之外。")
    opening, debits, credits, closing = (totals[key] for key in SUMMARY)
    debit_sum = sum((tx["amount"] for tx in txns if tx["amount"] < 0), Decimal(0))
    credit_sum = sum((tx["amount"] for tx in txns if tx["amount"] > 0), Decimal(0))
    if (not detail_pages and (debits or credits) or (debit_sum, credit_sum) != (debits, credits)
            or opening + credits + debits != closing):
        raise InspectionError("n26_totals_mismatch", "N26 逐笔收支合计或首尾余额不符，请核对完整月结单。")
    return dict(start=start, end=end, issued=issued, identity=identity, rows=txns,
                opening=opening, closing=closing, credits=credits, debits=debits)


def _kind(row):
    label = row["details"][0].casefold() if row["details"] else ""
    if label in {"bonifico", "bonifici in uscita", "bonifici in entrata"} or (label == "entrate" and row["counterparty"]):
        return "transfer"
    if label in {"pagamento con carta", "pagamenti con carta", "pagamento mastercard"}:
        return "card"
    if label in {"rimborso", "rimborsi"}:
        return "refund"
    if label in {"commissioni", "commissione"}:
        return "fee"
    if label in {"addebito diretto", "addebiti diretti"}:
        return "direct_debit"
    return "unknown"


class Importer(BaseImporter):
    def __init__(self, config, binding, month):
        self.config = config
        self.binding = binding
        self.month = month
        self.source_coverage = ()

    def identify(self, filepath):
        if Path(filepath).suffix.lower() != ".pdf":
            return False
        try:
            with statement_pdf.open(str(filepath)) as doc:
                if doc.needs_pass or not doc.page_count:
                    return False
                text = doc[0].get_text()
                return ("Estratto conto" in text or "Panoramica" in text) and "NTSB" in text
        except (OSError, ValueError, RuntimeError):
            return False

    def account(self, filepath):
        return self.binding["account"]

    def date(self, filepath):
        return self.source_coverage[0][1] if self.source_coverage else None

    def extract(self, filepath, existing=None):
        self.source_coverage = ()
        book = parse(filepath, month=self.month, expected_digest=self.binding.get("iban_digest"))
        if book["start"].strftime("%Y-%m") < self.binding["start_month"]:
            raise InspectionError("n26_before_start", "N26 结单早于已配置的来源启用月份。")
        account = self.account(filepath)
        entries = []
        for line, row in enumerate(book["rows"], 1):
            kind = _kind(row)
            meta = data.new_metadata(str(filepath), line, {
                "source_account_id": self.binding["account_id"], "payment_method": "N26",
                "n26_transaction_type": kind, "n26_value_date": row["value_date"].isoformat(),
            })
            if kind == "refund":
                meta["transaction_type"] = "refund"
            if row["counterparty"]:
                meta["n26_counterparty_iban_digest"], meta["n26_counterparty_iban_tail"] = row["counterparty"]
            narration = " · ".join(row["details"]) or row["payee"]
            incoming = row["amount"] > 0
            other = classify(self.config, narration, row["payee"],
                             "Income:Uncategorized" if incoming else "Expenses:Uncategorized",
                             month=self.month or book["start"].strftime("%Y-%m"), direction="in" if incoming else "out")
            entries.append(data.Transaction(meta, row["date"], "*", row["payee"], narration, data.EMPTY_SET, data.EMPTY_SET, [
                data.Posting(account, amount.Amount(row["amount"], "EUR"), None, None, None, None),
                data.Posting(other, None, None, None, None, None),
            ]))
        digest, tail = book["identity"]
        for side, day in (("opening", book["start"]), ("closing", book["end"] + timedelta(days=1))):
            meta = data.new_metadata(str(filepath), 0, {
                "source_account_id": self.binding["account_id"], "n26_statement_side": side,
                "n26_iban_digest": digest, "n26_iban_tail": tail, "n26_issued_on": book["issued"].isoformat(),
            })
            entries.append(data.Balance(meta, day, account, amount.Amount(book[side], "EUR"), None, None))
        self.statement_summary = {
            "opening_date": book["start"].isoformat(), "closing_date": book["end"].isoformat(),
            "iban_tail": book["identity"][1], "currency": "EUR", "transaction_count": len(book["rows"]),
            "incoming": str(book["credits"]), "outgoing": str(book["debits"]),
        }
        self.source_coverage = ((book["start"], book["end"]),)
        return entries
