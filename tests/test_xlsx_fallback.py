""

















import datetime as dt
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

openpyxl = pytest.importorskip("openpyxl")

from core.journal.parser import printer  # noqa: E402
from china_bean_importers.common import xlsx_to_csv_text  # noqa: E402

from config.config import load_config  # noqa: E402

config = load_config(os.environ["LEDGER_ROOT"], None)
from importers import wechat_multi  # noqa: E402

HEADER = ["交易时间", "交易类型", "交易对方", "商品", "收/支", "金额(元)",
          "支付方式", "当前状态", "交易单号", "商户单号", "备注"]



SYNTH_TXNS = [
    [dt.datetime(2026, 7, 2, 8, 15, 3), "商户消费", "合成早餐店", "豆浆油条",
     "支出", 12.5, "零钱", "支付成功", "4200000000202607020000000001\t",
     "M000000000000000001\t", "/"],
    [dt.datetime(2026, 7, 3, 12, 0, 0), "微信红包", "合成好友甲", "/",
     "收入", 66, "/", "已存入零钱", "1000039901202607030000000000001\t",
     "/", "/"],
    [dt.datetime(2026, 7, 9, 19, 45, 59), "转账", "合成好友乙", "/",
     "支出", 300, "零钱", "对方已收钱", "1000050001202607090000000000001\t",
     "/", "/"],
    [dt.datetime(2026, 7, 15, 21, 5, 0), "商户消费", "合成超市", "日用品",
     "支出", 88.88, "零钱", "支付成功", "4200000000202607150000000002\t",
     "M000000000000000002\t", "/"],
    [dt.datetime(2026, 7, 20, 10, 30, 0), "转入零钱通-来自零钱", "/", "/",
     "/", 200, "零钱", "支付成功", "1000000000202607200000000000001\t",
     "/", "/"],
    [dt.datetime(2026, 7, 31, 23, 59, 59), "商户消费", "合成书店", "合成书名",
     "支出", 0.01, "零钱", "支付成功", "4200000000202607310000000003\t",
     "M000000000000000003\t", "/"],
]


def build_wechat_xlsx(path, txns=SYNTH_TXNS):
    ""
    wb = openpyxl.Workbook()
    ws = wb.active
    head = [
        "微信支付账单明细",
        "微信昵称：[合成测试号]",
        "起始时间：[2026-07-01 00:00:00] 终止时间：[2026-07-31 23:59:59]",
        "导出类型：[全部]",
        "导出时间：[2026-08-01 09:00:00]",
        "",
        f"共{len(txns)}笔记录",
        "收入：1笔 66.00元",
        "支出：4笔 401.39元",
        "中性交易：1笔 200.00元",
        "注：",
        "1. 充值/提现/理财通购买/零钱通存取/信用卡还款等交易，将计入中性交易",
        "2. 本明细仅展示当前账单中的交易，不包括已删除的记录",
        "3. 本明细仅供个人对账使用",
        "",
        "",
        "----------------------微信支付账单明细列表--------------------",
    ]
    for line in head:
        ws.append([line] if line else [])
    ws.append(HEADER)
    for t in txns:
        ws.append(list(t))
    wb.save(path)
    return path


def _render(entries):
    return "".join(printer.format_entry(e) for e in entries)


def _extract(path):
    imp = wechat_multi.Importer(config, "wechat-main", "Assets:CN:WeChat:Main")
    assert imp.identify(str(path))
    return imp.full_content, _render(imp.extract(str(path)))


def _block_pandas(monkeypatch):
    """沙箱：`import pandas` 必然 ImportError（sys.modules 里放 None）。"""
    monkeypatch.setitem(sys.modules, "pandas", None)
    with pytest.raises(ImportError):
        import pandas  # noqa: F401


def test_extract_identical_with_and_without_pandas(tmp_path, monkeypatch):
    """核心性质：同一份合成微信 xlsx，pandas 在与不在，提取结果逐字节相同
    （连 importer 吃进去的 full_content 一起比）。"""
    pytest.importorskip("pandas")
    f = build_wechat_xlsx(tmp_path / "wechat-main-2026-07.xlsx")
    content_pd, text_pd = _extract(f)

    _block_pandas(monkeypatch)
    content_op, text_op = _extract(f)

    assert content_op == content_pd
    assert text_op == text_pd
    # 不是两边都空着相等：六笔合成交易一笔不少地出来了
    heads = [ln for ln in text_pd.splitlines() if ln.startswith("2026-07-")]
    assert len(heads) == len(SYNTH_TXNS)


def test_without_pandas_still_extracts(tmp_path, monkeypatch):
    """不依赖 pandas 在不在开发环境：没有 pandas 时单独看结果也对。"""
    _block_pandas(monkeypatch)
    f = build_wechat_xlsx(tmp_path / "wechat-main-2026-07.xlsx")
    imp = wechat_multi.Importer(config, "wechat-main", "Assets:CN:WeChat:Main")
    assert imp.identify(str(f))
    ents = imp.extract(str(f))
    assert len(ents) == len(SYNTH_TXNS)
    amounts = sorted(str(e.postings[0].units.number) for e in ents)
    # 数值单元格：整数不带小数点、小数按 openpyxl 的值原样（与 pandas 同）
    assert amounts == sorted(["-12.5", "66", "-300", "-88.88", "200", "-0.01"])
    assert {e.date for e in ents} >= {dt.date(2026, 7, 2), dt.date(2026, 7, 31)}


def test_wallet_evidence_uses_the_original_xlsx_row(tmp_path, monkeypatch):
    _block_pandas(monkeypatch)
    purchase = list(SYNTH_TXNS[0])
    purchase[6] = "银行卡(9901)"
    path = build_wechat_xlsx(tmp_path / "wechat-main-2026-07.xlsx", [purchase])
    cfg = {**config, "card_accounts": {"Assets:HK": {"Test": ["9901"]}}}
    imp = wechat_multi.Importer(cfg, "wechat-main", "Assets:CN:WeChat:Main")
    assert imp.identify(str(path))
    assert imp.extract(str(path)) == []
    evidence, = imp.wallet_evidence_for(path)
    assert evidence.source_line == 19


def test_both_missing_keeps_the_original_warning(tmp_path, monkeypatch, capsys):
    """pandas 与 openpyxl 都没有：认不出，且 stderr 仍是那一行既有警告
    （识别复核按这行判 `xlsx_unparseable`）。"""
    f = build_wechat_xlsx(tmp_path / "wechat-main-2026-07.xlsx")
    monkeypatch.setitem(sys.modules, "pandas", None)
    monkeypatch.setitem(sys.modules, "openpyxl", None)
    imp = wechat_multi.Importer(config, "wechat-main", "Assets:CN:WeChat:Main")
    assert not imp.identify(str(f))
    assert "missing pandas or openpyxl, cannot parse xlsx" in capsys.readouterr().err


def test_both_vendor_bases_carry_the_fallback():
    """vendor 有两套基类（`importer.py` 是 beancount 2 时代的旧基类，在
    beancount 3 下已无法 import；`beangulp/importer.py` 是在用的那套）。
    两处的 xlsx 分支同步补丁——旧基类哪天被谁复活也不会带着老坑回来。"""
    base = ROOT / "vendor" / "china_bean_importers" / "china_bean_importers"
    for rel in ("importer.py", "beangulp/importer.py"):
        src = (base / rel).read_text(encoding="utf-8")
        assert "xlsx_to_csv_text(" in src, rel
        assert "pd = None" in src, rel


# ── CSV 文本层：边角形态逐字节对拎 pandas ─────────────────────────────

EDGE_SHEETS = {
    "blank_first_rows": [[None, None], ["h1", "h2"], [1, 2]],
    "single_col_blanks": [["title"], [None], ["  "], ["x"], [None], ["y"]],
    "dup_headers": [["a", "a", None, "a", "a.1"], [1, 2, 3, 4, 5]],
    "dup_with_unnamed": [["a", None, "Unnamed: 1", "a", "a.1", "a"],
                         [1, 2, 3, 4, 5, 6]],
    "int_col_with_na": [["k", "v"], ["x", 1], ["y", None], ["z", 3]],
    "int_col_no_na": [["k", "v"], ["x", 1], ["y", 2]],
    "mixed_int_float": [["v"], [1], [2.5], [3]],
    "numstr_col": [["v", "w"], ["001", "1.50"], ["2", "x"], ["3e2", "7"]],
    "na_strings": [["v", "w"], ["NA", "None"], ["null", "ok"], ["n/a", "#N/A"]],
    "dates_only": [["d"], [dt.datetime(2026, 7, 1)], [dt.datetime(2026, 7, 2)],
                   [None]],
    "datetimes": [["d"], [dt.datetime(2026, 7, 1, 12, 3, 4)],
                  [dt.datetime(2026, 7, 2)]],
    "datetimes_ms": [["d"], [dt.datetime(2026, 7, 1, 12, 3, 4, 5000)],
                     [dt.datetime(2026, 7, 2)]],
    "datetimes_us": [["d"], [dt.datetime(2026, 7, 1, 12, 3, 4, 5)],
                     [dt.datetime(2026, 7, 2)]],
    "quoting": [["t", "amt"], ["备注,带逗号", '带"引号'], ["多\n行", None]],
    "trailing_empty_cells": [["a", "b", "c"], [1, None, None],
                             [None, None, None], [2, 3, None]],
    "float_repr": [["v", "k"], [0.1, "a"], [1e-05, "b"], [1e16, "c"],
                   [123456.789, "d"]],
    "header_numeric": [[2026, "x"], [1, 2]],
}


@pytest.mark.parametrize("name", sorted(EDGE_SHEETS))
def test_csv_text_matches_pandas_on_edge_shapes(tmp_path, name):
    pd = pytest.importorskip("pandas")
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in EDGE_SHEETS[name]:
        ws.append(r)
    f = tmp_path / f"{name}.xlsx"
    wb.save(f)
    assert xlsx_to_csv_text(f) == pd.read_excel(f).to_csv(index=False)


def test_csv_text_matches_pandas_on_wechat_shape(tmp_path):
    pd = pytest.importorskip("pandas")
    f = build_wechat_xlsx(tmp_path / "wechat-main-2026-07.xlsx")
    assert xlsx_to_csv_text(f) == pd.read_excel(f).to_csv(index=False)


def test_fixture_is_synthetic():
    ""
    import hashlib
    text = Path(__file__).read_bytes().replace(b"\r\n", b"\n")
    example = text.partition(b"def test_fixture_is_synthetic():")[0]
    assert hashlib.sha256(example).hexdigest() == "ab3f5d36ba443eb55bee871a82ed1f2b5bd0b17b6ad15c49f1fb3dd5dc69f7e3"
