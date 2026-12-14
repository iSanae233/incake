"""Render prepared register and policy rows to an Excel workbook."""
from itertools import zip_longest

from openpyxl.styles import Alignment, Font, PatternFill

from core.contracts.report_export import REGISTER_SHEETS
from core.report_language import bilingual, cutoff_title
from scripts.statement_sheets import print_layout, printable_chunks, wrap_print_text


FONT = "Arial"
BASE = Font(name=FONT, size=11)
BOLD = Font(name=FONT, size=11, bold=True)
TITLE = Font(name=FONT, size=14, bold=True)
SUB = Font(name=FONT, size=10, color="666666")
HEADER_FILL = PatternFill("solid", fgColor="DDDDDD")
NUMFMT = '#,##0.00;(#,##0.00);"-"'


def put(ws, row, values, font=BASE, fill=None, numfmts=None):
    for i, v in enumerate(values, 1):
        c = ws.cell(row=row, column=i, value=v)
        c.font = font
        if fill:
            c.fill = fill
        if numfmts and numfmts.get(i):
            c.number_format = numfmts[i]
    return row + 1


def _fmt_val(v):
    """政策值渲染。None 用「—」而不是留空——附注里的空白会被读成「无」。"""
    if v is None:
        return "—"
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, dict):
        return "；".join(f"{k} {_fmt_val(x)}" for k, x in v.items())
    if isinstance(v, (list, tuple)):
        return "、".join(_fmt_val(x) for x in v)
    return str(v)


def fixed_assets_sheet(ws, model, *, locale="zh-CN"):
    r = put(ws, 1, [bilingual(locale, f"固定资产台账（截至 {model.date}）",
                                      f"Fixed Asset Register | {cutoff_title(str(model.date))}")], TITLE)
    r = put(ws, r, [model.subtitle], SUB)
    r += 1
    headers = ["名称", "购置日", "原值", "币种", "寿命(月)", "残值率",
               "本月折旧", "已提期数", "累计折旧", "净值"]
    if locale == "en":
        headers = ["Name", "Acquisition date", "Cost", "Currency", "Useful life (months)", "Residual value rate",
                   "Depreciation this month", "Periods depreciated", "Accumulated depreciation", "Carrying amount"]
    r = put(ws, r, headers, BOLD, HEADER_FILL)
    nf = {3: NUMFMT, 7: NUMFMT, 9: NUMFMT, 10: NUMFMT}
    for row in model.rows:
        r = put(ws, r, row, BASE, numfmts=nf)
    for row in model.totals:
        r = put(ws, r, row, BOLD, HEADER_FILL, numfmts=nf)
    if not model.totals:
        put(ws, r, [bilingual(locale, "合计（无资产）", "Total (no assets)")], BOLD, HEADER_FILL)
    for col, w in {"A": 34, "B": 12, "C": 12, "D": 7, "E": 9, "F": 8,
                   "G": 10, "H": 9, "I": 12, "J": 12}.items():
        ws.column_dimensions[col].width = w


def investments_sheet(ws, model, *, locale="zh-CN"):
    base = model.functional_currency
    r = put(ws, 1, [bilingual(locale, f"投资与加密资产台账（截至 {model.date}）",
                              f"Investment and Crypto Asset Register | {cutoff_title(str(model.date))}")], TITLE)
    r = put(ws, r, [model.subtitle], SUB)
    r += 1

    # ---- 单位成本模式 ----
    r = put(ws, r, [bilingual(locale, "一、单位成本持仓与市场行情", "1. Unit-cost holdings and market quotes")], BOLD)
    headers = ["科目", "代码/币种", "数量", "成本合计", "计价币", "月末价",
               "市值", f"汇率→{base}", f"市值{base}", f"成本{base}", f"累计公允调整{base}",
               f"批次法成本（{model.cost_method}）",
               "与账面成本差异"]
    if locale == "en":
        headers = ["Account", "Symbol / currency", "Quantity", "Total cost", "Quote currency", "Closing price",
                   "Market value", f"Rate to {base}", f"Market value ({base})", f"Cost ({base})", f"Cumulative FV adjustment ({base})",
                   f"Register cost ({model.cost_method})", "Difference from booked cost"]
    r = put(ws, r, headers, BOLD, HEADER_FILL)
    nf = {3: "#,##0.00000000", 4: NUMFMT, 6: NUMFMT, 7: NUMFMT,
          8: "0.0000", 9: NUMFMT, 10: NUMFMT, 11: NUMFMT,
          12: NUMFMT, 13: NUMFMT}
    for rows, adjustment in model.groups:
        for row in rows:
            r = put(ws, r, row, BASE, numfmts=nf)
        if adjustment is not None:
            marker = [None] * 10 + [adjustment]
            # In a shared register, keep independent empty-group markers off other holdings.
            if not rows and model.shared_adjustments:
                r = put(ws, r, marker, BASE, numfmts=nf)
            else:
                put(ws, r - 1, marker, BASE, numfmts=nf)
    for shared in model.shared_adjustments:
        heading = bilingual(locale, "共享公允价值调整", "Shared fair value adjustment")
        identity = shared.account if shared.label == shared.account else f"{shared.label} ({shared.account})"
        put(ws, r, [f"{heading} {identity}"] + [None] * 9 + [float(shared.amount)],
            BOLD, numfmts={11: '#,##0.00;(#,##0.00);0.00'})
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=10)
        r += 1

    r = put(ws, r, [bilingual(locale, f"「批次法成本」按会计政策 fair_value.cost_method"
                    f"（本月有效：{model.cost_method}）以投资批次辅助账"
                    "（core/lots.py）重放取得与处置事件算出，币种同「计价币」列。"
                    "与账面成本的差异来自数据源结转口径与政策成本法口径之别，"
                    "**不是差错**，仅供勾稽参考：账簿的已实现/未实现拆分以数据源成交记录"
                    "为准，本两列只供辅助核对，不进三大表。法币现金行与批次事件不完整的行列「—」。",
                              f"Register cost uses the effective cost method ({model.cost_method}) and the purchase and disposal records. "
                              "Differences from booked cost are shown for reconciliation. The source transactions determine the split "
                              "between realized and unrealized profit or loss in the ledger. The two register columns do not change the financial statements. "
                              "Fiat cash and incomplete lot histories are shown as a dash.")], SUB)
    r += 1
    # ---- 净值快照模式 ----
    r = put(ws, r, [bilingual(locale, "二、净值快照模式（月末净值即公允价值）", "2. Holdings valued at month-end NAV")], BOLD)
    r = put(ws, r, bilingual(locale, ["科目", "币种", "期末净值（账面）", "最近快照日期"],
                             ["Account", "Currency", "Closing NAV (booked)", "Latest snapshot date"]), BOLD, HEADER_FILL)
    nf2 = {3: NUMFMT}
    for row in model.snapshots:
        r = put(ws, r, row, BASE, numfmts=nf2)
    for col, w in {"A": 26, "B": 11, "C": 16, "D": 13, "E": 8, "F": 12,
                   "G": 14, "H": 10, "I": 13, "J": 13, "K": 15,
                   "L": 18, "M": 16}.items():
        ws.column_dimensions[col].width = w


def policy_sheet(ws, month, lines, *, locale="zh-CN"):
    r = put(ws, 1, [bilingual(locale, f"口径说明（{month} 有效口径）", f"Accounting Basis | {month}")], TITLE)
    r += 1
    for line in lines:
        r = put(ws, r, [line])
    ws.column_dimensions["A"].width = 110




CHANGE_COLS = ["变更编号", "生效期间", "变更类别", "披露依据", "准则依据", "适用方式",
               "变更项目", "变更前", "变更后", "影响", "变更理由", "决议日期"]


def _amendment_table(ws, r, title, recs, *, locale="zh-CN"):
    """一条修订一个块，块内一行一个被改的键；修订级字段只写首行。"""
    r = put(ws, r, [title], BOLD)
    columns = bilingual(locale, CHANGE_COLS,
        ["Decision", "Effective period", "Type", "Disclosure basis", "Standard", "Application",
         "Setting", "Before", "After", "Financial impact", "Recorded reason", "Decision date"])
    r = put(ws, r, columns, BOLD, HEADER_FILL)
    for rec in recs:
        effect = bilingual(locale, "；", "\n").join(rec["effect_lines"])
        if rec.get("effect_scope") == "decision":
            effect = bilingual(locale, "整项决议的影响（确认时）：", "Impact at the decision date:\n") + effect
        reason = rec["reason"] or "—"
        effect_parts = printable_chunks(effect, 39) if locale == "en" else (effect,)
        reason_parts = printable_chunks(reason, 39) if locale == "en" else (reason,)
        for i, c in enumerate(rec["changes"]):
            head = i == 0
            change = ((c["label"], c["before_text"], c["after_text"]) if "label" in c
                      else (c["key"], _fmt_val(c["before"]), _fmt_val(c["after"])))
            r = put(ws, r, [
                rec["id"] if head else None,
                bilingual(locale, f"{rec['effective_from']} 起", f"From {rec['effective_from']}") if head else None,
                rec["basis_cn"] if head else None,
                (rec["disclosure_ref"] or "不适用（非会计变更）") if head else None,
                c["standard"],
                ((rec["apply_cn"] + bilingual(locale, "。", ". ") + rec["application_basis_text"]) if rec.get("application_basis_text")
                 else rec["apply_cn"]) if head else None,
                *change,
                effect_parts[0] if head else None,
                reason_parts[0] if head else None,
                (rec["decided_on"] or "—") if head else None,
            ])
            if head:
                for extra_effect, extra_reason in zip_longest(effect_parts[1:], reason_parts[1:]):
                    r = put(ws, r, [None] * 9 + [extra_effect, extra_reason])
    return r


def policy_changes_sheet(ws, month, disclosure, *, locale="zh-CN"):
    d = disclosure
    legacy = d.get("legacy", False)

    r = put(ws, 1, [bilingual(locale, f"会计政策与会计估计变更（截至 {month}）",
                              f"Changes in Accounting Policies and Estimates | {month}")], TITLE)
    intro = ("会计政策变更依 IAS 8.29 披露；会计估计变更依 IAS 8.39-40 披露，"
             "按 IAS 8.36 未来适用、前期不重述；技术参数调整不构成会计变更，"
             "列示备查。记录源：config/policy-changes.yaml（追加式，入 git 留痕）。"
             if legacy else "会计政策变更按 IAS 8.29 披露。会计估计变更按 IAS 8.39-40 披露。"
             "各项决议的适用方式与影响见下表。")
    if locale == "en":
        intro = "Accounting policy changes follow IAS 8.29. Accounting estimate changes follow IAS 8.39–40."
        intro += (" Estimates apply prospectively under IAS 8.36. The policy decision log is retained in config/policy-changes.yaml."
                  if legacy else " See the application and financial impact of each decision below.")
    r = put(ws, r, [intro], SUB)
    r += 1
    if d["genesis_month"]:
        baseline = f"首次结账的政策基线冻结于 {d['genesis_month']}。"
        if legacy:
            baseline = (f"首次结账政策基线冻结于 {d['genesis_month']}，"
                        "以下为该基线之后的全部变更。")
        if locale == "en":
            baseline = f"The policy baseline was frozen at the first close in {d['genesis_month']}."
            if legacy:
                baseline += " All subsequent changes are listed below."
        r = put(ws, r, [baseline], SUB)
        r += 1

    if not d["effective"] and not d["future"]:
        r = put(ws, r, [bilingual(locale, "本期及以前期间无会计政策变更、会计估计变更。",
                                      "No changes in accounting policies or estimates in this or earlier periods.")], BOLD)
        if legacy:
            put(ws, r, [bilingual(locale, "已锁定政策键与首次结账基线的任何漂移，由 config/policy.py:check() "
                                    "在每次结账前硬校验拦截。",
                                    "Each close verifies that locked policy settings still agree with the approved baseline.")], SUB)
        ws.column_dimensions["A"].width = 110
        return

    if d["effective"]:
        r = _amendment_table(ws, r, bilingual(locale, "一、本期及以前期间已生效的变更",
                                                   "1. Changes effective in this or earlier periods"), d["effective"], locale=locale)
    if d["future"]:
        r += 1
        _amendment_table(ws, r, bilingual(locale, "二、已决议、自以后期间生效的变更（尚未影响本期）",
                                           "2. Approved changes effective in future periods"), d["future"], locale=locale)

    for col, w in {"A": 16, "B": 12, "C": 14, "D": 12, "E": 20, "F": 20,
                   "G": 30, "H": 18, "I": 18, "J": 46, "K": 46, "L": 12}.items():
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=1, max_row=ws.max_row, min_col=10, max_col=11):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")


def append_sheets(wb, document, suffix, *, locale="zh-CN"):
    """Render the four selected register sections in their established order."""
    writers = (
        lambda ws: fixed_assets_sheet(ws, document.fixed, locale=locale),
        lambda ws: investments_sheet(ws, document.investments, locale=locale),
        lambda ws: policy_sheet(ws, document.month, document.policy_lines, locale=locale),
        lambda ws: policy_changes_sheet(ws, document.month, document.policy_changes, locale=locale),
    )
    made = []
    titles = bilingual(locale, REGISTER_SHEETS, ("Fixed Assets", "Investments and Crypto", "Accounting Basis", "Accounting Changes"))
    for title, write in zip(titles, writers, strict=True):
        ws = wb.create_sheet(f"{title}{suffix}"[:31])
        write(ws)
        if locale == "en":
            print_layout(ws)
            wrap_print_text(ws, merge_paragraphs=True)
        made.append(ws.title)
    return made
