"""AlipayHK「交易記錄證明」PDF 解析器。

解析保留结单原始金额与事件日期。钱包记录用于核对，付款账户与金额以实际资金流水为准。
"""

from core.contracts.importer_versions import IMPORTER_VERSIONS

VERSION = IMPORTER_VERSIONS["alipayhk"]

import re
import sys
from datetime import datetime

from core.adapters import statement_pdf
from core.journal.core import amount, data
from core.journal.core.number import D
from importers.ingestion import Importer as BaseImporter

DATE_RE = re.compile(r"^\d{2} [A-Z][a-z]{2} \d{4}$")
TIME_RE = re.compile(r"^\d{2}:\d{2}:\d{2}$")
SERIAL_RE = re.compile(r"^\d{6,}$")
AMOUNT_RE = re.compile(r"^([+-])\s*([A-Z]{3})\s*([\d,]+(?:\.\d+)?)$")
TYPE_EN = {"payment", "refund", "transfer", "top up", "top-up", "withdrawal", "collection"}
RANGE_RE = re.compile(
    r"^(?:時[間间]範[圍围]|时间范围)?\s*(?:Time Range)?\s*[:：]?\s*"
    r"(\d{2} [A-Z][a-z]{2} \d{4})\s*(?:[–—~～-]|至|to)\s*"
    r"(\d{2} [A-Z][a-z]{2} \d{4})$"
)
TYPE_LABELS = {"Transaction Type", "交易類型", "交易类型",
               "交易類型 Transaction Type", "交易类型 Transaction Type"}
ALL_TYPES = {"All Types", "全部類型", "全部类型", "全部類型 All Types", "全部类型 All Types"}


def declared_coverage(lines):
    """Read the declared interval of an export that includes all transaction types."""
    labels = [" ".join(line.split()) for line in lines]
    if not any(label in TYPE_LABELS and any(value in ALL_TYPES for value in labels[i+1:i+3])
               for i, label in enumerate(labels)):
        return ()
    for i, line in enumerate(labels):
        if not any(label in line for label in ("Time Range", "時間範圍", "时间范围")):
            continue
        match = RANGE_RE.fullmatch(line)
        if match is None and i + 1 < len(labels):
            match = RANGE_RE.fullmatch(f"{line} {labels[i + 1]}")
        if match is not None:
            try:
                start, end = (datetime.strptime(value, "%d %b %Y").date()
                              for value in match.groups())
            except ValueError:
                return ()
            return ((start, end),) if start <= end else ()
    return ()


def parse_lines(lines, funding_account, filepath, config=None):
    """从 PDF 文本行中解析交易；返回 (entries, start, end)"""
    from importers.rules import classify
    entries = []
    dates = []
    i, n = 0, len(lines)
    while i < n:
        if DATE_RE.match(lines[i]) and i + 1 < n and TIME_RE.match(lines[i + 1]):
            date = datetime.strptime(lines[i], "%d %b %Y").date()
            time_s = lines[i + 1]
            j = i + 2
            serials = []
            while j < n and SERIAL_RE.match(lines[j]):
                serials.append(lines[j])
                j += 1
            tx_type = lines[j] if j < n else ""
            j += 1
            if j < n and lines[j].lower() in TYPE_EN:
                j += 1
            merchant_parts = []
            while j < n and not AMOUNT_RE.match(lines[j]) and not DATE_RE.match(lines[j]):
                merchant_parts.append(lines[j])
                j += 1
            m = AMOUNT_RE.match(lines[j]) if j < n else None
            if m is None:
                # 没找到金额行，跳过该块并提示
                print(f"[alipayhk] 无法解析 {date} 附近的交易块，请人工核对", file=sys.stderr)
                i += 1
                continue
            sign, ccy, num = m.groups()
            units = amount.Amount(D(num.replace(",", "")), ccy)
            if sign == "-":
                units = -units

            meta = data.new_metadata(filepath, i)
            meta["payment_method"] = "AlipayHK"
            meta["time"] = time_s
            if serials:
                meta["serial"] = serials[0]
            tags = set()
            if "退款" in tx_type:
                tags.add("refund")

            if sign == "+":
                other = "Income:Uncategorized"
            else:
                other = "Expenses:Uncategorized"

            payee = " ".join(merchant_parts).strip() or None
            if config is not None:
                other = classify(config, tx_type, payee, other,
                                  month=date.strftime("%Y-%m"), direction="in" if sign == "+" else "out")
            entries.append(
                data.Transaction(
                    meta=meta,
                    date=date,
                    flag="*",
                    payee=payee,
                    narration=tx_type,
                    tags=tags,
                    links=data.EMPTY_SET,
                    postings=[
                        data.Posting(funding_account, units, None, None, None, None),
                        data.Posting(other, None, None, None, None, None),
                    ],
                )
            )
            dates.append(date)
            i = j + 1
        else:
            i += 1
    start = min(dates) if dates else None
    end = max(dates) if dates else None
    return entries, start, end


class Importer(BaseImporter):
    def __init__(self, config) -> None:
        self.config = config
        self.end = None
        self._coverage_by_file = {}

    def coverage_for(self, filepath):
        return self._coverage_by_file.get(str(filepath), ())

    def identify(self, filepath: str) -> bool:
        if not filepath.lower().endswith(".pdf"):
            return False
        try:
            doc = statement_pdf.open(filepath)
        except Exception:
            return False
        if doc.is_encrypted:
            return False
        text = "".join(page.get_text("text") for page in doc)
        return "AlipayHK" in text and (
            "交易記錄證明" in text or "Transaction Statement" in text
        )

    def account(self, filepath: str) -> str:
        return self.config["importers"]["alipayhk"]["funding_account"]

    def date(self, filepath: str):
        return self.end

    def extract(self, filepath: str, existing=None):
        key = str(filepath)
        self._coverage_by_file.pop(key, None)
        with statement_pdf.open(filepath) as doc:
            pages = [[line.strip() for line in page.get_text("text").splitlines()
                      if line.strip()] for page in doc]
        lines = [line for page in pages for line in page]
        funding = self.config["importers"]["alipayhk"]["funding_account"]
        assert funding, "请在资产来源中选择这份 AlipayHK 账单所属的钱包"
        entries, start, self.end = parse_lines(
            lines, funding, filepath, config=self.config
        )
        coverage = declared_coverage(pages[0]) if pages else ()
        if coverage and start is not None:
            left, right = coverage[0]
            if start < left or self.end > right:
                coverage = ()  # Source rows contradict the printed scope.
        self._coverage_by_file[key] = coverage
        return entries
