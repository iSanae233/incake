"""辅助单据贴合（`importers/enrich.py`）与它在识别/上传/提取/队列上的接线。

合成端到端：合成众安结单（3 条 WeChat Pay Hong Kong 支出 + 1 条退款 + 绑卡
验证扣款 + 无关行）× 两张彼此重叠的合成截图（OCR 行直接喂版面解析器）→
贴合 → 断言 payee / meta / txn_id 不变 / 分类命中 / 未配对报告 / 歧义不贴 /
重叠去重；没有截图时逐字节不动。另有一条走**真子进程 + 真 OCR**（PIL 合成
截图）的全链路用例，机器没有中文 OCR 时 skip。

全部假数据：商户是通用平台名或「合成××」，金额日期随手编。
"""

from core.adapters import import_rule_files
from core.composition.ledger_queries import queries
import datetime as dt
import io
import json
import os
import subprocess
import sys
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from core.journal.core import amount, data  # noqa: E402
from core.journal.parser import parser  # noqa: E402
from importers.ingestion import extract as bg_extract  # noqa: E402

from config import channels  # noqa: E402
from config import rules as R  # noqa: E402
from core import queue, setup, uploads  # noqa: E402
from core.transaction_view import descriptive_fields  # noqa: E402
from importers import diagnose, enrich, month_window  # noqa: E402
from importers import rules as irules  # noqa: E402
from importers import wechathk_shots as ws  # noqa: E402
from importers import wallet_evidence, wechat_multi  # noqa: E402
from importers import za  # noqa: E402
from tests.fixtures import build_shots as bs  # noqa: E402

MONTH = "2026-08"
ZA_ACCT = bs.FAKE_ZA_ACCOUNT

CONFIG = {
    "unknown_expense_account": "Expenses:Uncategorized",
    "unknown_income_account": "Income:Uncategorized",
    "detail_mappings": [],
    "importers": {"za": {"account": ZA_ACCT, "own_transfer_map": {},
                         "mirror_keywords": []}},
}

RULES = (
    "rules:\n"
    "  - keywords: [\"美团\"]\n"
    "    account: Expenses:Food\n"
    "  - keywords: [\"中铁网络\"]\n"
    "    account: Expenses:Transport\n"
)

# 众安侧：日期, 摘要, 存入, 支出
ZA_ROWS = [
    ("18 Aug 2026", "WeChat Pay Hong Kong", None, "5.55"),        # ← 美团
    ("19 Aug 2026", "WECHAT PAY HONG KONG L", None, "67.89"),      # ← 中铁网络
    ("20 Aug 2026", "WeChat Pay Hong Kong", None, "101.25"),      # ← 美团平台商户
    ("20 Aug 2026", "WeChat Pay Hong Kong ZA Card refund ZA Card", "101.25", None),
    ("21 Aug 2026", "WeChat Pay Hong Kong", None, "33.00"),       # 两行同键
    ("21 Aug 2026", "WeChat Pay Hong Kong", None, "33.00"),       # → 歧义
    ("22 Aug 2026", "ADD CARD - WECHAT PAY", None, "1.00"),       # 绑卡验证，不是候选
    ("23 Aug 2026", "TESTSHOP FIXTURE PURCHASE", None, "12.00"),  # 无关行
]

# 两张重叠截图（新→旧）
SHOT_1 = [
    bs.item("合成书店", "09-01", "10:00", "-5.00"),                # 下个月：其他月份
    bs.item("合成甲店", "08-21", "12:00", "-33.00"),               # 歧义（众安两行）
    bs.item("美团平台商户", "08-20", "14:05", "-101.25", note="已申请全额退款"),
    bs.item("退款-美团平台商户", "08-20", "14:09", "+101.25"),
    bs.item("中铁网络", "08-19", "09:30", "-67.89"),
]
SHOT_2 = [
    bs.item("中铁网络", "08-19", "09:30", "-67.89"),               # 与上一张重叠
    bs.item("美团", "08-18", "16:16", "-5.55"),
    bs.item("合成面馆", "08-17", "12:00", "-9.90"),                # 众安上没有
]
MERCHANTS = ("合成书店", "合成甲店", "美团", "中铁网络", "合成面馆")


@pytest.fixture
def rules_ws(tmp_path, monkeypatch):
    p = tmp_path / "rules.yaml"
    p.write_text(RULES, encoding="utf-8")
    monkeypatch.setattr(R, "_PATH", p)
    monkeypatch.setattr(import_rule_files, "_default_path", p)
    R._cache.clear()
    yield p
    R._cache.clear()


def _za_entries(tmp_path, monkeypatch, rows=ZA_ROWS):
    pdf = bs.build_za_pdf(tmp_path / f"za-{MONTH}.pdf", rows)
    monkeypatch.setenv("LEDGER_MONTH", MONTH)
    imp = month_window.wrap(za.Importer(CONFIG))
    with _quiet():
        ents = imp.extract(str(pdf), [])
    return pdf, imp, ents


class _quiet:
    def __enter__(self):
        import contextlib
        self.buf = io.StringIO()      # 吞下的 stderr，要看的用例从这里取
        self._cm = contextlib.redirect_stderr(self.buf)
        self._cm.__enter__()

    def __exit__(self, *a):
        self._cm.__exit__(*a)


def _shot_files(tmp_path, monkeypatch, shots=(SHOT_1, SHOT_2)):
    """截图夹具按输入图像字节提供合成 OCR 行。"""
    by_image, paths = {}, []
    for k, rows in enumerate(shots, start=1):
        p = tmp_path / f"wechathk-{MONTH}-{k}.png"
        image = f"shot-{k}".encode()
        p.write_bytes(image)
        by_image[image] = bs.shot_lines(rows)
        paths.append(p)

    def fake_ocr(image, scale=ws.OCR_SCALE, lang=ws.OCR_LANG):
        return bs.W, bs.H, by_image[image]

    monkeypatch.setattr(ws, "ocr_bytes", fake_ocr)
    ws._cache.clear()
    return paths


def _txns(ents):
    return [e for e in ents if isinstance(e, data.Transaction)]


def _run_hook(tmp_path, monkeypatch, shots=(SHOT_1, SHOT_2), report=None,
              za_rows=ZA_ROWS, stderr=None):
    """`stderr` 给一个 list：钩子打到 stderr 的全文 append 进去（默认吞掉）。"""
    pdf, za_imp, ents = _za_entries(tmp_path, monkeypatch, za_rows)
    paths = _shot_files(tmp_path, monkeypatch, shots)
    shot_imp = ws.Importer()
    registry = [("za", za_imp, za.VERSION),
                ("wechathk_shots", shot_imp, ws.VERSION)]
    extracted = [(str(pdf), ents, ZA_ACCT, za_imp)] + \
        [(str(p), [], "", shot_imp) for p in paths]
    if report is not None:
        monkeypatch.setenv(enrich.REPORT_ENV, str(report))
    before = list(_txns(ents))
    quiet = _quiet()
    with quiet:
        out = enrich.make_hook(CONFIG, registry)(extracted, [])
    if stderr is not None:
        stderr.append(quiet.buf.getvalue())
    return before, out, ents


def _by_amount(txns, amt, sign=-1):
    return [e for e in txns
            if e.postings[0].units.number == sign * Decimal(amt)]


# ── 贴合：payee / meta / 身份 / 分类 ────────────────────────────

def test_matched_rows_get_payee_and_trace_meta(tmp_path, monkeypatch, rules_ws):
    before, _out, ents = _run_hook(tmp_path, monkeypatch)
    txns = _txns(ents)
    meituan = _by_amount(txns, "5.55")[0]
    assert meituan.payee == "美团"
    assert meituan.narration == "WeChat Pay Hong Kong"            # 原串不动
    assert meituan.meta["payee_raw"] == ""
    assert meituan.meta["enriched_from"] == "wechathk_shot"
    assert meituan.meta["enrich_ref"] == f"wechathk-{MONTH}-2.png"
    rail = _by_amount(txns, "67.89")[0]
    assert rail.payee == "中铁网络"
    assert rail.meta["enrich_ref"] == f"wechathk-{MONTH}-1.png"    # 重叠：取先出现的那张
    refund = _by_amount(txns, "101.25", sign=+1)[0]
    assert refund.payee == "美团平台商户"                          # 退款取「退款-」后的商户
    charge = _by_amount(txns, "101.25")[0]
    assert charge.payee == "美团平台商户"


def test_hook_log_line_is_debug_level(tmp_path, monkeypatch, rules_ws):
    """F-77 ①：钩子打到子进程 stderr 的那句降为调试级。同一句已由编排器的
    阶段行（`close_month.write_enrich_report`，普通级）交代，结账日志里不许
    再出现第二条普通级的同款（`core/runs`「日志两级」，标记逐行）。"""
    from core import runs
    err, rep = [], tmp_path / "enrich-report.json"
    _run_hook(tmp_path, monkeypatch, report=rep, stderr=err)
    line = runs.debug_lines(
        f"[贴合] {enrich.summary_line(json.loads(rep.read_text(encoding='utf-8')))}")
    assert line.startswith(runs.LOG_DEBUG_PREFIX + "[贴合] 微信香港截图：识别出")
    assert "贴上 4 条" in line
    lines = [ln for ln in err[0].splitlines() if ln.strip()]
    assert line in lines
    # 钩子打的每一行（含将来多行的）都带调试标记：没有任何普通级的钩子行
    assert [ln for ln in lines if "微信香港截图" in ln
            and not ln.startswith(runs.LOG_DEBUG_PREFIX)] == []


def test_txn_ids_do_not_change(tmp_path, monkeypatch, rules_ws):
    before, _out, ents = _run_hook(tmp_path, monkeypatch)
    after = _txns(ents)
    assert [queue.txn_id(e) for e in after] == [queue.txn_id(e) for e in before]
    assert queue.txn_ids(after) == queue.txn_ids(before)
    assert [e.payee for e in after] != [e.payee for e in before]   # 真的贴了


def test_rules_are_rerun_with_the_new_payee(tmp_path, monkeypatch, rules_ws):
    _b, _o, ents = _run_hook(tmp_path, monkeypatch)
    txns = _txns(ents)
    assert _by_amount(txns, "5.55")[0].postings[1].account == "Expenses:Food"
    assert _by_amount(txns, "67.89")[0].postings[1].account == "Expenses:Transport"
    # 支出商户规则不能证明退款原费用；人工关联后才允许冲减。
    assert _by_amount(txns, "101.25", sign=+1)[0].postings[1].account == "Income:Uncategorized"
    # 没贴上的、不是候选的：原样
    for amt in ("33.00", "1.00", "12.00"):
        for e in _by_amount(txns, amt):
            assert e.payee is None
            assert "enriched_from" not in e.meta
            assert e.postings[1].account == "Expenses:Uncategorized"


def test_already_classified_rows_keep_their_account(tmp_path, monkeypatch, rules_ws):
    """规则在原摘要上已经命中过的（更早的判断）不被推翻。"""
    rules_ws.write_text(RULES + "  - keywords: [\"SYNTHETIC TRAVEL\"]\n"
                                "    account: Expenses:Travel\n",
                        encoding="utf-8")
    R._cache.clear()
    rows = list(ZA_ROWS)
    day, narration, incoming, outgoing = rows[1]
    rows[1] = (day, narration + " SYNTHETIC TRAVEL", incoming, outgoing)
    pdf, za_imp, ents = _za_entries(tmp_path, monkeypatch, rows=rows)
    rail = _by_amount(_txns(ents), "67.89")[0]
    assert rail.postings[1].account == "Expenses:Travel"
    item = ws.ShotItem(month=8, day=19, time="09:30", amount=Decimal("-67.89"),
                       merchant="中铁网络", kind="payment", year=2026)
    new = enrich.enriched_entry(rail, item, "wechathk-2026-08-1.png", CONFIG)
    assert new.payee == "中铁网络"
    assert new.postings[1].account == "Expenses:Travel"


def test_existing_payee_raw_is_never_overwritten():
    e = data.Transaction(
        meta={"filename": "x", "lineno": 1, "payee_raw": "ORIGINAL"},
        date=__import__("datetime").date(2026, 8, 1), flag="*", payee="清洗过的",
        narration="WeChat Pay Hong Kong", tags=frozenset(), links=frozenset(),
        postings=[data.Posting(ZA_ACCT, data.Amount(Decimal("-1.00"), "HKD"),
                               None, None, None, None)])
    item = ws.ShotItem(month=8, day=1, time="10:00", amount=Decimal("-1.00"),
                       merchant="合成店", kind="payment", year=2026)
    new = enrich.enriched_entry(e, item, "wechathk-2026-08-1.png")
    assert new.meta["payee_raw"] == "ORIGINAL"
    assert queue.txn_id(new) == queue.txn_id(e)


# ── 未配对 / 歧义 / 去重 / 月份 ─────────────────────────────────

def test_report_counts_and_shapes(tmp_path, monkeypatch, rules_ws):
    rep_path = tmp_path / "enrich.json"
    _run_hook(tmp_path, monkeypatch, report=rep_path)
    rep = json.loads(rep_path.read_text(encoding="utf-8"))
    s = rep["sources"]["wechathk_shots"]
    assert rep["month"] == MONTH and rep["version"] == enrich.VERSION
    assert s["files"] == 2 and s["status"] == "ok"
    assert s["items"] == 7            # 8 条读数，重叠 1 条
    assert s["in_month"] == 6 and s["other_month"] == 1
    assert s["matched"] == 4          # 美团 / 中铁网络 / 美团平台商户 支出+退款
    assert s["unmatched"] == 2 and s["ambiguous"] == 1
    assert s["rows_total"] == 6       # ADD CARD 与无关行不是候选
    assert s["rows_unmatched"] == 2   # 歧义的那两行
    assert s["reclassified"] == 3
    reasons = sorted((u["date"], u["reason"]) for u in s["unmatched_items"])
    assert reasons == [("2026-08-17", "no_candidate"), ("2026-08-21", "ambiguous")]
    assert set(s["unmatched_items"][0]) == {"date", "time", "amount", "kind",
                                            "ref", "refs", "reason", "wallet", "candidates"}
    assert s["unmatched_items"][0]["wallet"]["merchant"]
    assert all(issue["source"] == "wechathk_shots" for issue in rep["issues"])


def test_ambiguous_rows_are_not_attached(tmp_path, monkeypatch, rules_ws):
    _b, _o, ents = _run_hook(tmp_path, monkeypatch)
    for e in _by_amount(_txns(ents), "33.00"):
        assert e.payee is None and "enriched_from" not in e.meta


def test_same_key_same_merchant_twins_do_attach(tmp_path, monkeypatch, rules_ws):
    """同一天同一家店同额两笔，两边都是两条且商户全同：怎么配都一样，照贴。"""
    twins = [bs.item("美团", "08-21", "12:00", "-33.00"),
             bs.item("美团", "08-21", "12:00", "-33.00")]
    before, _o, ents = _run_hook(tmp_path, monkeypatch, shots=(twins,))
    rows = _by_amount(_txns(ents), "33.00")
    assert [e.payee for e in rows] == ["美团", "美团"]
    # 去塌陷编号（第 2 笔 `#2`）照旧：贴合不改指纹，也就不改「第几笔」
    ids = queue.txn_ids(_txns(ents))
    assert ids == queue.txn_ids(before)
    assert sum(1 for i in ids if i.endswith("#2")) == 1


def test_wrong_direction_never_matches():
    """截图是支出，众安那行是存入（同日同额）：不贴。"""
    d = __import__("datetime").date(2026, 8, 20)
    e = data.Transaction(
        meta={"filename": "x", "lineno": 1}, date=d, flag="*", payee=None,
        narration="WeChat Pay Hong Kong", tags=frozenset(), links=frozenset(),
        postings=[data.Posting(ZA_ACCT, data.Amount(Decimal("5.00"), "HKD"),
                               None, None, None, None)])
    rows = enrich.target_rows([("za", [e])])
    it = ws.ShotItem(month=8, day=20, time="10:00", amount=Decimal("-5.00"),
                     merchant="合成店", kind="payment", year=2026)
    plan = enrich.match([it], rows)
    assert plan["matched"] == [] and plan["unmatched"][0][1] == "no_candidate"





def _card_row(day, amount, narration="WeChat Pay Hong Kong"):
    return data.Transaction(
        meta={"filename": "x", "lineno": day}, date=dt.date(2026, 8, day),
        flag="*", payee=None, narration=narration, tags=frozenset(),
        links=frozenset(),
        postings=[data.Posting(ZA_ACCT, data.Amount(Decimal(amount), "HKD"),
                               None, None, None, None)])


def _card_rows(*specs):
    return enrich.target_rows([("za", [_card_row(d, a) for d, a in specs])])


def _shot_item(day, amount, merchant="合成店", kind=None):
    amt = Decimal(amount)
    return ws.ShotItem(month=8, day=day, time="10:00", amount=amt,
                       merchant=merchant, year=2026,
                       kind=kind or ("payment" if amt < 0 else "refund"))


def _pm18_bank(day, value, narration="WeChat Pay Hong Kong", serial=None):
    bank = _wallet_bank(day, narration=narration, amount_value=value)
    return bank._replace(payee=None, meta={"filename": "za-synthetic.pdf", "lineno": 0,
                                          **({"serial": serial} if serial else {})})


def _pm18_shots(tmp_path, monkeypatch, by_month):
    docs, paths = {}, {}
    for month, items in by_month.items():
        folder = tmp_path / "imports" / month
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"wechathk-{month}-1.png"
        path.write_bytes(b"synthetic pixels")
        docs[path.name] = {"items": items, "sections": [], "partial": 0, "unreadable": 0}
        paths[month] = path
    monkeypatch.setattr(ws, "parse_file", lambda path: deepcopy(docs[Path(path).name]))
    return paths


@pytest.mark.parametrize("apply", [False, True])
def test_pm18_prior_hk_refunds_assist_current_bank_without_prior_cash(tmp_path, monkeypatch, apply):
    paths = _pm18_shots(tmp_path, monkeypatch, {"2026-08": [
        _shot_item(28, "4.07", "合成退款甲"), _shot_item(29, "17.83", "合成退款乙"),
        _shot_item(30, "99", "合成未用退款"), _shot_item(31, "-4.07", "合成前月付款")]})
    banks = [_pm18_bank(dt.date(2026, 9, day), value,
                        "WECHAT PAY HONG KONG L ZA Card refund ZA Card 消费退回")
             for day, value in ((1, "4.07"), (2, "17.83"))]
    banks = [e._replace(postings=[e.postings[0],e.postings[1]._replace(account="Income:Uncategorized")])
             for e in banks]
    before = deepcopy(banks)
    report = enrich.run_all([], [("za", banks)], [], "2026-09", CONFIG, apply=apply, root=tmp_path)
    source = report["sources"]["wechathk_shots"]
    assert source["matched"] == 2 and source["prior_month_refunds"] == 3
    assert source["unmatched"] == 0 and report["issues"] == []
    assert source["history_files"] == ["imports/2026-08/" + paths["2026-08"].name]
    assert "wechat_bill" not in report["sources"]
    assert [(e.date, e.postings, e.narration, queue.txn_id(e)) for e in banks] == [
        (e.date, e.postings, e.narration, queue.txn_id(e)) for e in before]
    assert [e.payee for e in banks] == (["合成退款甲", "合成退款乙"] if apply else [None, None])
    assert len(banks) == 2


@pytest.mark.parametrize("prior_folder", [False, True, "unrelated_manifest"])
def test_pm18_first_month_unique_refund_does_not_require_hypothetical_history(tmp_path, monkeypatch, prior_folder):
    item = _shot_item(1, "12.34", "合成首月退款")
    item.month = 9
    paths = _pm18_shots(tmp_path, monkeypatch, {"2026-09": [item]})
    if prior_folder:
        previous = tmp_path / "imports" / "2026-08"
        previous.mkdir()
        if prior_folder == "unrelated_manifest":
            (previous / ".uploads.yaml").write_text("files:\n  wechat-main.xlsx: {}\n", encoding="utf-8")
    banks = [_pm18_bank(dt.date(2026, 9, 1), "12.34", "WeChat Pay Hong Kong REFUND")]
    report = enrich.run_all([paths["2026-09"]], [("za", banks)], [], "2026-09", root=tmp_path)
    assert banks[0].payee == item.merchant
    assert report["sources"]["wechathk_shots"]["history_blocked_banks"] == 0
    assert report["issues"] == []


@pytest.mark.parametrize("known_missing", [False, True])
def test_pm18_actual_history_failure_prevents_claiming_unique_refund(tmp_path, monkeypatch, known_missing):
    first = _shot_item(1, "12.34", "合成月初退款"); first.month = 9
    later = _shot_item(8, "23.45", "合成月中退款"); later.month = 9
    paths = _pm18_shots(tmp_path, monkeypatch, {"2026-09": [first, later], "2026-08": []})
    prior = paths["2026-08"]
    if known_missing:
        prior.unlink()
        (prior.parent / ".uploads.yaml").write_text(yaml.safe_dump({"files": {prior.name: {}}}), encoding="utf-8")
    original_parse = ws.parse_file
    def parse(path):
        if Path(path) == prior:
            raise ValueError("synthetic read failure")
        return original_parse(path)
    monkeypatch.setattr(ws, "parse_file", parse)
    banks = [_pm18_bank(dt.date(2026, 9, day), value, "WeChat Pay Hong Kong REFUND")
             for day, value in ((1, "12.34"), (8, "23.45"))]
    report = enrich.run_all([paths["2026-09"]], [("za", banks)], [], "2026-09", root=tmp_path)
    assert banks[0].payee is None and banks[1].payee == later.merchant
    src = report["sources"]["wechathk_shots"]
    assert src["history_blocked_banks"] == 1 and src["matched"] == 1
    assert any(i["code"] == "history_error" for i in report["issues"])
    assert "wechat_bill" not in report["sources"]


@pytest.mark.parametrize("day,expected", [(24, 0), (25, 1), (31, 1)])
def test_pm18_historical_refund_exact_window(tmp_path, monkeypatch, day, expected):
    _pm18_shots(tmp_path, monkeypatch, {"2026-08": [_shot_item(day, "12.34")]})
    banks = [_pm18_bank(dt.date(2026, 9, 1), "12.34", "WeChat Pay Hong Kong REFUND")]
    report = enrich.run_all([], [("za", banks)], [], "2026-09", root=tmp_path)
    assert report["sources"]["wechathk_shots"]["matched"] == expected
    assert len(banks) == 1


def test_pm18_historical_refund_needs_explicit_bank_refund_and_no_prior_funding(tmp_path, monkeypatch):
    _pm18_shots(tmp_path, monkeypatch, {"2026-08": [_shot_item(31, "12.34")]})
    banks = [_pm18_bank(dt.date(2026, 9, 1), "12.34")]
    report = enrich.run_all([], [("za", banks)], [], "2026-09", root=tmp_path)
    assert report["sources"]["wechathk_shots"]["matched"] == 0
    assert report["sources"]["wechathk_shots"]["unmatched"] == 0
    assert banks[0].payee is None


def test_pm18_previous_source_only_supplies_previous_positive_refunds(tmp_path, monkeypatch):
    previous_source_current_item = _shot_item(3, "-7.89", "合成前月文件里的其他日期")
    previous_source_current_item.month = 9
    _pm18_shots(tmp_path, monkeypatch, {"2026-08": [previous_source_current_item, _shot_item(31, "12.34")]})
    banks = [_pm18_bank(dt.date(2026, 9, 1), "12.34", "WeChat Pay Hong Kong REFUND")]
    report = enrich.run_all([], [("za", banks)], [], "2026-09", root=tmp_path)
    src = report["sources"]["wechathk_shots"]
    assert src["matched"] == 1 and src["in_month"] == 0 and src["unmatched"] == 0
    assert report["issues"] == []


def test_pm18_current_history_overlap_uses_official_multiset_merge(tmp_path, monkeypatch):
    item = _shot_item(31, "12.34")
    paths = _pm18_shots(tmp_path, monkeypatch, {"2026-08": [item], "2026-09": [deepcopy(item)]})
    banks = [_pm18_bank(dt.date(2026, 9, 1), "12.34", "WeChat Pay Hong Kong REFUND")]
    report = enrich.run_all([paths["2026-09"]], [("za", banks)], [], "2026-09", root=tmp_path)
    assert report["sources"]["wechathk_shots"]["prior_month_refunds"] == 1
    assert report["sources"]["wechathk_shots"]["matched"] == 1


def test_pm18_hk_ambiguity_keeps_actual_candidates_and_ocr_differences(tmp_path, monkeypatch):
    from core.payment_reconciliation import build
    a = _shot_item(6, "-18.46", "合成午餐甲"); a.month = 9; a.time = "12:43"
    b = _shot_item(6, "-18.46", "合成晚餐乙"); b.month = 9; b.time = "20:03"
    c = _shot_item(4, "-8.17", "合成独立OCR甲"); c.month = 9
    d = _shot_item(19, "-2.19", "合成独立OCR乙"); d.month = 9
    paths = _pm18_shots(tmp_path, monkeypatch, {"2026-09": [a, b, c, d]})
    banks = [_pm18_bank(dt.date(2026, 9, day), value, narration, serial)
             for day, value, narration, serial in (
                 (6, "-18.46", "WeChat Pay Hong Kong", "BANK-ONE"),
                 (6, "-18.46", "WECHAT PAY HONG KONG L", None),
                 (4, "-83.17", "WeChat Pay Hong Kong", None),
                 (19, "-24.19", "WeChat Pay Hong Kong", None))]
    before = deepcopy(banks)
    preview = enrich.run_all([paths["2026-09"]], [("za", banks)], [], "2026-09", root=tmp_path, apply=False)
    assert banks == before
    applied = enrich.run_all([paths["2026-09"]], [("za", banks)], [], "2026-09", root=tmp_path)
    applied["sources"]["wechathk_shots"].pop("reclassified")
    assert preview == applied
    for old, new in zip(before, banks):
        assert (new.date, new.narration, new.postings, queue.txn_id(new)) == (
            old.date, old.narration, old.postings, queue.txn_id(old))
    assert banks[2:] == before[2:]
    assert "wechat_bill" not in preview["sources"]
    src = preview["sources"]["wechathk_shots"]
    assert src["ambiguous"] == 0 and src["group_equivalent"] == 2
    group, = preview["groups"]
    assert group["unique"] is False and group["assignment"] == "stable_display"
    assert {i["time"] for i in group["wallet_members"]} == {"12:43", "20:03"}
    assert {i["source"]["row_context"]["index"] for i in group["bank_members"]} == {0, 1}
    assert {i["source"].get("serial") for i in group["bank_members"]} == {"BANK-ONE", None}
    assert all(i["group_id"] is None for i in group["bank_members"])
    assert all(e.meta["wallet_match"] == "group_equivalent" for e in banks[:2])
    unified = build(preview)
    assert unified["groups"] == [group] and unified["counts"]["groups"] == 1
    assert {i["source"] for i in unified["issues"]} == {"wechathk_shots"}
    assert all(i["group_id"] is None for i in unified["issues"])
    assert not [i for i in unified["issues"] if i["status"] == "ambiguous"]
    wallet_amounts = {i["evidence"]["wallet"]["amount"] for i in unified["issues"] if "wallet" in i["evidence"]}
    assert wallet_amounts == {"-8.17", "-2.19"}
    assert "-83.17" not in wallet_amounts and "-24.19" not in wallet_amounts


@pytest.mark.parametrize("historical,original_amount,refund_amount", [(True, "1999.87", "876.54"), (False, "59.43", "2.71")])
def test_pm18_parser_partial_refund_proof_is_metadata_only_and_hashes_actual_original(tmp_path, monkeypatch, historical, original_amount, refund_amount):
    import hashlib
    original = _shot_item(31 if historical else 3, "-" + original_amount, "合成明确商户")
    original.month = 8 if historical else 9
    original.time = "11:22"
    original.refund_requested_amount = Decimal(refund_amount)
    original.refund_requested_currency = "HKD"
    original.note = "已申请退款(HK$" + refund_amount + ")"
    refund = _shot_item(5, refund_amount, original.merchant); refund.month = 9
    by_month = {"2026-09": [refund] if historical else [original, refund]}
    if historical:
        by_month["2026-08"] = [original]
    paths = _pm18_shots(tmp_path, monkeypatch, by_month)
    banks = [_pm18_bank(dt.date(2026, 9, 5), refund_amount, "WeChat Pay Hong Kong REFUND")]
    before = banks[0]
    # Untrusted preexisting metadata must not supply or override parser proof.
    banks[0] = before._replace(meta={**before.meta, "refund_original_merchant": "forged"})
    report = enrich.run_all([paths["2026-09"]], [("za", banks)], [], "2026-09", root=tmp_path)
    meta = banks[0].meta
    source_month = "2026-08" if historical else "2026-09"
    assert {key: meta[key] for key in enrich.REFUND_PROOF_FIELDS} == {
        "refund_original_date": f"{source_month}-" + ("31" if historical else "03"),
        "refund_original_time": "11:22", "refund_original_amount": original_amount + " HKD",
        "refund_original_merchant": original.merchant,
        "refund_original_source": f"imports/{source_month}/" + paths[source_month].name,
        "refund_original_source_sha256": hashlib.sha256(paths[source_month].read_bytes()).hexdigest(),
        "refund_requested_amount": refund_amount + " HKD"}
    assert (banks[0].date, banks[0].postings, banks[0].narration, queue.txn_id(banks[0])) == (
        before.date, before.postings, before.narration, queue.txn_id(before))
    assert report["sources"]["wechathk_shots"]["matched"] == 1
    assert "refund_original_id" not in meta and "refund_original_category" not in meta


@pytest.mark.parametrize("failure", ["no_parser_field", "wrong_requested_amount", "wrong_merchant", "wrong_currency",
                                     "two_originals", "two_refunds", "future_original", "not_bank_refund", "same_minute"])
def test_pm18_partial_refund_proof_never_guesses_or_selects_between_candidates(tmp_path, monkeypatch, failure):
    original = _shot_item(3, "-59.43", "合成商户"); original.month = 9
    original.note = "已申请退款(HK$2.71)"
    original.refund_requested_amount = Decimal("2.71")
    original.refund_requested_currency = "HKD"
    refund = _shot_item(5, "2.71", original.merchant); refund.month = 9
    items = [original, refund]
    if failure == "no_parser_field": original.refund_requested_amount = None
    if failure == "wrong_requested_amount": original.refund_requested_amount = Decimal("2.70")
    if failure == "wrong_merchant": original.merchant = "其他商户"
    if failure == "wrong_currency": original.refund_requested_currency = "CNY"
    if failure == "future_original": original.day = 6
    if failure == "same_minute": original.day = 5
    if failure == "two_originals":
        another = deepcopy(original); another.time = "11:11"; items.append(another)
    if failure == "two_refunds":
        another = deepcopy(refund); another.day = 6; items.append(another)
    paths = _pm18_shots(tmp_path, monkeypatch, {"2026-09": items})
    banks = [_pm18_bank(dt.date(2026, 9, 5), "2.71", "WeChat Pay Hong Kong" + ("" if failure == "not_bank_refund" else " REFUND"))]
    banks[0] = banks[0]._replace(meta={**banks[0].meta, **{key: "untrusted" for key in enrich.REFUND_PROOF_FIELDS}})
    enrich.run_all([paths["2026-09"]], [("za", banks)], [], "2026-09", root=tmp_path)
    assert banks[0].meta["enriched_from"] == "wechathk_shot"
    assert not any(key in banks[0].meta for key in enrich.REFUND_PROOF_FIELDS)


def test_pm18_partial_refund_proof_hash_binds_annotated_overlap_not_first_ref(tmp_path, monkeypatch):
    import hashlib
    original = _shot_item(3, "-59.43", "合成商户"); original.month = 9
    annotated = deepcopy(original)
    annotated.refund_requested_amount = Decimal("2.71"); annotated.refund_requested_currency = "HKD"
    refund = _shot_item(5, "2.71", original.merchant); refund.month = 9
    paths = _pm18_shots(tmp_path, monkeypatch, {"2026-09": [original, refund]})
    second = paths["2026-09"].with_name("wechathk-2026-09-2.png")
    second.write_bytes(b"synthetic annotated overlap")
    first_parse = ws.parse_file
    monkeypatch.setattr(ws, "parse_file", lambda path: {"items": [deepcopy(annotated)]} if Path(path) == second else first_parse(path))
    banks = [_pm18_bank(dt.date(2026, 9, 5), "2.71", "WeChat Pay Hong Kong REFUND")]
    enrich.run_all([paths["2026-09"], second], [("za", banks)], [], "2026-09", root=tmp_path)
    assert banks[0].meta["refund_original_source"] == "imports/2026-09/" + second.name
    assert banks[0].meta["refund_original_source_sha256"] == hashlib.sha256(second.read_bytes()).hexdigest()


def test_refund_attaches_when_the_card_lags_three_days():
    rows = _card_rows((23, "50.00"))
    it = _shot_item(20, "+50.00", "合成店")
    plan = enrich.match([it], rows)
    assert [(i, r) for i, r in plan["matched"]] == [(it, rows[0])]
    assert plan["unmatched"] == [] and plan["rows_unmatched"] == []


@pytest.mark.parametrize("lag", [0, 1, 7])
def test_refund_window_is_zero_to_seven_days_inclusive(lag):
    rows = _card_rows((20 + lag, "50.00"))
    plan = enrich.match([_shot_item(20, "+50.00")], rows)
    assert len(plan["matched"]) == 1 and plan["unmatched"] == []


def test_refund_eight_days_late_does_not_attach():
    rows = _card_rows((28, "50.00"))
    it = _shot_item(20, "+50.00")
    plan = enrich.match([it], rows)
    assert plan["matched"] == []
    assert plan["unmatched"] == [(it, "no_candidate")]
    assert plan["rows_unmatched"] == rows


def test_refund_never_matches_a_card_row_dated_before_the_shot():
    """只许卡上滞后，不许卡上先于截图。"""
    rows = _card_rows((19, "50.00"))
    plan = enrich.match([_shot_item(20, "+50.00")], rows)
    assert plan["matched"] == []
    assert plan["unmatched"][0][1] == "no_candidate"


def test_refund_lag_still_needs_the_exact_amount_and_direction():
    rows = _card_rows((22, "50.01"), (22, "-50.00"))
    plan = enrich.match([_shot_item(20, "+50.00")], rows)
    assert plan["matched"] == []
    assert plan["unmatched"][0][1] == "no_candidate"


def test_refund_with_two_candidates_in_the_window_is_ambiguous():
    rows = _card_rows((21, "50.00"), (23, "50.00"))
    it = _shot_item(20, "+50.00")
    plan = enrich.match([it], rows)
    assert plan["matched"] == []
    assert plan["unmatched"] == [(it, "ambiguous")]
    assert plan["rows_unmatched"] == rows


def test_refund_same_day_row_plus_a_lagged_row_is_ambiguous():
    """窗口内的候选不分先后：同日那条不因为「更近」就优先。"""
    rows = _card_rows((20, "50.00"), (22, "50.00"))
    plan = enrich.match([_shot_item(20, "+50.00")], rows)
    assert plan["matched"] == []
    assert plan["unmatched"][0][1] == "ambiguous"


def test_a_row_claimed_by_two_refunds_is_ambiguous_for_both():
    """另一头也要唯一：两条同额退款（相隔两天）都落在同一行的窗口里。"""
    rows = _card_rows((23, "50.00"))
    a, b = _shot_item(20, "+50.00", "合成甲店"), _shot_item(22, "+50.00", "合成乙店")
    plan = enrich.match([a, b], rows)
    assert plan["matched"] == []
    assert sorted(w for _i, w in plan["unmatched"]) == ["ambiguous", "ambiguous"]
    assert plan["rows_unmatched"] == rows


def test_refunds_with_their_own_windows_each_attach():
    """窗口不重叠的两对：各配各的，互不干扰。"""
    rows = _card_rows((12, "50.00"), (23, "50.00"))
    a, b = _shot_item(10, "+50.00", "合成甲店"), _shot_item(20, "+50.00", "合成乙店")
    plan = enrich.match([a, b], rows)
    assert [(i.merchant, r.key[0].day) for i, r in plan["matched"]] == \
        [("合成甲店", 12), ("合成乙店", 23)]


def test_lagged_refund_twins_are_not_relaxed():
    """同商户同额两条退款、卡上两行晚到且日期不同：没有「同日同键」这层
    放宽，歧义不贴；而同日同键的退款双胞胎照旧可贴。"""
    lagged = _card_rows((21, "50.00"), (22, "50.00"))
    items = [_shot_item(20, "+50.00", "合成店"), _shot_item(20, "+50.00", "合成店")]
    plan = enrich.match(items, lagged)
    assert plan["matched"] == []
    assert [w for _i, w in plan["unmatched"]] == ["ambiguous", "ambiguous"]
    same_day = _card_rows((20, "50.00"), (20, "50.00"))
    plan = enrich.match(items, same_day)
    # 无法区分来源身份的重复条目，仍不能假造组内分配。
    assert plan["matched"] == [] and len(plan["unmatched"]) == 2
    items[0].time, items[1].time = "12:01", "12:02"
    for index, row in enumerate(same_day):
        row.entry.meta["serial"] = f"synthetic-bank-{index}"
    plan = enrich.match(items, same_day)
    assert len(plan["matched"]) == 2 and plan["unmatched"] == []
    assert len(plan["groups"]) == 1 and plan["groups"][0]["unique"] is False
    assert enrich.match(items, lagged)["matched"] == []


def test_spend_one_day_late_never_attaches():
    """支出条目的规则不变：严格同日。"""
    rows = _card_rows((21, "-5.00"))
    it = _shot_item(20, "-5.00")
    plan = enrich.match([it], rows)
    assert plan["matched"] == []
    assert plan["unmatched"] == [(it, "no_candidate")]
    assert plan["rows_unmatched"] == rows


def test_incoming_transfer_keeps_the_strict_same_day_rule():
    """`+HK$` 但不是「退款-」（转入）：窗口只给退款条目。"""
    rows = _card_rows((22, "50.00"))
    plan = enrich.match([_shot_item(20, "+50.00", kind="transfer")], rows)
    assert plan["matched"] == []
    assert plan["unmatched"][0][1] == "no_candidate"


LAG_ZA_ROWS = [
    ("24 Aug 2026", "WeChat Pay Hong Kong", None, "42.50"),                    # 同日支出
    ("27 Aug 2026", "WeChat Pay Hong Kong ZA Card refund ZA Card", "42.50", None),  # 退款晚 3 天到卡
    ("25 Aug 2026", "WeChat Pay Hong Kong", None, "7.00"),                     # 支出晚 1 天
]
LAG_SHOT = [
    bs.item("美团", "08-24", "12:00", "-42.50"),
    bs.item("退款-美团", "08-24", "12:30", "+42.50"),
    bs.item("合成面馆", "08-24", "13:00", "-7.00"),
]


def test_lagged_refund_attaches_end_to_end_and_spend_does_not(
        tmp_path, monkeypatch, rules_ws):
    rep_path = tmp_path / "enrich.json"
    before, _out, ents = _run_hook(tmp_path, monkeypatch, shots=(LAG_SHOT,),
                                   report=rep_path, za_rows=LAG_ZA_ROWS)
    txns = _txns(ents)
    spend = _by_amount(txns, "42.50")[0]
    refund = _by_amount(txns, "42.50", sign=+1)[0]
    assert refund.date.day == 27                       # 卡上日期没被改
    assert spend.payee == "美团" and refund.payee == "美团"
    assert refund.narration == "WeChat Pay Hong Kong ZA Card refund ZA Card"
    assert refund.meta["enriched_from"] == "wechathk_shot"
    assert refund.meta["payee_raw"] == ""
    assert refund.postings[1].account == "Income:Uncategorized"  # 支出规则不传播至入向退款
    late = _by_amount(txns, "7.00")[0]
    assert late.payee is None and "enriched_from" not in late.meta
    assert [queue.txn_id(e) for e in txns] == [queue.txn_id(e) for e in before]
    s = json.loads(rep_path.read_text(encoding="utf-8"))["sources"]["wechathk_shots"]
    assert (s["matched"], s["unmatched"], s["ambiguous"]) == (2, 1, 0)
    assert s["rows_total"] == 3 and s["rows_unmatched"] == 1
    assert [(u["amount"], u["reason"]) for u in s["unmatched_items"]] == \
        [("-7.00", "no_candidate")]


def test_other_channels_are_never_targets():
    d = __import__("datetime").date(2026, 8, 20)
    e = data.Transaction(
        meta={"filename": "x", "lineno": 1}, date=d, flag="*", payee=None,
        narration="WeChat Pay Hong Kong", tags=frozenset(), links=frozenset(),
        postings=[data.Posting("Assets:HK:Fake", data.Amount(Decimal("-5.00"), "HKD"),
                               None, None, None, None)])
    assert enrich.target_rows([("boc", [e]), (None, [e])]) == []
    assert enrich.target_rows([("hsbc", [e])])[0].entry is e


# ── 没有辅助单据：一个字节都不动 ────────────────────────────────

def _printed(extracted):
    buf = io.StringIO()
    bg_extract.print_extracted_entries(extracted, buf)
    return buf.getvalue()


def test_no_shots_is_a_byte_exact_noop(tmp_path, monkeypatch):
    """既有月份（没有截图）：钩子原样返回、不写报告；产物逐字节不变。
    用仓库里既有的众安 fixture 对拎。"""
    from tests.test_pdf_importers import SANDBOX_CONFIG, ZA_PDF
    imp = za.Importer(SANDBOX_CONFIG)
    with _quiet():
        ents = imp.extract(ZA_PDF, [])
    extracted = [(ZA_PDF, ents, "x", imp)]
    before = _printed(extracted)
    rep = tmp_path / "enrich.json"
    monkeypatch.setenv(enrich.REPORT_ENV, str(rep))
    out = enrich.make_hook(SANDBOX_CONFIG, [("za", imp, za.VERSION)])(extracted, [])
    assert out is extracted
    assert _printed(out) == before
    assert not rep.exists()


def _wallet_bank(day=dt.date(2026, 8, 18), *, narration="MDC P WEIXIN*FIXTURE",
                 amount_value="-8.25"):
    return data.Transaction(
        meta={"filename": "hsbc-fixture.pdf", "txn_id": "kept"},
        date=day, flag="*", payee="Original bank counterparty",
        narration=narration, tags=frozenset(), links=frozenset(), postings=[
            data.Posting("Assets:HK:Fixture:0001",
                         amount.Amount(Decimal(amount_value), "HKD"),
                         None, None, None, None),
            data.Posting("Expenses:Uncategorized", None, None, None, None, None),
        ])


def _wallet_source(day=dt.date(2026, 8, 18), *, amount_value="-8.25",
                   payee="Fixture Wallet Shop", serial="synthetic-1"):
    return data.Transaction(
        meta={"filename": "wechat-fixture.xlsx", "serial": serial,
              "time": "10:12"},
        date=day, flag="*", payee=payee,
        narration="Fixture wallet item", tags=frozenset(), links=frozenset(),
        postings=[
            data.Posting("Assets:HK:Fixture:0001",
                         amount.Amount(Decimal(amount_value), "HKD"),
                         None, None, None, None),
            data.Posting("Expenses:Uncategorized", None, None, None, None, None),
        ])


def test_wallet_hook_and_diagnosis_share_no_shot_auxiliary_match(
        tmp_path, monkeypatch):
    """Dropped HK-funded wallet evidence enriches one HSBC row without cash."""
    first_source = _wallet_source()
    second_source = _wallet_source(amount_value="-13.00",
                                   payee="Fixture Second Shop",
                                   serial="synthetic-2")
    source_by_file = {"wechat-first.xlsx": first_source,
                      "wechat-second.xlsx": second_source}
    monkeypatch.setattr(wechat_multi.WeChatImporter, "extract",
                        lambda self, filepath, existing=None:
                        [source_by_file[Path(filepath).name]])
    wallet_config = {**CONFIG, "importers": {**CONFIG["importers"],
                                               "wechat": {}}}
    wallet_imp = wechat_multi.Importer(wallet_config, "wechat-main",
                                       "Assets:CN:WeChat:Main")
    first_entries = wallet_imp.extract("wechat-first.xlsx")
    second_entries = wallet_imp.extract("wechat-second.xlsx")
    first_evidence = wallet_imp.wallet_evidence_for("wechat-first.xlsx")
    second_evidence = wallet_imp.wallet_evidence_for("wechat-second.xlsx")
    assert first_entries == second_entries == []
    assert len(first_evidence) == len(second_evidence) == 1
    assert first_evidence[0].source == "wechat-first.xlsx"
    assert second_evidence[0].source == "wechat-second.xlsx"
    assert first_evidence[0].wallet_account == "Assets:CN:WeChat:Main"
    assert first_evidence[0].amount != second_evidence[0].amount

    bank = _wallet_bank()
    second_bank = _wallet_bank(amount_value="-13.00")
    original_ids = [queue.txn_id(txn) for txn in (bank, second_bank)]
    hsbc_imp = object()
    extracted = [("hsbc-fixture.pdf", [bank, second_bank], "", hsbc_imp),
                 ("wechat-first.xlsx", first_entries, "", wallet_imp),
                 ("wechat-second.xlsx", second_entries, "", wallet_imp)]
    report_path = tmp_path / "wallet-report.json"
    monkeypatch.setenv(enrich.REPORT_ENV, str(report_path))
    monkeypatch.setattr("importers.rules.classify",
                        lambda cfg, narration, payee, default, month=None, **kwargs:
                        "Expenses:Fixture")
    enrich.make_hook(CONFIG, [("hsbc", hsbc_imp, 1),
                              ("wechat", wallet_imp, wechat_multi.VERSION)])(
                                  extracted, [])
    hooked, hooked_second = extracted[0][1]
    hooked_report = json.loads(report_path.read_text(encoding="utf-8"))

    preview_bank = _wallet_bank()
    preview_second_bank = _wallet_bank(amount_value="-13.00")
    wallet_imp.identify = lambda filepath: Path(filepath).name in source_by_file
    diagnosis_files = []
    for filename in ("wechat-first.xlsx", "wechat-second.xlsx"):
        path = tmp_path / filename
        path.write_bytes(b"synthetic")
        diagnosis_files.append(diagnose.diagnose_file(
            path, [("wechat", wallet_imp, wechat_multi.VERSION)], wallet_config))
    assert diagnosis_files[0]["_wallet_evidence"] == first_evidence
    assert diagnosis_files[1]["_wallet_evidence"] == second_evidence
    files = [{"name": "hsbc-fixture.pdf", "channel": "hsbc", "code": "ok",
              "_entries": [preview_bank, preview_second_bank]}, *diagnosis_files]
    preview = diagnose.enrich_preview(files, CONFIG)
    wallet_counts = enrich.SOURCE_WECHAT_BILL
    assert hooked_report["sources"][wallet_counts] == preview[wallet_counts]
    assert hooked_report["sources"][wallet_counts]["matched"] == 2
    assert hooked_report["sources"][wallet_counts]["wallet_rows"] == 2
    assert hooked.payee == "Fixture Wallet Shop"
    assert hooked_second.payee == "Fixture Second Shop"
    assert hooked.meta["payee_raw"] == "Original bank counterparty"
    assert hooked.meta["display_narration"] == "Fixture wallet item"
    assert hooked.meta["description_source_wallet"] == "wechat-first.xlsx"
    assert hooked.meta["enrich_ref"] == "wechat-first.xlsx"
    assert hooked_second.meta["description_source_wallet"] == "wechat-second.xlsx"
    assert hooked.narration == bank.narration and hooked.date == bank.date
    assert hooked.postings[0].account == bank.postings[0].account
    assert len(hooked.postings) == len(bank.postings) == 2
    assert sum(p.units is not None for p in hooked.postings) == 1
    assert hooked.postings[1].account == "Expenses:Fixture"
    assert [queue.txn_id(hooked), queue.txn_id(hooked_second)] == original_ids
    assert hooked.meta["wallet_match"] == hooked_second.meta["wallet_match"] == "unique"
    assert descriptive_fields(hooked)["description_evidence"] == {
        "primary_kind": "bank",
        "kind": "wechat_bill", "sources": ["hsbc-fixture.pdf", "wechat-first.xlsx"],
        "match": "unique"}
    assert bank.payee == "Original bank counterparty"
    assert preview_bank.payee == "Original bank counterparty"

    source_by_file["wechat-empty.xlsx"] = _wallet_source(
        amount_value="-2.00")
    assert wallet_imp.extract("wechat-empty.xlsx") == []
    assert wallet_imp.wallet_evidence_for("wechat-empty.xlsx")[0].amount == Decimal("-2.00")
    assert wallet_imp.wallet_evidence_for("wechat-first.xlsx") == first_evidence


def test_wallet_ambiguous_rows_are_not_enriched_and_non_weixin_is_ignored():
    evidence = [wallet_evidence.WalletEvidence(
        "wechat-fixture.xlsx", "Assets:HK:Fixture:0001", "Assets:CN:WeChat:Main",
        dt.date(2026, 8, 18), Decimal("-8.25"), "HKD", "Fixture Shop",
        "Fixture narration")]
    first, second = _wallet_bank(), _wallet_bank()
    non_weixin = _wallet_bank(narration="MDC P ALIPAY*FIXTURE")
    unmatched = _wallet_bank(amount_value="-99.00")
    groups = [("hsbc", [first, second, non_weixin, unmatched])]
    before = [(txn.payee, txn.narration, txn.postings) for txn in groups[0][1]]

    report = enrich.run_wallet(groups, evidence, "2026-08", config=CONFIG,
                               apply=True)
    assert report["sources"][enrich.SOURCE_WECHAT_BILL]["matched"] == 0
    assert report["sources"][enrich.SOURCE_WECHAT_BILL]["ambiguous"] == 2
    assert report["sources"][enrich.SOURCE_WECHAT_BILL]["unmatched"] == 1
    assert [(txn.payee, txn.narration, txn.postings)
            for txn in groups[0][1]] == before
    first_after, second_after, _other, unmatched_after = groups[0][1]
    assert (first_after.meta["wallet_match"] == second_after.meta["wallet_match"]
            == "ambiguous")
    assert unmatched_after.meta["wallet_match"] == "unmatched"
    assert descriptive_fields(first_after)["description_evidence"] == {
        "kind": "source", "sources": [], "match": "ambiguous"}
    assert descriptive_fields(unmatched_after)["description_evidence"]["match"] == "unmatched"


def test_wallet_classification_uses_full_wallet_description_only_for_uncategorized(
        rules_ws):
    evidence = [
        wallet_evidence.WalletEvidence(
            "wechat-first.xlsx", "Assets:HK:Fixture:0001", "Assets:CN:WeChat:Main",
            dt.date(2026, 8, 18), Decimal("-8.25"), "HKD", "Fixture Shop",
            "订单商品：美团餐食套餐；完整钱包商品描述"),
        wallet_evidence.WalletEvidence(
            "wechat-second.xlsx", "Assets:HK:Fixture:0001", "Assets:CN:WeChat:Main",
            dt.date(2026, 8, 18), Decimal("-13.00"), "HKD", "Another Fixture Shop",
            "订单商品：美团另一商品"),
    ]
    uncategorized = _wallet_bank()
    already_classified = _wallet_bank(amount_value="-13.00")
    already_classified = already_classified._replace(postings=[
        already_classified.postings[0],
        already_classified.postings[1]._replace(account="Expenses:ManualDecision")])
    original_narrations = [uncategorized.narration, already_classified.narration]
    original_ids = [queue.txn_id(uncategorized), queue.txn_id(already_classified)]
    groups = [("hsbc", [uncategorized, already_classified])]

    enrich.run_wallet(groups, evidence, "2026-08", config=CONFIG, apply=True)

    enriched, preserved = groups[0][1]
    assert enriched.postings[1].account == "Expenses:Food"
    assert enriched.payee == "Fixture Shop"
    assert "美团" not in enriched.payee
    assert enriched.narration == original_narrations[0]
    assert preserved.postings[1].account == "Expenses:ManualDecision"
    assert preserved.narration == original_narrations[1]
    assert [queue.txn_id(enriched), queue.txn_id(preserved)] == original_ids


def test_wallet_match_includes_only_the_safe_prior_boundary_and_reports_ambiguity():
    evidence = [
        wallet_evidence.WalletEvidence(
            "wechat-export.xlsx", "Assets:HK:Fixture:0001", "Assets:CN:WeChat:Main",
            dt.date(2026, 8, 31), Decimal("-8.25"), "HKD", "August Shop",
            "August wallet item"),
        wallet_evidence.WalletEvidence(
            "wechat-export.xlsx", "Assets:HK:Fixture:0001", "Assets:CN:WeChat:Main",
            dt.date(2026, 8, 31), Decimal("-13.00"), "HKD", "Late August Shop",
            "Late August wallet item"),
        wallet_evidence.WalletEvidence(
            "wechat-export.xlsx", "Assets:HK:Fixture:0001", "Assets:CN:WeChat:Main",
            dt.date(2026, 9, 1), Decimal("-13.00"), "HKD", "September Shop",
            "September wallet item"),
        wallet_evidence.WalletEvidence(
            "wechat-export.xlsx", "Assets:HK:Fixture:0001", "Assets:CN:WeChat:Main",
            dt.date(2026, 8, 27), Decimal("-8.25"), "HKD", "Outside Shop",
            "Outside the lag window"),
    ]
    september_bank = _wallet_bank(dt.date(2026, 9, 1))
    september_bank_other = _wallet_bank(dt.date(2026, 9, 1), amount_value="-13.00")
    groups = [("hsbc", [september_bank, september_bank_other])]

    report = enrich.run_wallet(groups, evidence, "2026-09", config=CONFIG)
    source = report["sources"][enrich.SOURCE_WECHAT_BILL]

    assert report["month"] == "2026-09"
    assert (source["matched"], source["unmatched"], source["ambiguous"]) == (1, 0, 1)
    assert (source["wallet_rows"], source["wallet_rows_received"],
            source["other_month_wallet"]) == (3, 4, 1)
    assert groups[0][1][0].payee == "August Shop"
    assert groups[0][1][0].meta["wallet_match"] == "unique"
    assert groups[0][1][1].payee == "Original bank counterparty"
    assert groups[0][1][1].meta["wallet_match"] == "ambiguous"
    line = enrich.summary_line(report)
    assert "微信账单辅助描述" in line and "唯一匹配 1 条" in line
    assert "另有 1 条其他月份记录已忽略" in line
    assert source["prior_month_wallet"] == 2
    assert "微信香港截图" not in line

    unresolved = enrich.run_wallet(groups, evidence, None, config=CONFIG,
                                   apply=False)
    unresolved_source = unresolved["sources"][enrich.SOURCE_WECHAT_BILL]
    assert unresolved_source["target_month_unresolved"] is True
    assert unresolved_source["matched"] == 0
    assert unresolved_source["other_month_wallet"] == 0
    assert unresolved_source["unscoped_wallet"] == 4
    assert "无法确定目标月份，4 条钱包记录未参与匹配" in enrich.summary_line(unresolved)


@pytest.mark.parametrize("lag", [3, 4, 7, 8])
def test_shared_refund_read_window_keeps_ordinary_payments_at_three_days(
        tmp_path, monkeypatch, lag):
    from importers import wallet_evidence_history as history

    bank = _wallet_bank(dt.date(2026, 9, 1))
    prior = wallet_evidence.WalletEvidence(
        "imports/2026-08/wechat-alt.xlsx", bank.postings[0].account,
        "Assets:CN:WeChat:Alt", bank.date - dt.timedelta(days=lag),
        bank.postings[0].units.number, "HKD", "Prior shop", "Ordinary payment")
    monkeypatch.setattr(history, "load", lambda *args: {
        "evidence": (prior,), "files": [prior.source], "errors": [], "dependencies": {}})
    lower, start, _end = enrich._wallet_window("2026-09")
    assert (start - lower).days == wallet_evidence.REFUND_WINDOW_DAYS == 7
    groups = [("hsbc", [bank])]
    before = deepcopy(groups)
    report = enrich.run_all([], groups, [], "2026-09", CONFIG, apply=False, root=tmp_path)
    source = report["sources"][enrich.SOURCE_WECHAT_BILL]
    assert source["wallet_rows"] == source["prior_month_wallet"] == int(lag <= 3)
    assert source["other_month_wallet"] == int(lag > 3)
    assert source["wallet_rows_received"] == 1
    assert source["unmatched_wallet"] == 0
    assert source["matched"] == int(lag <= 3)
    assert source["unmatched"] == int(lag > 3)
    assert source["ambiguous"] == 0
    assert groups == before and groups[0][1][0] is bank


def test_prior_wallet_is_shared_by_preview_and_hook_without_wallet_cash(tmp_path,monkeypatch):
    from importers import diagnose,wallet_evidence_history as history
    from core import queue
    monkeypatch.setenv("LEDGER_ROOT",str(tmp_path));monkeypatch.setenv("LEDGER_MONTH","2026-09")
    previous=wallet_evidence.WalletEvidence("imports/2026-08/wechat-alt.xlsx","Assets:HK:Fixture:0001",
        "Assets:CN:WeChat:Alt",dt.date(2026,8,31),Decimal("-8.25"),"HKD","Prior merchant","Prior product",serial="PRIOR-1")
    monkeypatch.setattr(history,"load",lambda *args:{"evidence":(previous,),"files":[previous.source],"errors":[],"dependencies":{}})
    before=_wallet_bank(dt.date(2026,9,1));original_id=queue.txn_id(before)
    preview=diagnose.enrich_preview([{"channel":"hsbc","code":"ok","_entries":[before]}],CONFIG)
    bank_importer=object();out=[("hsbc-2026-09.pdf",[before],None,bank_importer)]
    hook=enrich.make_hook(CONFIG,[("hsbc",bank_importer,1)])
    hook(out,[])
    final=out[0][1][0]
    assert final.payee == "Prior merchant" and final.narration == before.narration
    assert final.postings == before.postings and queue.txn_id(final)==original_id
    assert preview[enrich.SOURCE_WECHAT_BILL]["matched"] == 1
    assert preview[enrich.SOURCE_WECHAT_BILL]["prior_month_wallet"] == 1
    assert final.meta["description_source_wallet"] == previous.source


def test_unused_prior_refund_report_scope_agrees_in_preview_hook_and_persistence(tmp_path, monkeypatch):
    import close_month
    from dataclasses import replace
    from core import payment_reconciliation
    from importers import wallet_evidence_history as history

    monkeypatch.setenv("LEDGER_ROOT", str(tmp_path))
    monkeypatch.setenv("LEDGER_MONTH", "2026-09")
    bank = _wallet_bank(dt.date(2026, 9, 1))
    bank = bank._replace(meta={**bank.meta, "person_decision": {"category": ["keep"]}})
    used = wallet_evidence.WalletEvidence(
        "fixture-prior.xlsx", bank.postings[0].account, "Assets:CN:WeChat:Main",
        dt.date(2026, 8, 31), Decimal("-8.25"), "HKD", "Prior fixture shop",
        "Prior fixture goods", serial="USED")
    unused = replace(used, date=dt.date(2026, 8, 28), amount=Decimal("3.33"),
                     serial="UNUSED", settlement_state="refund")
    current = replace(unused, source="fixture-current.xlsx", date=dt.date(2026, 9, 2),
                      amount=Decimal("4.44"), serial="CURRENT")
    monkeypatch.setattr(history, "load", lambda *args: {
        "evidence": (used, unused), "files": [used.source], "errors": [], "dependencies": {}})
    files = [{"channel": "hsbc", "code": "ok", "_entries": [bank]},
             {"channel": "wechat", "code": "ok", "_entries": [], "_wallet_evidence": [current]}]
    before = deepcopy(files)
    preview = diagnose.enrich_preview(files, CONFIG, with_report=True)
    assert files == before and files[0]["_entries"][0] is bank
    source = preview["sources"]["wechat_bill"]
    assert source["matched"] == source["unmatched_wallet"] == 1
    assert source["ambiguous_wallet"] == source["unmatched"] == 0
    assert source["prior_month_wallet"] == 2 and source["wallet_rows"] == 3
    assert [i["status"] for i in preview["issues"]] == ["missing_evidence"]
    assert preview["issues"][0]["evidence"]["wallet"]["date"] == current.date.isoformat()

    class WalletImporter:
        def wallet_evidence_for(self, filename):
            return [current]

    bank_imp, wallet_imp = object(), WalletImporter()
    extracted = [("fixture-bank.pdf", [bank], "", bank_imp),
                 ("fixture-current.xlsx", [], "", wallet_imp)]
    report_path = tmp_path / "enrich.json"
    monkeypatch.setenv(enrich.REPORT_ENV, str(report_path))
    enrich.make_hook(CONFIG, [("hsbc", bank_imp, 1), ("wechat", wallet_imp, 1)])(extracted, [])
    applied = json.loads(report_path.read_text(encoding="utf-8"))
    assert applied == preview
    final = extracted[0][1][0]
    assert final.postings == bank.postings and final.narration == bank.narration
    assert queue.txn_id(final) == queue.txn_id(bank)
    assert final.meta["person_decision"] == bank.meta["person_decision"]
    monkeypatch.setattr(close_month, "ROOT", tmp_path)
    with _quiet():
        saved = close_month.write_enrich_report("2026-09", applied)
    persisted = yaml.safe_load(saved.read_text(encoding="utf-8"))
    assert persisted["sources"] == preview["sources"] and persisted["issues"] == preview["issues"]
    assert payment_reconciliation.read(tmp_path, "2026-09") == payment_reconciliation.build(preview)


def test_irrelevant_export_conflicts_do_not_poison_this_month_and_history_errors_balance_counts(tmp_path,monkeypatch):
    from dataclasses import replace
    from importers import wallet_evidence_history as history
    bank=_wallet_bank(dt.date(2026,9,1))
    valid=wallet_evidence.WalletEvidence("current.xlsx","Assets:HK:Fixture:0001","Assets:CN:WeChat:Main",
        dt.date(2026,9,1),Decimal("-8.25"),"HKD","Current merchant","Product",serial="CURRENT")
    old=replace(valid,date=dt.date(2026,7,1),serial="OLD")
    conflict=replace(old,amount=Decimal("-9"),source="other.xlsx")
    report=enrich.run_all([],[("hsbc",[bank])],[valid,old,conflict],"2026-09",config=CONFIG,apply=False)
    source=report["sources"][enrich.SOURCE_WECHAT_BILL]
    assert source["matched"]==1 and source["evidence_conflicts"]==0 and source["other_month_wallet"]==2
    monkeypatch.setattr(history,"load",lambda *args:{"evidence":(),"files":["previous.xlsx"],
        "errors":[{"source":"previous.xlsx","detail":"前月微信账单无法读取"}],"dependencies":{}})
    groups=[("hsbc",[bank])]
    failed=enrich.run_all([],groups,[valid],"2026-09",config=CONFIG,root=tmp_path)
    src=failed["sources"][enrich.SOURCE_WECHAT_BILL]
    assert src["matched"]+src["unmatched"]+src["ambiguous"] == src["bank_rows"] == 1
    assert src["unmatched"]==1 and src["history_errors"] and groups[0][1][0].payee==bank.payee


def test_prior_file_added_replaced_and_removed_marks_target_extract_stale(tmp_path):
    from core import month_state as ms
    from core import extract_versions
    current=tmp_path/"imports/2026-08";current.mkdir(parents=True)
    (current/"hsbc-2026-08.pdf").write_bytes(b"bank fixture")
    previous=tmp_path/"imports/2026-07";previous.mkdir()
    ex=tmp_path/"ledger/extracted-2026-08.bean";ex.parent.mkdir()
    def snapshot():
        inputs = ms.input_snapshot(tmp_path, "2026-08")
        capabilities = extract_versions.manifest({"hsbc-2026-08.pdf": "hsbc"}, inputs)
        ex.write_text(ms.format_extract_trailer(inputs, "0"*16)
                      + extract_versions.format_manifest(capabilities), encoding="utf-8")
    snapshot()
    path=previous/"wechat-alt-2026-07.xlsx";path.write_bytes(b"original fixture")
    assert ms.input_changes(tmp_path,"2026-08")["wallet_dependencies_changed"]
    for data_ in (b"original fixture",b"replacement fixture"):
        snapshot()
        path.write_bytes(data_+b"changed")
    assert ms.month_state(tmp_path,"2026-08", queries=queries)["stale"]["extract"]["why"] == "钱包辅助描述依据有变动"
    snapshot()
    path.unlink()
    assert ms.input_changes(tmp_path,"2026-08")["wallet_dependencies_changed"]


def test_printed_product_round_trips_with_the_same_ids(tmp_path, monkeypatch, rules_ws):
    """写出提取产物再读回：txn_id 与贴合前一致，meta 键都在。"""
    before, out, _ents = _run_hook(tmp_path, monkeypatch)
    text = _printed(out)
    assert 'enriched_from: "wechathk_shot"' in text
    assert 'payee_raw: ""' in text
    entries, errors, _ = parser.parse_string(text)
    assert not [e for e in errors if "syntax" in type(e).__name__.lower()]
    txns = [e for e in entries if isinstance(e, data.Transaction)]
    assert sorted(queue.txn_id(e) for e in txns) == \
        sorted(queue.txn_id(e) for e in before)


# ── 识别复核：计数与原因码 ──────────────────────────────────────

def _diag_files(tmp_path, monkeypatch):
    pdf, za_imp, ents = _za_entries(tmp_path, monkeypatch)
    paths = _shot_files(tmp_path, monkeypatch)
    files = [{"name": pdf.name, "channel": "za", "code": "ok", "_entries": ents}]
    files += [{"name": p.name, "channel": "wechathk_shots", "code": "ok",
               "_entries": [], "_shot": str(p)} for p in paths]
    return files, ents


def test_identify_preview_counts_without_touching_entries(tmp_path, monkeypatch):
    files, ents = _diag_files(tmp_path, monkeypatch)
    snap = [e.payee for e in _txns(ents)]
    doc = diagnose.enrich_preview(files, CONFIG)
    s = doc["wechathk_shots"]
    assert (s["items"], s["in_month"], s["matched"], s["unmatched"]) == (7, 6, 4, 2)
    assert "unmatched_items" not in s
    assert [e.payee for e in _txns(ents)] == snap, "预演只算不改"
    shots = [f for f in files if f.get("_shot")]
    assert [f["enrich"] for f in shots] == [
        {"items": 5, "partial": 0, "unreadable": 0},
        {"items": 3, "partial": 0, "unreadable": 0}]
    assert all(f["code"] == "ok" for f in shots)


def test_mixed_shots_wallet_preview_hook_and_persisted_facts_agree(
        tmp_path, monkeypatch, rules_ws):
    from core import payment_reconciliation
    import close_month

    monkeypatch.delenv("LEDGER_ROOT", raising=False)
    monkeypatch.setenv("LEDGER_MONTH", MONTH)
    paths = _shot_files(tmp_path, monkeypatch,
                        shots=([bs.item("美团", "08-18", "10:00", "-5.55")],))
    shot = _card_row(18, "-5.55")
    shot = shot._replace(meta={**shot.meta, "decision": {"person": ["keep"]}},
                         postings=[*shot.postings, data.Posting(
                             "Expenses:Uncategorized", None, None, None, None,
                             {"original": ["keep"]})])
    cn_account = "Assets:CN:Fixture:0001"
    bank = _card_row(2, "-25", "WECHAT PAY")
    bank = bank._replace(postings=[bank.postings[0]._replace(
        account=cn_account, units=amount.Amount(Decimal("-25"), "CNY"))])
    wallet = bank._replace(date=dt.date(2026, 8, 1), narration="Wallet goods",
                           meta={"filename": "<fixture>", "serial": "W-1"})
    missing = _wallet_bank(amount_value="-0.10")
    ambiguous = _wallet_bank(amount_value="-17.00")
    groups = [("za", [shot]), ("hsbc", [missing, ambiguous]),
              ("boc", [bank]), ("wechat", [wallet])]
    evidence = [wallet_evidence.WalletEvidence(
        "wechat-2026-08.xlsx", cn_account, "Assets:CN:WeChat:Main",
        wallet.date, Decimal("-25"), "CNY", "Shop", "Wallet goods", serial="W-1")]
    evidence += [wallet_evidence.WalletEvidence(
        "wechat-2026-08.xlsx", ambiguous.postings[0].account,
        "Assets:CN:WeChat:Main", ambiguous.date, Decimal("-17"), "HKD",
        "Shop", "Ambiguous goods", serial=serial) for serial in ("A", "B")]
    before = deepcopy((groups, evidence, CONFIG))
    refs = [(entries, [(e, e.meta, e.postings) for e in entries])
            for _, entries in groups]
    report_path = tmp_path / "enrich.json"
    report_path.write_text("sentinel", encoding="utf-8")
    monkeypatch.setenv(enrich.REPORT_ENV, str(report_path))
    disk_before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    planned = []
    real_mirrors = enrich._choose_cash_mirrors

    def capture_plan(owned, *args, **kwargs):
        real_mirrors(owned, *args, **kwargs)
        planned.append(deepcopy(owned))

    monkeypatch.setattr(enrich, "_choose_cash_mirrors", capture_plan)
    preview = enrich.run_all(paths, groups, evidence, MONTH, CONFIG, apply=False)
    files = [{"channel": cid, "code": "ok", "_entries": entries,
              "_wallet_evidence": evidence if cid == "wechat" else []}
             for cid, entries in groups]
    files += [{"name": p.name, "code": "ok", "_shot": str(p)} for p in paths]
    identified = diagnose.enrich_preview(files, CONFIG, with_report=True)
    expected = deepcopy(preview)
    expected["sources"]["wechathk_shots"].pop("unmatched_items")
    assert identified == expected
    assert payment_reconciliation.build(identified) == payment_reconciliation.build(preview)
    assert (groups, evidence, CONFIG) == before
    for (_, entries), (original, transactions) in zip(groups, refs):
        assert entries is original
        for e, (old, meta, postings) in zip(entries, transactions):
            assert e is old and e.meta is meta and e.postings is postings
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == disk_before
    assert planned[0][0][1][0].meta["enriched_from"] == "wechathk_shot"
    assert planned[0][0][1][0].postings[1].account == "Expenses:Food"
    assert planned[0][2][1] == []
    assert planned[0][3][1][0].meta["cash_primary"] == "wallet"

    class WalletImporter:
        def wallet_evidence_for(self, filename):
            return evidence

    imps = [object(), object(), object(), WalletImporter()]
    shot_imp = ws.Importer()
    registry = [(cid, imp, 1) for (cid, _), imp in zip(groups, imps)]
    extracted = [(f"fixture-{cid}", entries, "", imp)
                 for (cid, entries), imp in zip(groups, imps)]
    registry.append(("wechathk_shots", shot_imp, ws.VERSION))
    extracted += [(str(p), [], "", shot_imp) for p in paths]
    with _quiet():
        enrich.make_hook(CONFIG, registry)(extracted, [])
    applied = json.loads(report_path.read_text(encoding="utf-8"))
    assert all(plan == groups for plan in planned)
    assert queue.txn_id(groups[0][1][0]) == queue.txn_id(shot)
    assert groups[0][1][0].postings[0] == shot.postings[0]
    assert queue.txn_id(groups[3][1][0]) == queue.txn_id(wallet)
    assert groups[3][1][0].postings == wallet.postings
    assert applied["sources"]["wechathk_shots"].pop("reclassified") == 1
    assert applied == preview
    counts = preview["sources"]["wechat_bill"]
    assert (counts["bank_rows"], counts["matched"], counts["unmatched"],
            counts["ambiguous"]) == (3, 1, 1, 1)
    assert {i["status"] for i in preview["issues"]} == {"unmatched", "ambiguous"}
    monkeypatch.setattr(close_month, "ROOT", tmp_path)
    with _quiet():
        close_month.write_enrich_report(MONTH, applied)
    assert payment_reconciliation.read(tmp_path, MONTH) == payment_reconciliation.build(preview)


def test_identify_preview_reports_ocr_unavailable(tmp_path, monkeypatch):
    files, _ents = _diag_files(tmp_path, monkeypatch)

    def boom(path, ocr=None):
        raise ws.OcrUnavailable("这台电脑读不了截图", log="no zh-Hans recognizer")

    monkeypatch.setattr(ws, "parse_file", boom)
    doc = diagnose.enrich_preview(files, CONFIG)
    assert doc["wechathk_shots"]["status"] == "ocr_unavailable"
    shots = [f for f in files if f.get("_shot")]
    assert all(f["code"] == "ocr_unavailable" for f in shots)
    assert all(f["detail"] == "这台电脑读不了截图" for f in shots)


def test_identify_preview_flags_a_shot_with_nothing_on_it(tmp_path, monkeypatch):
    files, _ents = _diag_files(tmp_path, monkeypatch)
    real = ws.parse_file

    def empty_second(path, ocr=None):
        if Path(path).name.endswith("-2.png"):
            return {"items": [], "partial": 0, "unreadable": 0, "sections": []}
        return real(path)

    monkeypatch.setattr(ws, "parse_file", empty_second)
    diagnose.enrich_preview(files, CONFIG)
    codes = {f["name"]: f["code"] for f in files if f.get("_shot")}
    assert codes == {f"wechathk-{MONTH}-1.png": "ok",
                     f"wechathk-{MONTH}-2.png": "unsupported"}


def _fake_identify(tmp_path, monkeypatch, diag):
    d = tmp_path / "imports" / MONTH
    d.mkdir(parents=True, exist_ok=True)
    for f in diag["files"]:
        (d / f["name"]).write_bytes(b"x")

    class P:
        returncode = 0
        stdout = "DIAGNOSE " + json.dumps(diag, ensure_ascii=False) + "\n"
        stderr = ""

    monkeypatch.setattr(uploads.subprocess, "run", lambda *a, **k: P())
    return uploads.identify(tmp_path, MONTH)


def test_upload_identify_carries_enrich_counts_and_never_blocks(tmp_path, monkeypatch):
    summary = {"wechathk_shots": {"files": 2, "status": "ocr_unavailable",
                                  "items": 0, "matched": 0, "unmatched": 0}}
    diag = {"month": MONTH, "enrich": summary, "files": [
        {"name": f"za-{MONTH}.pdf", "recognized": True, "importer": "za",
         "channel": "za", "code": "ok", "window": None, "log": None},
        {"name": f"wechathk-{MONTH}-1.png", "recognized": True,
         "importer": "wechathk", "channel": "wechathk_shots",
         "code": "ocr_unavailable", "detail": "这台电脑读不了截图（合成）",
         "log": "no zh-Hans recognizer", "window": None},
    ]}
    r = _fake_identify(tmp_path, monkeypatch, diag)
    rows = {f["name"]: f for f in r["files"]}
    shot = rows[f"wechathk-{MONTH}-1.png"]
    assert shot["role"] == "enrichment"
    assert shot["reason"]["code"] == "ocr_unavailable"
    assert shot["reason"]["detail"] == "这台电脑读不了截图（合成）"
    assert rows[f"za-{MONTH}.pdf"]["role"] == "source"
    assert rows[f"za-{MONTH}.pdf"]["enrich"] is None
    assert r["blocking"] is False, "辅助单据读不了不挡下一步"
    assert r["enrich"] == summary


def test_upload_identify_ok_shot_detail_has_the_count(tmp_path, monkeypatch):
    diag = {"month": MONTH, "files": [
        {"name": f"wechathk-{MONTH}-1.png", "recognized": True,
         "importer": "wechathk", "channel": "wechathk_shots", "code": "ok",
         "enrich": {"items": 9, "partial": 1, "unreadable": 0}, "window": None}]}
    r = _fake_identify(tmp_path, monkeypatch, diag)
    f = r["files"][0]
    assert f["enrich"] == {"items": 9, "partial": 1, "unreadable": 0}
    assert f["reason"]["detail"] == "已识别为微信香港交易记录截图，这张读出 9 条交易"
    assert r["enrich"] is None and r["blocking"] is False


def test_upload_identify_still_blocks_on_a_bad_bill(tmp_path, monkeypatch):
    diag = {"month": MONTH, "files": [
        {"name": f"za-{MONTH}.pdf", "recognized": False, "importer": None,
         "channel": None, "code": "unsupported", "window": None, "log": None},
        {"name": f"wechathk-{MONTH}-1.png", "recognized": True,
         "importer": "wechathk", "channel": "wechathk_shots", "code": "ok",
         "enrich": {"items": 1, "partial": 0, "unreadable": 0}, "window": None}]}
    assert _fake_identify(tmp_path, monkeypatch, diag)["blocking"] is True


# ── 渠道册 / 资产选择 / 上传 ────────────────────────────────────

def test_channel_is_an_enrichment_role_with_multi_files():
    c = channels.by_id("wechathk_shots")
    assert channels.is_enrichment(c) and channels.is_multi(c)
    assert c["enriches"] == ["za", "hsbc"]
    assert not c.get("accounts")
    assert c not in channels.asset_channels()
    assert all(not channels.is_enrichment(x) for x in channels.asset_channels())


def test_catalog_marks_role(tmp_path):
    from flask import Flask
    import api_ops
    app = Flask(__name__)
    api_ops.register(app, tmp_path, scripts_root=tmp_path)
    d = app.test_client().get("/api/catalog").get_json()
    by = {c["id"]: c for c in d["channels"]}
    assert by["wechathk_shots"]["role"] == "enrichment"
    assert by["wechathk_shots"]["enriches"] == ["za", "hsbc"]
    assert by["wechathk_shots"]["multi"] is True
    assert by["za"]["role"] == "source" and by["za"]["multi"] is False
    assert by["za"]["enriches"] is None


def test_setup_refuses_enrichment_channels(tmp_path):
    with pytest.raises(setup.SetupError) as e:
        setup.save(tmp_path, [{"channel": "wechathk_shots"}])
    assert e.value.field == "channel"
    assert "辅助单据" in str(e.value)


PNG = b"\x89PNG\r\n\x1a\n" + b"synthetic"


def test_multi_upload_numbers_files_and_keeps_extension(tmp_path):
    r1 = uploads.save(tmp_path, MONTH, "wechathk_shots", "IMG_1.PNG", PNG + b"1")
    r2 = uploads.save(tmp_path, MONTH, "wechathk_shots", "IMG_2.jpeg", PNG + b"2")
    assert r1["name"] == f"wechathk-{MONTH}-1.png"
    assert r2["name"] == f"wechathk-{MONTH}-2.jpeg"
    assert r1["seq"] < r2["seq"]
    # 同一张再拖一次：零副作用
    r3 = uploads.save(tmp_path, MONTH, "wechathk_shots", "again.png", PNG + b"1")
    assert r3 == {**r3, "name": r1["name"], "unchanged": True}
    files = sorted(p.name for p in (tmp_path / "imports" / MONTH).iterdir()
                   if not p.name.startswith("."))
    assert files == [r1["name"], r2["name"]]


def test_multi_upload_refuses_csv_and_other_types(tmp_path):
    for name in ("a.csv", "a.pdf", "a.gif"):
        with pytest.raises(uploads.UploadError):
            uploads.save(tmp_path, MONTH, "wechathk_shots", name, PNG)


def test_state_groups_shots_as_enrichment_not_missing(tmp_path):
    setup.save(tmp_path, [{"channel": "za", "tail": "0002"}])
    st = uploads.state(tmp_path, MONTH)
    assert [r["id"] for r in st["enrichment"]] == ["wechathk_shots"]
    assert st["enrichment"][0]["uploaded"] is False
    assert [m["channel"] for m in st["missing"]] == ["za"]      # 只缺账单
    uploads.save(tmp_path, MONTH, "za", "s.pdf", b"%PDF-1.4 synthetic")
    uploads.save(tmp_path, MONTH, "wechathk_shots", "1.png", PNG + b"1")
    uploads.save(tmp_path, MONTH, "wechathk_shots", "2.jpg", PNG + b"2")
    st = uploads.state(tmp_path, MONTH)
    row = st["enrichment"][0]
    assert row["uploaded"] is True and row["role"] == "enrichment"
    assert [f["name"] for f in row["files"]] == [f"wechathk-{MONTH}-1.png",
                                                 f"wechathk-{MONTH}-2.jpg"]
    assert st["unknown"] == [] and st["complete"] is True


def test_state_without_za_hides_the_group_unless_files_exist(tmp_path):
    setup.save(tmp_path, [{"channel": "alipay_cn"}])
    assert uploads.state(tmp_path, MONTH)["enrichment"] == []
    uploads.save(tmp_path, MONTH, "wechathk_shots", "1.png", PNG)
    st = uploads.state(tmp_path, MONTH)
    assert [r["id"] for r in st["enrichment"]] == ["wechathk_shots"]
    assert st["unknown"] == []


def test_wrong_month_shot_is_reported_as_unknown(tmp_path):
    setup.save(tmp_path, [{"channel": "za", "tail": "0002"}])
    d = tmp_path / "imports" / MONTH
    d.mkdir(parents=True)
    (d / "wechathk-2026-09-1.png").write_bytes(PNG)
    st = uploads.state(tmp_path, MONTH)
    assert [u["name"] for u in st["unknown"]] == ["wechathk-2026-09-1.png"]
    assert st["enrichment"][0]["files"] == []


# ── 编排器：报告落盘、留档、队列标记 ─────────────────────────────

def test_write_enrich_report_and_archive(tmp_path, monkeypatch, rules_ws):
    import close_month
    monkeypatch.setattr(close_month, "ROOT", tmp_path)
    rep_path = tmp_path / "enrich.json"
    _run_hook(tmp_path, monkeypatch, report=rep_path)
    rep = close_month.read_enrich_report(rep_path)
    with _quiet():
        p = close_month.write_enrich_report(MONTH, rep)
    doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    assert p == tmp_path / "review" / f"{MONTH}-enrich.yaml"
    assert doc["sources"]["wechathk_shots"]["matched"] == 4
    assert "不入账" in doc["note"]
    close_month.archive_review(MONTH)
    assert (tmp_path / "reports" / MONTH / f"enrich-{MONTH}.yaml").read_text(
        encoding="utf-8") == p.read_text(encoding="utf-8")
    # 下一次提取没有截图了：旧报告删掉，不留着说谎
    close_month.write_enrich_report(MONTH, None)
    assert not p.exists()
    assert close_month.read_enrich_report(tmp_path / "nope.json") is None


@pytest.mark.parametrize("report", [
    {"sources": {"wechat_bill": {"unmatched_wallet": 1}},
     "issues": [{"source": "wechat_bill", "status": "missing_evidence",
                 "group_id": None, "evidence": {"wallet": {
                     "date": "2026-08-06", "amount": "3.33", "currency": "CNY",
                     "merchant": "Fixture shop", "source": {"file": "fixture.xlsx", "line": None}}}}],
     "blocking": False},
    {"sources": {}, "issues": [{"source": "payment", "status": "parse_failed",
                                 "detail": "Fixture read failure"}], "blocking": True},
    {"blocking": True},
    {"groups": [{"id":"set-synthetic-success","level":"set","assignment":"stable_display",
                 "unique":False,"bank_members":[],"wallet_members":[]}]},
    {"sources": {"wechathk_shots": {"status": "ocr_unavailable", "matched": 0,
                                   "detail": "Fixture OCR unavailable"}}},
])
def test_enrich_writer_reader_preserve_reconciliation_and_failure_boundaries(
        tmp_path, monkeypatch, report):
    import close_month
    from core import payment_reconciliation

    monkeypatch.setattr(close_month, "ROOT", tmp_path)
    report = {"version": enrich.VERSION, "month": MONTH, **report}
    original = deepcopy(report)
    path = tmp_path / "enrich.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    read = close_month.read_enrich_report(path)
    assert read == report
    with _quiet():
        saved = close_month.write_enrich_report(MONTH, read)
    doc = yaml.safe_load(saved.read_text(encoding="utf-8"))
    assert doc["sources"] == report.get("sources", {})
    assert doc["issues"] == report.get("issues", [])
    assert doc["groups"] == report.get("groups", [])
    assert doc["blocking"] == report.get("blocking", False)
    assert doc["month"] == MONTH and doc["version"] == enrich.VERSION and doc["note"]
    assert payment_reconciliation.read(tmp_path, MONTH) == payment_reconciliation.build(report)
    assert report == original
    close_month.write_enrich_report(MONTH, None)
    assert not saved.exists()
    assert payment_reconciliation.read(tmp_path, MONTH) == payment_reconciliation.build(None)


@pytest.mark.parametrize("text", ["", "broken", "null", "[]", "{}",
                                   '{"sources": {}, "issues": [], "blocking": false}'])
def test_enrich_report_reader_absent_or_invalid_means_no_auxiliary(tmp_path, text):
    import close_month
    path = tmp_path / "empty.json"
    path.write_text(text, encoding="utf-8")
    assert close_month.read_enrich_report(path) is None


def test_failed_preview_keeps_deep_inputs_files_and_config_sentinel(tmp_path, monkeypatch):
    from china_bean_importers.common import BillDetailMapping, SAME_AS_NARRATION

    bank = _wallet_bank()
    bank.meta["decision"] = {"person": ["keep"]}
    groups = [("hsbc", [bank])]
    mapping = BillDetailMapping(narration_keywords=["Fixture"],
                                payee_keywords=SAME_AS_NARRATION,
                                destination_account="Expenses:Fixture")
    caller_config = {**CONFIG, "nested": {"original": ["keep"]},
                     "detail_mappings": [mapping]}
    evidence = [wallet_evidence.WalletEvidence(
        "wechat-2026-08.xlsx", bank.postings[0].account, "Assets:CN:WeChat:Main",
        bank.date, bank.postings[0].units.number, "HKD", "Fixture", "Goods")]
    before = deepcopy((groups, evidence, caller_config),
                      {id(SAME_AS_NARRATION): SAME_AS_NARRATION})

    def mutate_owned(owned, items, month, config=None, **kwargs):
        assert config is not caller_config
        assert config["detail_mappings"][0].payee_keywords is SAME_AS_NARRATION
        assert irules.classify(config, "", "Fixture", "Expenses:Uncategorized", txn=bank) == "Expenses:Fixture"
        owned[0][1][0].meta["decision"]["person"].append("speculative")
        owned[0][1][0].postings[0] = owned[0][1][0].postings[0]._replace(account="Assets:Fixture")
        config["nested"]["original"].append("speculative")
        config["detail_mappings"][0].narration_keywords.append("speculative")
        raise ValueError("fixture plan failed")

    monkeypatch.setattr(enrich, "run_wallet", mutate_owned)
    report_path = tmp_path / "enrich.json"
    report_path.write_text("sentinel", encoding="utf-8")
    monkeypatch.setenv(enrich.REPORT_ENV, str(report_path))
    disk_before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    with pytest.raises(ValueError, match="fixture plan failed"):
        enrich.run_all([], groups, evidence, MONTH, caller_config, apply=False)
    assert (groups, evidence, caller_config) == before
    assert groups[0][1][0] is bank
    assert caller_config["detail_mappings"][0] is mapping
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == disk_before


def test_archive_header_mentions_enrich_only_when_present(tmp_path, monkeypatch):
    import close_month
    monkeypatch.setattr(close_month, "ROOT", tmp_path)
    ex = tmp_path / "extracted.bean"
    ex.write_text(";; x\n", encoding="utf-8")
    with _quiet():
        a = close_month.archive_extract(MONTH, ex, versions={"za": 1}, seq=1)
        # 未结账月只留最新一份留档（F-79），第一份要在第二次留档之前读
        ta = a.read_text(encoding="utf-8")
        rep = {"version": 1, "sources": {"wechathk_shots": {
            "status": "ok", "in_month": 3, "matched": 2, "unmatched": 1}}}
        b = close_month.archive_extract(MONTH, ex, versions={"za": 1}, seq=2,
                                        enrich=rep)
    assert ";; enrich:" not in ta
    tb = b.read_text(encoding="utf-8")
    assert ";; enrich: v1" in tb and "贴上 2 条" in tb


def test_queue_items_carry_the_enrich_mark(tmp_path, monkeypatch, rules_ws):
    """还在待分类的贴合行进队列时带 `enrich`；没贴过的条目没有这个键。"""
    import close_month
    rules_ws.write_text("rules: []\n", encoding="utf-8")
    R._cache.clear()
    _b, _o, ents = _run_hook(tmp_path, monkeypatch)
    items = close_month.scan_items(_txns(ents))
    marked = [it for it in items if it.get("enrich")]
    assert {it["payee"] for it in marked} == {"美团", "中铁网络", "美团平台商户"}
    assert all(it["enrich"]["from"] == "wechathk_shot" for it in marked)
    assert all(it["enrich"]["ref"].startswith("wechathk-") for it in marked)
    plain = [it for it in items if not it.get("enrich")]
    assert plain and all("enrich" not in it for it in plain)


# ── 全链路：真子进程 + 真 OCR（合成截图） ───────────────────────

def _sandbox(root):
    from tests.fixtures.instance_setup import write_setup
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "config" / "rules.yaml").write_text(RULES, encoding="utf-8")
    (root / "config" / "policy.yaml").write_text(
        (ROOT / "config" / "policy-template.yaml").read_text(encoding="utf-8"),
        encoding="utf-8")
    write_setup(root, [{"channel": "za", "tail": "0002"}])
    d = root / "imports" / MONTH
    d.mkdir(parents=True, exist_ok=True)
    return d


def test_full_chain_with_real_ocr(tmp_path):
    ok, why = ws.ocr_available()
    if not ok:
        pytest.skip(f"这台机器没有中文 OCR 能力：{why.log or why.detail}")
    if not bs.fonts_available():
        pytest.skip("没有微软雅黑字体，画不了合成截图")
    pytest.importorskip("PIL")
    d = _sandbox(tmp_path)
    bs.build_za_pdf(d / f"za-{MONTH}.pdf", ZA_ROWS)
    bs.render_shot(d / f"wechathk-{MONTH}-1.png", SHOT_1)
    bs.render_shot(d / f"wechathk-{MONTH}-2.png", SHOT_2)
    out = tmp_path / "extracted.bean"
    rep = tmp_path / "enrich.json"
    env = dict(os.environ, PYTHONUTF8="1", LEDGER_ROOT=str(tmp_path),
               LEDGER_MONTH=MONTH, **{enrich.REPORT_ENV: str(rep)})
    r = subprocess.run([sys.executable, "import.py", "extract", str(d), "-o",
                        str(out)], cwd=str(ROOT), env=env, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=300)
    assert r.returncode == 0, r.stderr[-800:]
    # 真子进程的 stderr：钩子那句是调试级（F-77 ①），不与编排器阶段行重复
    from core import runs
    hook_lines = [ln for ln in r.stderr.splitlines() if "微信香港截图：" in ln]
    assert len(hook_lines) == 1 and \
        hook_lines[0].startswith(runs.LOG_DEBUG_PREFIX + "[贴合] "), hook_lines
    s = json.loads(rep.read_text(encoding="utf-8"))["sources"]["wechathk_shots"]
    assert (s["items"], s["in_month"], s["matched"], s["unmatched"],
            s["ambiguous"]) == (7, 6, 4, 2, 1)
    entries, _e, _o = parser.parse_file(str(out))
    txns = [e for e in entries if isinstance(e, data.Transaction)]
    by = {(e.date.isoformat(), str(e.postings[0].units.number)): e for e in txns}
    assert by[("2026-08-18", "-5.55")].payee == "美团"
    assert by[("2026-08-18", "-5.55")].postings[1].account == "Expenses:Food"
    assert by[("2026-08-19", "-67.89")].postings[1].account == "Expenses:Transport"
    text = out.read_text(encoding="utf-8")
    assert f"**** {d / f'wechathk-{MONTH}-1.png'}" in text   # 空分节：认领了、不生分录

    # 识别复核走同一条子进程链：截图读出几条、贴合预演几条
    res = uploads.identify(tmp_path, MONTH, scripts_root=ROOT)
    rows = {f["name"]: f for f in res["files"]}
    assert rows[f"wechathk-{MONTH}-1.png"]["enrich"]["items"] == 5
    assert rows[f"wechathk-{MONTH}-1.png"]["reason"]["code"] == "ok"
    assert res["enrich"]["wechathk_shots"]["matched"] == 4
    assert res["blocking"] is False


def test_stage_extract_with_screenshots(tmp_path, monkeypatch, capsys):
    """编排器整段：阶段行把截图与账单分开数、贴合那一行、报告落盘、
    提取产物带贴合结果。真子进程 + 真 OCR，机器没有中文 OCR 时 skip。"""
    ok, why = ws.ocr_available()
    if not ok:
        pytest.skip(f"这台机器没有中文 OCR 能力：{why.log or why.detail}")
    if not bs.fonts_available():
        pytest.skip("没有微软雅黑字体，画不了合成截图")
    pytest.importorskip("PIL")
    import close_month
    from core.engines import report_common
    d = _sandbox(tmp_path)
    (tmp_path / "config" / "durables.yaml").write_text("", encoding="utf-8")
    (tmp_path / "ledger" / "2026").mkdir(parents=True)
    (tmp_path / "accounts.bean").write_text("", encoding="utf-8")
    (tmp_path / "main.bean").write_text('include "accounts.bean"\n', encoding="utf-8")
    bs.build_za_pdf(d / f"za-{MONTH}.pdf", ZA_ROWS)
    bs.render_shot(d / f"wechathk-{MONTH}-1.png", SHOT_1)
    bs.render_shot(d / f"wechathk-{MONTH}-2.png", SHOT_2)
    monkeypatch.setattr(close_month, "ROOT", tmp_path)
    monkeypatch.setattr(report_common, "ROOT", tmp_path)
    close_month.stage_extract(MONTH)
    out = capsys.readouterr().out
    assert "识别 1 份账单、2 张辅助截图…" in out
    assert "识别完成：1 份可读" in out
    assert "微信香港截图：识别出 6 条本月交易（去重后），贴上 4 条，未配对 2 条" in out
    rep = yaml.safe_load((tmp_path / "review" / f"{MONTH}-enrich.yaml")
                         .read_text(encoding="utf-8"))
    assert rep["sources"]["wechathk_shots"]["matched"] == 4
    text = (tmp_path / "ledger" / f"extracted-{MONTH}.bean").read_text(encoding="utf-8")
    assert '"美团" "WeChat Pay Hong Kong"' in text
    assert 'enriched_from: "wechathk_shot"' in text
    arcs = list((tmp_path / "archives" / "extracts" / MONTH).glob("*-extracted.bean"))
    assert arcs and f";; enrich: v{enrich.VERSION}" in arcs[0].read_text(encoding="utf-8")
