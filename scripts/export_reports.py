""
import os
import sys
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_ROOT))
ROOT = Path(os.environ.get("LEDGER_ROOT") or CODE_ROOT)

from config.policy import currencies_of, eq_tech_of, report_default_currencies
from core import accounting_version
from core.adapters.beancount_read import read_ledger
from core.statement_models import full_month
from core.report_model import (
    BS_ASSET_ORDER, BS_CASH_L1, BS_LIAB_ORDER, IS_EXPENSE_ORDER, IS_INCOME_ORDER,
    ROOT_CN, account_balances, bs_asset_group,
)
from scripts.statement_sheets import (
    balance_sheet_sheet, balance_sheet_xlsx, cashflow_sheet, cashflow_xlsx,
    income_sheet, income_xlsx, notes_xlsx,
)
from scripts import statement_sheets


CCYS = report_default_currencies()

def journal_sheet(ws, journal, currencies=None):
    selected = journal.currencies if currencies is None else currencies
    return statement_sheets.journal_sheet(ws, journal, CCYS if selected is None else selected)


def journal_xlsx(journal, path, currencies=None):
    selected = journal.currencies if currencies is None else currencies
    return statement_sheets.journal_xlsx(journal, path, CCYS if selected is None else selected)


def build_models(entries, month, root=None):
    """一个月份的四张表模型（Excel 与 JSON 的同一份口径来源）。

    `root` 缺省 = 模块级 `ROOT`（= 本进程的 LEDGER_ROOT）。币种表与
    外币折算技术科目都按本次 root 读取，模型保存币种表供渲染器使用。
    """
    root = ROOT if root is None else Path(root)
    currencies = tuple(currencies_of(root))
    return full_month(entries, month, currencies, eq_tech_of(root), accounting_version.of_root(root))


def main():
    month = sys.argv[1] if len(sys.argv) > 1 else "2026-07"
    suffix = sys.argv[2] if len(sys.argv) > 2 else ""
    outdir = ROOT / "exports" / month
    outdir.mkdir(parents=True, exist_ok=True)
    entries, _ = read_ledger(ROOT)
    m = build_models(entries, month)
    print("折算率(期末):", {k: f"{float(v):.4f}" for k, v in m["rates"].items()})
    print("折算率(期初):", {k: f"{float(v):.4f}" for k, v in m["rates_open"].items()})

    tag = f"{month}{suffix}"
    journal_xlsx(m["journal"], outdir / f"序时账_{tag}.xlsx")
    balance_sheet_xlsx(m["bs"], outdir / f"资产负债表_{tag}.xlsx")
    income_xlsx(m["is"], outdir / f"利润表_{tag}.xlsx")
    cashflow_xlsx(m["cf"], outdir / f"现金流量表_{tag}.xlsx")
    # 附注与三大表同期出具（口径唯一实现在 core/notes.py，网页同源）
    from core import notes as notes_mod
    from core.composition.ledger_queries import queries
    notes_xlsx(notes_mod.build(ROOT, month, entries, files=queries.report_files), outdir / f"附注_{tag}.xlsx")
    for f in sorted(outdir.glob(f"*_{tag}.xlsx")):
        print(f)


if __name__ == "__main__":
    main()
