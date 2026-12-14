""

import csv
import io
from pathlib import Path
import sys

import pytest
from core.journal.core.number import D

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from china_bean_importers.beangulp.alipay_mobile import Importer as VendorAlipay  # noqa: E402
from importers import alipay_cn, diagnose  # noqa: E402


CONFIG = {
    "card_accounts": {"Assets:CN": {"Synthetic": ["0528"]}},
    "detail_mappings": [],
    "unknown_expense_account": "Expenses:Uncategorized",
    "unknown_income_account": "Income:Uncategorized",
    "importers": {"alipay": {
        "account": "Assets:CN:Alipay", "huabei_account": "Liabilities:CN:Huabei",
        "yuebao_account": "Assets:CN:Yuebao", "category_mapping": {},
        "red_packet_income_account": "Income:Gift",
        "red_packet_expense_account": "Expenses:Gift",
    }},
}
HEADER = ["交易时间", "交易分类", "交易对方", "对方账号", "商品说明", "收/支",
          "金额", "收/付款方式", "交易状态", "交易订单号", "商家订单号", "备注"]


def order(**fields):
    row = dict(zip(HEADER, [
        "2026-04-08 09:00:00", "酒店旅游", "合成旅店", "synthetic@example.invalid",
        "合成客房", "不计收支", "23.45", "", "交易关闭",
        "SYNTHETIC-ORDER", "SYNTHETIC-MERCHANT-ORDER", "",
    ]))
    row.update(fields)
    return row


def source(tmp_path, rows, name="alipay.csv"):
    buf = io.StringIO()
    buf.write("支付宝电子客户回单\n")
    writer = csv.writer(buf)
    writer.writerow(HEADER)
    writer.writerows([[row[h] for h in HEADER] for row in rows])
    path = tmp_path / name
    path.write_text(buf.getvalue(), encoding="gbk")
    return path


def extract(path, cls=alipay_cn.Importer):
    imp = cls(CONFIG)
    assert imp.identify(str(path))
    return imp.extract(str(path), [])


@pytest.mark.parametrize("cls", [VendorAlipay, alipay_cn.Importer])
@pytest.mark.parametrize("payment", ["", " \t "])
def test_closed_nonfunding_hotel_orders_are_counted_without_cash_or_source_edits(
        tmp_path, capsys, cls, payment):
    rows = [order(**{"收/付款方式": payment}), order(**{
        "交易时间": "2027-02-03 17:00:00", "交易对方": "另一合成商家",
        "商品说明": "另一合成商品", "金额": "71.09", "交易订单号": "OTHER-ORDER",
    })]
    path = source(tmp_path, rows)
    before = path.read_bytes()
    assert extract(path, cls) == []
    assert path.read_bytes() == before
    out = capsys.readouterr()
    assert out.out == ""
    assert "已忽略 2 条无资金收付的关闭订单" in out.err
    assert "原始账单已保留" in out.err
    for row in rows:
        for key in ("交易时间", "交易对方", "对方账号", "商品说明", "金额", "交易订单号"):
            assert row[key] not in out.err


def comparable(entry):
    return entry._replace(meta={k: v for k, v in entry.meta.items()
                                if k not in {"filename", "lineno"}})


def test_paid_closed_and_linked_refunds_and_distinct_success_are_unchanged(tmp_path):
    retained = []
    for i in range(3):
        retained.append(order(**{
            "交易订单号": f"PAID-{i}", "商家订单号": f"MERCHANT-{i}",
            "收/支": "支出", "收/付款方式": "Mastercard(0528)",
        }))
        retained.append(order(**{
            "交易订单号": f"REFUND-PAID-{i}", "商家订单号": f"MERCHANT-{i}",
            "交易分类": "退款", "交易状态": "退款成功", "商品说明": "退款-合成客房",
            "收/付款方式": "Mastercard(0528)",
        }))
    # 同金额、商户、商品但不同订单的成功支付必须保留。
    retained.append(order(**{
        "交易订单号": "DISTINCT-SUCCESS", "商家订单号": "DISTINCT-MERCHANT",
        "收/支": "支出", "交易状态": "交易成功", "收/付款方式": "Mastercard(0528)",
    }))
    baseline = extract(source(tmp_path, retained, "paid.csv"))
    mixed = extract(source(tmp_path, [order(), *retained], "mixed.csv"))
    assert [comparable(e) for e in mixed] == [comparable(e) for e in baseline]
    assert len(mixed) == 7
    assert [e.postings[0].units.number for e in mixed] == [
        D("-23.45"), D("23.45"), D("-23.45"), D("23.45"),
        D("-23.45"), D("23.45"), D("-23.45")]
    assert all(e.postings[0].account == "Assets:CN:Synthetic:0528" for e in mixed)


@pytest.mark.parametrize("direction", ["支出", "收入"])
@pytest.mark.parametrize("payment", ["余额", "Mastercard(0528)"])
def test_closed_status_does_not_drop_explicit_funding(direction, payment, tmp_path):
    got = extract(source(tmp_path, [order(**{"收/支": direction, "收/付款方式": payment})]))
    assert len(got) == 1
    assert got[0].postings[0].units.number == D("-23.45" if direction == "支出" else "23.45")


@pytest.mark.parametrize("fields", [
    {"交易分类": "未知分类"},
    {"交易分类": "日用百货"},
    {"交易分类": "转账红包"},
    {"交易分类": "信用借还"},
    {"收/支": "其他"},
    {"交易状态": "交易成功"},
    {"交易状态": "解冻成功"},
])
def test_only_confirmed_shape_can_be_ignored_other_unfunded_unknowns_fail(fields, tmp_path):
    with pytest.raises(ValueError, match="无法确定收付款方向.*收付款方式"):
        extract(source(tmp_path, [order(**fields)]))


@pytest.mark.parametrize("semantic", ["转账", "划转", "还款", "充值", "提现", "转入",
                                      "转出", "冻结", "解冻", "代付", "亲情卡", "红包"])
def test_funding_semantics_in_description_prevent_ignoring(semantic, tmp_path):
    with pytest.raises(ValueError, match="无法确定收付款方向"):
        extract(source(tmp_path, [order(**{"商品说明": f"合成{semantic}记录"})]))


@pytest.mark.parametrize("semantic", ["退款", "转账", "还款", "充值", "提现"])
def test_funding_semantics_in_remark_prevent_ignoring(semantic, tmp_path):
    with pytest.raises(ValueError, match="无法确定收付款方向"):
        extract(source(tmp_path, [order(**{"备注": f"合成{semantic}记录"})]))


@pytest.mark.parametrize("fields", [
    {"商品说明": "退款-合成客房"},
    {"交易状态": "退款成功"},
    {"商品说明": "余额宝-转出到余额"},
    {"商品说明": "余额宝-单次转入"},
    {"交易对方": "花呗", "商品说明": "合成还款"},
])
def test_already_recognized_money_flows_are_not_skipped(fields, tmp_path):
    assert len(extract(source(tmp_path, [order(**fields)]))) == 1


def test_existing_unknown_direction_with_explicit_wallet_is_preserved(tmp_path):
    got = extract(source(tmp_path, [order(**{
        "交易分类": "未知分类", "收/付款方式": "余额",
    })]))
    assert len(got) == 1
    assert "confirmation-needed" in got[0].tags
    assert got[0].postings[0].account == "Assets:CN:Alipay"


def test_ambiguous_unfunded_record_diagnoses_parse_failed_without_private_fields(tmp_path):
    row = order(**{"交易分类": "未知分类"})
    path = source(tmp_path, [row])
    result = diagnose.diagnose_file(
        path, [("alipay_cn", alipay_cn.Importer(CONFIG), alipay_cn.VERSION)], CONFIG)
    assert result["recognized"] and result["code"] == "parse_failed"
    assert "无法确定收付款方向" in result["log"]
    assert "_entries" not in result
    for key in ("交易对方", "对方账号", "金额", "交易订单号"):
        assert row[key] not in result["log"]


def test_skipped_only_file_diagnoses_ok_and_count_resets_per_extract(tmp_path, capsys):
    path = source(tmp_path, [order()])
    imp = alipay_cn.Importer(CONFIG)
    assert imp.identify(str(path))
    assert imp.extract(str(path), []) == []
    assert imp.extract(str(path), []) == []
    assert capsys.readouterr().err.count("已忽略 1 条无资金收付的关闭订单") == 2
    result = diagnose.diagnose_file(path, [("alipay_cn", imp, alipay_cn.VERSION)], CONFIG)
    assert result["code"] == "ok" and result["_entries"] == []


@pytest.mark.parametrize("treatment, amount, target, expected", [
    ("capitalize", "500", "Expenses:Food", "Assets:FixedAssets:Cost"),
    ("capitalize", "499.99", "Expenses:Food", "Expenses:Food"),
    ("expense", "900", "Expenses:Food", "Expenses:Food"),
    ("capitalize", "500", "Expenses:Shopping", "Assets:FixedAssets:Cost"),
])
def test_alipay_merchant_cannot_hide_purchase(tmp_path, treatment, amount, target, expected):
    config = {**CONFIG, "_policy_changes": {"genesis": None, "amendments": []},
              "_policy": {"fixed_assets": {"treatment": treatment, "capitalize_min": {"CNY": 500},
                                           "capitalize_sources": ["Expenses:Uncategorized", "Expenses:Shopping"]}},
              "_rules": [{"keywords": ["合成旅店"], "account": target, "priority": 1, "effective_from": None}]}
    path = source(tmp_path, [order(**{"收/支": "支出", "金额": amount, "收/付款方式": "余额", "交易状态": "交易成功"})])
    importer = alipay_cn.Importer(config)
    assert importer.identify(str(path))
    txn, = importer.extract(str(path), [])
    assert txn.postings[1].account == expected
    assert ("durable" in txn.tags) == expected.startswith("Assets:")
