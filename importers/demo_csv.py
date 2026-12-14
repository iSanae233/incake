""




















from core.contracts.importer_versions import IMPORTER_VERSIONS

VERSION = IMPORTER_VERSIONS["demo_csv"]

from core.contracts.statement_csv import MARKER, MISMATCH, StatementError, cash_account, rows
from core.statement_ownership import statement_account
from datetime import date as _date
from pathlib import Path

from core.journal.core import amount, data
from core.journal.core.number import D
from importers.ingestion import Importer as BeangulpImporter

def _read_rows(filepath):
    return rows(Path(filepath).read_bytes())


class Importer(BeangulpImporter):
    """演示格式 CSV。identify 看首行标记，不看文件名——重命名不破识别。"""

    def __init__(self, config=None):
        self.config = config

    def identify(self, filepath: str) -> bool:
        if not filepath.lower().endswith(".csv"):
            return False
        try:
            with open(filepath, encoding="utf-8", errors="ignore") as f:
                return f.readline().strip() == MARKER
        except OSError:
            return False

    def account(self, filepath: str) -> str:
        if expected := statement_account(self.config, None, filepath):
            return expected
        for r in _read_rows(filepath):
            if (r.get("account") or "").strip():
                return r["account"].strip()
        return "Assets:Demo"

    def date(self, filepath: str):
        days = [r["date"] for r in _read_rows(filepath)
                if r.get("type") == "txn" and r.get("date")]
        return _date.fromisoformat(max(days)) if days else None

    def extract(self, filepath: str, existing=None):
        entries = []
        records = _read_rows(filepath)
        expected = statement_account(self.config, None, filepath)
        if expected and cash_account(records) != expected:
            raise StatementError(MISMATCH)
        for i, r in enumerate(records, start=2):
            kind = (r.get("type") or "").strip()
            acct = (r.get("account") or "").strip()
            ccy = (r.get("currency") or "CNY").strip()
            amt = D(str(r.get("amount") or "0"))
            day = _date.fromisoformat(r["date"])
            meta = data.new_metadata(filepath, i)
            if kind == "bal":
                entries.append(data.Balance(
                    meta, day, acct, amount.Amount(amt, ccy), None, None))
                continue
            if kind != "txn":
                continue
            counter = (r.get("counter") or "Expenses:Uncategorized").strip()
            meta["payment_method"] = "演示账单"
            if counter.startswith("Income:"):
                legs = [
                    data.Posting(acct, amount.Amount(amt, ccy),
                                 None, None, None, None),
                    data.Posting(counter, amount.Amount(-amt, ccy),
                                 None, None, None, None),
                ]
            else:
                legs = [
                    data.Posting(acct, amount.Amount(-amt, ccy),
                                 None, None, None, None),
                    data.Posting(counter, amount.Amount(amt, ccy),
                                 None, None, None, None),
                ]
            entries.append(data.Transaction(
                meta, day, "*", (r.get("payee") or "").strip(),
                (r.get("narration") or "").strip(),
                frozenset(), frozenset(), legs))

        # 大额资本化与真渠道同一条通道（policy.treatment 按分录月生效；
        # expense 口径下这一步是恒等变换）
        from importers.rules import capitalize_durables
        return capitalize_durables(entries, config=self.config)
