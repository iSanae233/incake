""














from core.contracts.importer_versions import IMPORTER_VERSIONS

VERSION = IMPORTER_VERSIONS["za"]

import re
import sys
from datetime import datetime, timedelta

from core.adapters import statement_pdf
from core.journal.core import amount, data
from core.journal.core.number import D
from importers.ingestion import Importer as BaseImporter

from importers.bank_transfers import incoming_transfer, own_target, wise_transfer
from importers.rules import classify

DATE_RE = re.compile(r"^\d{2} [A-Z][a-z]{2} \d{4}$")
CCY_RE = re.compile(r"([A-Z]{3})[\u3400-\u9fff]*")
CHINESE_COLUMN_HEADER = "日期收支详情存入支出结余"
WISE_LOCAL_TRANSFER = re.compile(
    r"Local transfer\s+(?:本地轉賬|本地转账)\s+Wise Payments Limited\s+[0-9]+\*{4}[0-9]+",
    re.IGNORECASE | re.ASCII,
)

X_DATE_MAX = 112
X_DETAIL_MAX = 340
X1_DEPOSIT_MAX = 415
X1_WITHDRAW_MAX = 495

SECTIONS = [
    ("Foreign-Currency Savings", None),
    ("HKD Savings Pot", "HKD"),
    ("High-Rate Pot", "HKD"),
    ("HKD Savings", "HKD"),
]


def cluster_lines(words):
    rows = []
    for w in sorted(words, key=lambda w: (w[1], w[0])):
        if rows and abs(w[1] - rows[-1][0]) < 3:
            rows[-1][1].append(w)
        else:
            rows.append([w[1], [w]])
    return [sorted(r[1], key=lambda w: w[0]) for r in rows]


def currency_header(row):
    """A currency and its optional CJK label occupy only the date column.

    Text runs may touch or be split. A ticker in the details column or a
    numeric reference in the margin must not change the denomination.
    """
    if row and all(w[2] <= X_DATE_MAX for w in row):
        match = CCY_RE.fullmatch("".join(w[4] for w in row))
        if match:
            return match[1]
    return None


class Importer(BaseImporter):
    def __init__(self, config) -> None:
        self.config = config
        self.end = None

    def identify(self, filepath: str) -> bool:
        if not filepath.lower().endswith(".pdf"):
            return False
        try:
            doc = statement_pdf.open(filepath)
        except Exception:
            return False
        if doc.is_encrypted:
            return False
        text = doc[0].get_text("text")
        return "CONSOLIDATED MONTHLY STATEMENT" in text and "ZA Bank" in text

    def account(self, filepath: str) -> str:
        from core.statement_ownership import statement_account
        return statement_account(self.config, "za", filepath, self.config["importers"]["za"]["account"])

    def date(self, filepath: str):
        return self.end

    def extract(self, filepath: str, existing=None):
        cfg = self.config["importers"]["za"]
        account = self.account(filepath)
        # 实例层（core/instance_config）：没有、或不止一个众安实例时为空——
        # 明确报错，不再像占位年代那样静默记进不存在的科目（坑 188）
        assert account, ("判不出这份众安结单记进哪个账户："
                         "资产来源里没有众安账户，或有不止一个")
        own_map = cfg.get("own_transfer_map", {})

        doc = statement_pdf.open(filepath)
        if m := re.search(
            r"Statement Date [^:]*:\s*(\d{1,2} [A-Z][a-z]{2} \d{4})",
            doc[0].get_text("text"),
        ):
            self.end = datetime.strptime(m[1], "%d %b %Y").date()

        entries = []
        openings, closings, running = {}, {}, {}
        section = None
        currency = "HKD"

        pending = None  # dict(date, details, dep, wd)

        def flush():
            nonlocal pending
            if pending is None:
                return
            tx = pending
            pending = None
            dep, wd = tx["dep"], tx["wd"]
            if (dep is None) == (wd is None):
                raise statement_pdf.StatementPDFError("众安交易缺少明确的收支方向。")
            details = " ".join(tx["details"]).strip()
            ccy = tx["ccy"]

            from importers.alipayhk_reconcile import is_alipay
            alipay_cash = is_alipay(details)

            units = amount.Amount(dep if dep is not None else -wd, ccy)
            key = tx["section"], ccy
            if key in running:
                running[key] += units.number
            if tx["balance"] is not None:
                if key in running and running[key] != tx["balance"]:
                    raise statement_pdf.StatementPDFError("众安流水与结余不符。")
                running[key] = closings[key] = tx["balance"]
            else:
                # A previous row's balance cannot stand in for a missing closing.
                closings.pop(key, None)
            meta = data.new_metadata(filepath, tx["lineno"])
            meta["payment_method"] = "ZA Bank"
            if dep is None and wd > 0:
                if WISE_LOCAL_TRANSFER.fullmatch(details):
                    meta["za_transfer_payee"] = "Wise Payments Limited"
                elif wise_transfer(details):
                    meta["transfer_recipient"] = "wise"
                elif target := own_target(details, account, own_map, providers=self.config.get("bank_providers")):
                    meta["own_transfer_target"] = target
            elif wd is None and dep > 0 and incoming_transfer(details):
                meta["bank_transfer_receipt"] = True

            if meta.get("own_transfer_target") or meta.get("transfer_recipient") or meta.get("za_transfer_payee"):
                other = "Expenses:Uncategorized"
            else:
                low = details.lower()
                if "salary" in low or "代发工资" in details:
                    other = "Income:HK:Salary"
                elif "interest" in low or "活期利息" in details:
                    other = "Income:HK:Interest"
                elif "dividend" in low or "股票分红" in details:
                    other = "Income:HK:Dividends"
                elif dep is not None and ("reversal" in low or "冲正" in details
                                          or (alipay_cash and "refund" in low)):
                    other = "Income:Uncategorized"
                elif dep is not None:
                    other = classify(
                        self.config, details, "", "Income:Uncategorized",
                        month=tx["date"].strftime("%Y-%m"), direction="in",
                    )
                else:
                    other = classify(
                        self.config, details, "", "Expenses:Uncategorized",
                        month=tx["date"].strftime("%Y-%m"), direction="out",
                    )

            entries.append(
                data.Transaction(
                    meta=meta,
                    date=tx["date"],
                    flag="*",
                    payee=None,
                    narration=details,
                    tags=({"refund"} if alipay_cash and dep is not None
                          and "refund" in details.lower() else set()),
                    links=data.EMPTY_SET,
                    postings=[
                        data.Posting(account, units, None, None, None, None),
                        data.Posting(other, None, None, None, None, None),
                    ],
                )
            )

        # PDF has no printed row numbers. Count visual text lines continuously
        # across pages, including headers, footers, and continuation lines.
        lineno = 0
        for page in doc:
            in_table = False
            for row in cluster_lines(page.get_text("words")):
                lineno += 1
                texts = [w[4] for w in row]
                joined = " ".join(texts)

                hit_section = None
                for name, ccy in SECTIONS:
                    if name in joined:
                        hit_section = (name, ccy)
                        break
                if hit_section and "%" not in joined:  # 摘要页的段名带百分比，跳过
                    if section != hit_section[0]:
                        flush()
                        section, currency = hit_section
                    in_table = False
                    continue
                if section == "Foreign-Currency Savings" and (code := currency_header(row)):
                    if currency != code:
                        flush()
                    currency = code
                    continue
                if (
                    "Deposit" in texts and "Withdrawal" in texts and "Balance" in texts
                    or "".join(texts) == CHINESE_COLUMN_HEADER
                ):
                    # 跳过英中两行重复表头，保留上一页尚未拼完的交易。
                    in_table = True
                    continue
                if (
                    "Important Notice" in joined
                    or "CONSOLIDATED MONTHLY" in joined
                    or "ZA Bank Limited" in joined
                    or "Cyberport" in joined
                    or "bank.za.group" in joined
                ):
                    if "Important Notice" in joined:
                        flush()
                    in_table = False
                    continue
                if not in_table:
                    continue

                words, amounts = statement_pdf.cash_columns(
                    row, X_DETAIL_MAX, (X1_DEPOSIT_MAX, X1_WITHDRAW_MAX), align_right=True)
                dep, wd, bal = [D(v) if v is not None else None for v in amounts]
                date_parts = [w[4] for w in words if w[0] < X_DATE_MAX]
                details = [w[4] for w in words if w[0] >= X_DATE_MAX]
                if not currency and any(v is not None for v in amounts):
                    raise statement_pdf.StatementPDFError("众安外币结单缺少可核实的币种。")

                date_str = " ".join(date_parts)
                detail_text = " ".join(details)

                if "Opening balance" in detail_text or "上期结余" in detail_text:
                    flush()
                    if dep is not None or wd is not None:
                        raise statement_pdf.StatementPDFError("众安期初结余列错位。")
                    if bal is not None:
                        key = section, currency
                        openings[key] = closings[key] = running[key] = bal
                    continue

                if DATE_RE.match(date_str):
                    flush()
                    pending = {
                        "date": datetime.strptime(date_str, "%d %b %Y").date(),
                        "lineno": lineno,
                        "details": details[:],
                        "dep": dep,
                        "wd": wd,
                        "ccy": currency,
                        "section": section,
                        "balance": bal,
                    }
                elif pending is not None:
                    pending["details"].extend(date_parts + details)
                    for field, value in (("dep", dep), ("wd", wd), ("balance", bal)):
                        if value is not None:
                            if pending[field] is not None:
                                raise statement_pdf.StatementPDFError("众安交易续行出现重复金额。")
                            pending[field] = value
                elif any(v is not None for v in amounts):
                    raise statement_pdf.StatementPDFError("众安金额行缺少交易日期。")
        flush()

        for (sec, ccy), v in openings.items():
            print(f"[ZA期初] {sec} {ccy} {v}", file=sys.stderr)
        by_ccy = {}
        for (sec, ccy), v in closings.items():
            print(f"[ZA期末] {sec} {ccy} {v}", file=sys.stderr)
            by_ccy[ccy] = by_ccy.get(ccy, D("0")) + v
        if self.end is not None:
            for ccy, v in sorted(by_ccy.items()):
                print(f"[ZA期末] {ccy} 合计 {v} → 自动断言 "
                      f"{self.end + timedelta(days=1)}", file=sys.stderr)
                entries.append(
                    data.Balance(
                        data.new_metadata(filepath, 0),
                        self.end + timedelta(days=1),
                        account,
                        amount.Amount(v, ccy),
                        None,
                        None,
                    )
                )

        return entries
