""













import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.journal.core import data

from importers import alipayhk, hsbc_pdf, za
from tests.fixtures import build_pdfs as bp

FIXTURES = Path(__file__).parent / "fixtures"
HSBC_PDF = str(FIXTURES / "hsbc_sample.pdf")
ZA_PDF = str(FIXTURES / "za_sample.pdf")
ALIPAYHK_PDF = str(FIXTURES / "alipayhk_sample.pdf")




SANDBOX_CONFIG = {
    "unknown_expense_account": "Expenses:Uncategorized",
    "unknown_income_account": "Income:Uncategorized",
    "detail_mappings": [],
    "importers": {
        "hsbc_pdf": {
            "account": bp.FAKE_HSBC_ACCOUNT,
        },
        "za": {
            "account": bp.FAKE_ZA_ACCOUNT,
            "own_transfer_map": {bp.FAKE_OWN_TRANSFER_TAIL: bp.FAKE_HSBC_ACCOUNT},
            "mirror_keywords": bp.FAKE_MIRROR_KEYWORDS,
        },
        "alipayhk": {
            "funding_account": bp.FAKE_ZA_ACCOUNT,
        },
    },
}


def _tx(entries):
    return [e for e in entries if isinstance(e, data.Transaction)]


def _bal(entries):
    return [e for e in entries if isinstance(e, data.Balance)]


# ════════════════════════════════════════════════════════════════
# HSBC One PDF
# ════════════════════════════════════════════════════════════════


def test_hsbc_identify():
    imp = hsbc_pdf.Importer(SANDBOX_CONFIG)
    assert imp.identify(HSBC_PDF)
    # 非 PDF / 无关文件不应误识别
    assert not imp.identify(ZA_PDF)


def test_hsbc_extract_pins_transactions_dates_amounts_and_accounts():
    imp = hsbc_pdf.Importer(SANDBOX_CONFIG)
    assert imp.identify(HSBC_PDF)
    entries = imp.extract(HSBC_PDF)
    txns = _tx(entries)

    # 全部银行事实保留；持有人姓名不是另一份已导入账单的证据。
    assert len(txns) == 4

    rebate, incoming, purchase, wire = txns
    assert str(incoming.date) == "2026-08-05"
    assert str(incoming.postings[0].units) == "200.00 HKD"
    assert incoming.postings[1].account == "Income:Uncategorized"

    assert str(rebate.date) == "2026-08-03"
    assert rebate.postings[0].account == bp.FAKE_HSBC_ACCOUNT
    assert str(rebate.postings[0].units) == "50.00 HKD"
    # CASH REBATE 关键词特判 → Income:HK:CashRebate（不经 classify()）
    assert rebate.postings[1].account == "Income:HK:CashRebate"

    assert str(purchase.date) == "2026-08-10"
    assert str(purchase.postings[0].units) == "-150.00 HKD"
    # 无关键词命中 → classify() 兜底未分类
    assert purchase.postings[1].account == "Expenses:Uncategorized"

    assert str(wire.date) == "2026-08-12"
    assert str(wire.postings[0].units) == "20.00 USD"
    assert wire.postings[1].account == "Income:Uncategorized"


def test_hsbc_holder_name_incoming_is_retained():
    """即使完整持有人姓名出现，也保留资金腿，等待分类或跨账单匹配。"""
    imp = hsbc_pdf.Importer(SANDBOX_CONFIG)
    entries = imp.extract(HSBC_PDF)
    narrations = [t.narration for t in _tx(entries)]
    assert "TRANSFER FROM JOHN SMITH" in narrations


def test_hsbc_assertion_per_currency_at_statement_date_plus_one():
    """双币种段（HKD 主账户 + Foreign Currency Savings/USD）各自一条期末
    balance 断言，日期为结单日次日。"""
    imp = hsbc_pdf.Importer(SANDBOX_CONFIG)
    entries = imp.extract(HSBC_PDF)
    balances = _bal(entries)
    assert len(balances) == 2

    by_ccy = {b.amount.currency: b for b in balances}
    assert set(by_ccy) == {"HKD", "USD"}
    for b in balances:
        assert str(b.date) == "2026-08-06"
        assert b.account == bp.FAKE_HSBC_ACCOUNT
    assert str(by_ccy["HKD"].amount) == "10100.00 HKD"
    assert str(by_ccy["USD"].amount) == "520.00 USD"


def test_hsbc_layout_drift_sentinel(tmp_path):
    """移动后的取款和结余落在同一列，整份应拒绝，不能只保留其余三笔。"""
    drifted_path = tmp_path / "hsbc_drift.pdf"
    bp.build_hsbc_pdf(drifted_path, drift_withdraw_x=30)
    base_txns = _tx(hsbc_pdf.Importer(SANDBOX_CONFIG).extract(HSBC_PDF))
    assert len(base_txns) == 4
    purchase = next(t for t in base_txns if t.narration == "TESTMART FIXTURE PURCHASE")
    assert str(purchase.postings[0].units) == "-150.00 HKD"
    with pytest.raises(ValueError, match="同一金额列"):
        hsbc_pdf.Importer(SANDBOX_CONFIG).extract(str(drifted_path))


# ════════════════════════════════════════════════════════════════
# ZA Bank PDF
# ════════════════════════════════════════════════════════════════


def test_za_identify():
    imp = za.Importer(SANDBOX_CONFIG)
    assert imp.identify(ZA_PDF)
    assert not imp.identify(HSBC_PDF)


def test_za_extract_pins_transactions_dates_amounts_and_accounts():
    imp = za.Importer(SANDBOX_CONFIG)
    assert imp.identify(ZA_PDF)
    entries = imp.extract(ZA_PDF)
    txns = _tx(entries)

    # 五笔原始流水全部保留，即使旧配置仍传入镜像关键词。
    assert len(txns) == 5
    by_date = {str(t.date): t for t in txns}
    assert set(by_date) == {"2026-08-06", "2026-08-07", "2026-08-08", "2026-08-09", "2026-08-10"}

    salary = by_date["2026-08-06"]
    assert str(salary.postings[0].units) == "5000.00 HKD"
    assert salary.postings[1].account == "Income:HK:Salary"

    purchase = by_date["2026-08-07"]
    assert str(purchase.postings[0].units) == "-1200.00 HKD"
    assert purchase.postings[1].account == "Expenses:Uncategorized"



    transfer = by_date["2026-08-09"]
    assert transfer.narration == "PAYMENT TO SOME MERCHANT 9999"
    assert str(transfer.postings[0].units) == "-100.00 USD"
    assert transfer.postings[1].account == "Expenses:Uncategorized"
    assert not transfer.meta.get('own_transfer_target')

    dividend = by_date["2026-08-10"]
    assert str(dividend.postings[0].units) == "50.00 CNY"
    assert dividend.postings[1].account == "Income:HK:Dividends"


def test_za_mirror_keyword_transaction_is_retained():
    """关键词不能代替钱包凭证。"""
    imp = za.Importer(SANDBOX_CONFIG)
    entries = imp.extract(ZA_PDF)
    narrations = [t.narration for t in _tx(entries)]
    assert narrations.count("FAKEALIPAY PAYMENT") == 1


def test_za_balance_assertions_aggregate_by_currency_across_subtables():
    ""

    imp = za.Importer(SANDBOX_CONFIG)
    entries = imp.extract(ZA_PDF)
    balances = _bal(entries)
    assert len(balances) == 3

    by_ccy = {b.amount.currency: b for b in balances}
    assert set(by_ccy) == {"HKD", "USD", "CNY"}
    for b in balances:
        assert str(b.date) == "2026-08-06"
        assert b.account == bp.FAKE_ZA_ACCOUNT
    assert str(by_ccy["HKD"].amount) == "15500.00 HKD"
    assert str(by_ccy["USD"].amount) == "400.00 USD"
    assert str(by_ccy["CNY"].amount) == "850.00 CNY"


def test_za_layout_drift_sentinel(tmp_path):
    """把存入挪到取款列，方向和结余冲突时拒绝整份。"""
    drifted_path = tmp_path / "za_drift.pdf"
    bp.build_za_pdf(drifted_path, drift_deposit_x=30)
    base_txns = _tx(za.Importer(SANDBOX_CONFIG).extract(ZA_PDF))
    base_dividend = next(t for t in base_txns if t.narration == "Dividend ABC Corp")
    assert str(base_dividend.postings[0].units) == "50.00 CNY"
    with pytest.raises(ValueError, match="流水与结余不符"):
        za.Importer(SANDBOX_CONFIG).extract(str(drifted_path))


# ════════════════════════════════════════════════════════════════
# AlipayHK PDF
# ════════════════════════════════════════════════════════════════


def test_alipayhk_identify():
    imp = alipayhk.Importer(SANDBOX_CONFIG)
    assert imp.identify(ALIPAYHK_PDF)
    assert not imp.identify(HSBC_PDF)


def test_alipayhk_extract_pins_transactions_dates_amounts_and_tags():
    imp = alipayhk.Importer(SANDBOX_CONFIG)
    assert imp.identify(ALIPAYHK_PDF)
    entries = imp.extract(ALIPAYHK_PDF)
    txns = _tx(entries)

    assert len(txns) == 2
    pay, refund = txns

    assert str(pay.date) == "2026-07-26"
    assert pay.payee == "TESTMART FIXTURE"
    assert str(pay.postings[0].units) == "-87.43 HKD"
    assert pay.postings[0].account == bp.FAKE_ZA_ACCOUNT
    assert pay.postings[1].account == "Expenses:Uncategorized"
    assert pay.tags == set()

    assert str(refund.date) == "2026-07-13"
    assert refund.payee == "SOME MERCHANT B"
    assert str(refund.postings[0].units) == "942.05 HKD"
    # 原费用类别未知的正向退款按资金方向待分类；保留退款标签，与纯文本测试同口径。
    assert refund.postings[1].account == "Income:Uncategorized"
    assert "refund" in refund.tags


def test_alipayhk_layout_drift_sentinel(tmp_path):
    """把商户名与金额合并进同一物理行（模拟结单换版式后两个字段被排进
    同一行），AMOUNT_RE 的整行锚定匹配落空，parse_lines 判定该块"无法
    解析"而整笔跳过——笔数从 2 降到 1，证明测试真的在盯行序而非坐标。"""
    drifted_path = tmp_path / "alipayhk_drift.pdf"
    bp.build_alipayhk_pdf(drifted_path, merge_merchant_amount=True)

    base_txns = _tx(alipayhk.Importer(SANDBOX_CONFIG).extract(ALIPAYHK_PDF))
    drift_txns = _tx(alipayhk.Importer(SANDBOX_CONFIG).extract(str(drifted_path)))

    assert len(base_txns) == 2
    assert len(drift_txns) == 1
    assert drift_txns[0].payee == "SOME MERCHANT B"  # 被合并的那笔（支付）消失


# ════════════════════════════════════════════════════════════════
# 生成确定性（同一环境内：同脚本同输出）
# ════════════════════════════════════════════════════════════════


def test_generation_is_byte_deterministic(tmp_path):
    """同一环境（同一 PyMuPDF 版本）下两次生成应逐字节相同——PDF 里不嵌
    时间戳/随机 ID（build_pdfs.py 用 no_new_id=1 + 清空 metadata 做到）。
    跨环境（不同 PyMuPDF 版本，/Producer 字符串不同）不保证字节相同，
    本测试只覆盖"同环境"这一条，符合任务里"钉不死就比语义"的降级路径。
    """
    for builder, name in [
        (bp.build_hsbc_pdf, "hsbc"),
        (bp.build_za_pdf, "za"),
        (bp.build_alipayhk_pdf, "alipayhk"),
    ]:
        p1 = tmp_path / f"{name}_1.pdf"
        p2 = tmp_path / f"{name}_2.pdf"
        builder(p1)
        builder(p2)
        assert p1.read_bytes() == p2.read_bytes()
