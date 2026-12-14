"""Render statement models with the established Excel styles and formulas."""
from decimal import Decimal
from datetime import timedelta
from textwrap import TextWrapper, wrap

from core.report_language import bilingual, cutoff_title, group_title

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


FONT = "Arial"
BASE = Font(name=FONT, size=11)
BOLD = Font(name=FONT, size=11, bold=True)
TITLE = Font(name=FONT, size=14, bold=True)
SUB = Font(name=FONT, size=10, color="666666")
BLUE_INPUT = Font(name=FONT, size=11, color="0000FF")
YELLOW = PatternFill("solid", fgColor="FFFF00")
HEADER_FILL = PatternFill("solid", fgColor="DDDDDD")
GROUP_FILL = PatternFill("solid", fgColor="EFEFEF")
NUMFMT = '#,##0.00;(#,##0.00);"-"'

BASE_NOTE = "记账本位币：{base}。多币种原币记录，月末确认公允价值变动与汇兑损益。"


BASE_NOTE_EN = ("Functional currency: {base}. Transactions are recorded in their original currencies. "
                "Fair value and foreign exchange gains and losses are recognized at month-end.")


def print_layout(ws, *, portrait=False):
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "portrait" if portrait else "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0


def printable_chunks(value, width):
    """Keep original text across continuation rows within Excel's row-height limit."""
    wrapper = TextWrapper(width=width, expand_tabs=False, replace_whitespace=False, drop_whitespace=False)
    lines = [part for line in value.splitlines(keepends=True) for part in wrapper.wrap(line) or [line]]
    return tuple("".join(lines[i:i + 20]) for i in range(0, len(lines), 20)) or ("",)


def wrap_print_text(ws, *, merge_paragraphs=False, minimum=18):
    """Fit English text without altering values or formula locations."""
    from openpyxl.utils import get_column_letter

    for row in ws.iter_rows():
        if not any(isinstance(cell.value, str) and cell.data_type == "s" for cell in row):
            continue
        number = row[0].row
        widths = [max(8, int(ws.column_dimensions[get_column_letter(i)].width) - 3) for i in range(1, len(row) + 1)]
        if (merge_paragraphs and len(row) > 1 and isinstance(row[0].value, str)
                and all(cell.value is None for cell in row[1:])):
            ws.merge_cells(start_row=number, end_row=number, start_column=1, end_column=len(row))
            widths[0] = sum(widths)
        lines = 1
        for cell, width in zip(row, widths, strict=True):
            if isinstance(cell.value, str) and cell.data_type == "s":
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                lines = max(lines, sum(max(1, len(wrap(part, width=width))) for part in cell.value.splitlines()))
        ws.row_dimensions[number].height = min(408, max(minimum, lines * 16 + 4))


def warn(model):
    """模型攒下的口径警告统一打印（分组未映射 / 缺 cn_l1 / 权益跨月…）。"""
    for w in getattr(model, "warnings", ()):
        print(f"警告：{w}")


def styled(ws, cell, value, font=BASE, numfmt=None, fill=None):
    c = ws[cell]
    c.value = value
    c.font = font
    if numfmt:
        c.number_format = numfmt
    if fill:
        c.fill = fill
    return c


def sheet_head(ws, title, rates, currencies, *, locale="zh-CN"):
    from core.domain.accounting_policy import base_of
    base = base_of(rates)
    styled(ws, "A1", title, TITLE)
    styled(ws, "A2", bilingual(locale, BASE_NOTE, BASE_NOTE_EN).format(base=base), SUB)
    styled(ws, "A4", bilingual(locale, "折算率假设（自动取数，可调整）", "Translation rate assumptions (editable)"), BOLD)
    refs = {}
    for i, ccy in enumerate(currencies):
        col = get_column_letter(2 + i)
        styled(ws, f"{col}3", f"{ccy}→{base}", BOLD, fill=HEADER_FILL)
        styled(ws, f"{col}4", float(rates[ccy]), BLUE_INPUT, "0.0000", YELLOW)
        refs[ccy] = f"${col}$4"
    ws["B4"].comment = Comment(
        bilingual(locale, "法币率 er-api/frankfurter，加密价 Kraken，ETF 价 Yahoo；见 prices.bean 与 scripts/fetch_prices.py",
                  "Fiat exchange rates: er-api/frankfurter. Crypto: Kraken. ETF prices: Yahoo. See prices.bean and scripts/fetch_prices.py."),
        "ledger",
    )
    for i, ccy in enumerate(currencies):
        styled(ws, f"{get_column_letter(2 + i)}6", ccy, BOLD, fill=HEADER_FILL)
    styled(ws, f"{get_column_letter(2 + len(currencies))}6",
           bilingual(locale, f"折算{base}", f"Translated {base}"), BOLD, fill=HEADER_FILL)
    styled(ws, "A6", bilingual(locale, "项目", "Line item"), BOLD, fill=HEADER_FILL)
    return refs


def conv_formula(r, refs, currencies):
    return "=" + "+".join(
        f"N({get_column_letter(2 + i)}{r})*{refs[c]}"
        for i, c in enumerate(currencies)
    )


def write_row(ws, r, label, vals, refs, font=BASE, fill=None, indent=False,
              comment=None, currencies=None):
    styled(ws, f"A{r}", ("    " if indent else "") + label, font, fill=fill)
    if comment:
        ws[f"A{r}"].comment = Comment(comment, "ledger")
    for i, ccy in enumerate(currencies):
        v = vals.get(ccy)
        if v:
            styled(ws, f"{get_column_letter(2 + i)}{r}", float(v), font, NUMFMT, fill)
    styled(ws, f"{get_column_letter(2 + len(currencies))}{r}",
           conv_formula(r, refs, currencies), font, NUMFMT, fill)
    return r + 1


def write_subtotal(ws, r, label, first, last, refs, currencies):
    styled(ws, f"A{r}", label, BOLD, fill=GROUP_FILL)
    for i in range(len(currencies) + 1):
        col = get_column_letter(2 + i)
        rng = f"=SUM({col}{first}:{col}{last})" if last >= first else 0
        styled(ws, f"{col}{r}", rng, BOLD, NUMFMT, GROUP_FILL)
    return r + 1


def group_header(ws, r, label, currencies):
    styled(ws, f"A{r}", label, BOLD, fill=GROUP_FILL)
    for i in range(len(currencies) + 1):
        ws[f"{get_column_letter(2 + i)}{r}"].fill = GROUP_FILL
    return r + 1


def balance_sheet_sheet(ws, bs, *, locale="zh-CN"):
    ""








    warn(bs)
    currencies = bs.currencies
    total_col = get_column_letter(2 + len(currencies))
    title = bilingual(locale, f"资产负债表（截至 {bs.end} 前一日营业终了）",
                      f"Balance Sheet as at {cutoff_title(str(bs.end - timedelta(days=1)))}")
    refs = sheet_head(ws, title, bs.rates, currencies, locale=locale)
    r = 8

    def section(groups, sub_label):
        nonlocal r
        totals = []
        for g in groups:
            r = group_header(ws, r, group_title(g.name) if locale == "en" else g.name, currencies)
            first = r
            for row in g.rows:
                label = group_title(row.label) if locale == "en" and row.label == "减：累计折旧" else row.label
                r = write_row(ws, r, label, row.ccy, refs,
                              indent=True, comment=row.account,
                              currencies=currencies)
            r = write_subtotal(ws, r, sub_label(g.name), first, r - 1,
                               refs, currencies)
            totals.append(r - 1)
        return totals

    group_totals = section(
        bs.assets, lambda g: bilingual(locale, "固定资产净值 小计" if g == "固定资产" else f"{g} 小计",
                                      "Net property, plant and equipment" if g == "固定资产" else f"Total {group_title(g)}"))
    styled(ws, f"A{r}", bilingual(locale, "资产总计", "Total assets"), BOLD, fill=HEADER_FILL)
    for i in range(len(currencies) + 1):
        col = get_column_letter(2 + i)
        formula = "=" + "+".join(f"{col}{t}" for t in group_totals) if group_totals else 0
        styled(ws, f"{col}{r}", formula, BOLD, NUMFMT, HEADER_FILL)
    asset_total = r
    r += 2

    liab_totals = section(bs.liabs, lambda g: bilingual(locale, f"{g} 小计", f"Total {group_title(g)}"))
    styled(ws, f"A{r}", bilingual(locale, "负债总计", "Total liabilities"), BOLD, fill=HEADER_FILL)
    for i in range(len(currencies) + 1):
        col = get_column_letter(2 + i)
        styled(ws, f"{col}{r}",
               ("=" + "+".join(f"{col}{t}" for t in liab_totals)) if liab_totals else 0,
               BOLD, NUMFMT, HEADER_FILL)
    liab_total = r
    r += 2



    eq = bs.equity
    # 第 5 行：权益入账汇率（已固定，非假设）——期初权益折算列由此计算
    refs_hist = {}
    if eq.hist_month:
        styled(ws, "A5", bilingual(locale, f"入账汇率（权益折算用，{eq.hist_month} 月末，已固定）",
                                         f"Fixed rates for equity posted at the close of {eq.hist_month}"), BOLD)
        for i, ccy in enumerate(currencies):
            col = get_column_letter(2 + i)
            styled(ws, f"{col}5", float(eq.hist_rates[ccy]), BASE, "0.0000")
            refs_hist[ccy] = f"${col}$5"
        ws["B5"].comment = Comment(
            bilingual(locale, "权益各笔入账月的月末汇率，已入账固定（勿调整）；期初权益因此不随第 4 行折算率假设漂移",
                      "Equity is fixed at the rates on recognition. The editable rates in row 4 do not change opening equity."),
            "ledger",
        )

    # 期初权益与综合收益均分币种列示；期初折算列按入账汇率（第 5 行）固定，
    # 综合收益折算列按期末折算率假设（第 4 行）联动
    r = group_header(ws, r, bilingual(locale, "所有者权益", "Equity"), currencies)
    eq_first = r
    styled(ws, f"A{r}", bilingual(locale, "    期初权益（开账净投入）", "    Opening equity (net contributions)"))
    for i, ccy in enumerate(currencies):
        v = eq.by_ccy.get(ccy)
        if v:
            styled(ws, f"{get_column_letter(2 + i)}{r}", float(v), BASE, NUMFMT)
    if eq.hist_month and len(eq.noncny_months) <= 1:
        styled(ws, f"{total_col}{r}", "=" + "+".join(
            f"N({get_column_letter(2 + i)}{r})*{refs_hist[c]}"
            for i, c in enumerate(currencies)
        ), BASE, NUMFMT)
    else:
        styled(ws, f"{total_col}{r}",
               float(eq.fixed_cny.quantize(Decimal("0.01"))),
               BASE, NUMFMT)
    ws[f"A{r}"].comment = Comment(
        bilingual(locale, "分币种金额来自各渠道期初对账单的净投入；按入账月汇率（第 5 行）折算固定。"
                  "某币种为负表示该币种圈期初负债大于资产，缺口由其他币种圈的正权益补足",
                  "Net amounts come from the opening statements and are fixed at recognition rates (row 5). "
                  "A negative currency balance means opening liabilities exceeded assets in that currency."),
        "ledger",
    )
    r += 1
    r = write_row(ws, r, bilingual(locale, "本期综合收益（净利润）", "Profit or loss for the period"), eq.pnl_ccy, refs, indent=True,
                  comment=bilingual(locale, "含公允价值变动损益与汇兑损益；折算列随期末汇率假设联动",
                                    "Includes fair value and foreign exchange gains and losses. Translated amounts follow the closing rate assumptions."),
                  currencies=currencies)
    if eq.pnl_fixed:
        ws.cell(r-1,len(currencies)+2).value=float(eq.pnl_cny)
        ws.cell(r-1,len(currencies)+2).comment=Comment(bilingual(locale, '历史损益按各自确认月份固定折算，不随本期期末汇率试算重译', 'Historical profit or loss is fixed at recognition rates.'), 'ledger')
    r = write_subtotal(ws, r, bilingual(locale, "权益总计", "Total equity"), eq_first, r - 1, refs, currencies)
    eq_total = r - 1
    r += 1
    styled(ws, f"A{r}", bilingual(locale, "检验：资产-负债-权益（入账汇率下应为 0.00）",
                                 "Check: Assets − liabilities − equity (0.00 at booked rates)"), BOLD)
    styled(ws, f"{total_col}{r}",
           f"={total_col}{asset_total}-{total_col}{liab_total}"
           f"-{total_col}{eq_total}", BOLD, NUMFMT)
    ws[f"A{r}"].comment = Comment(
        bilingual(locale, "资产−负债即净资产，与权益总计应恒等。汇兑损益已由 scripts/fx_reval.py "
                  "按月末汇率入账；调整黄色汇率单元格后，此行显示未入账的汇率影响",
                  "Net assets equal total equity. The ledger recognizes exchange differences at closing rates. "
                  "Changing the yellow inputs shows the unposted effect of alternate rates."),
        "ledger",
    )

    ws.freeze_panes = "A7"
    ws.column_dimensions["A"].width = 44
    for i in range(len(currencies)):
        ws.column_dimensions[get_column_letter(2 + i)].width = (
            13 if i < 2 else 12)
    ws.column_dimensions[total_col].width = 14
    if locale == "en":
        print_layout(ws)
        ws.column_dimensions["A"].width = 53 if ws.freeze_panes != "A5" else 14
        wrap_print_text(ws, merge_paragraphs=True)


def balance_sheet_xlsx(bs, path):
    wb = Workbook()
    ws = wb.active
    ws.title = "资产负债表"
    balance_sheet_sheet(ws, bs)
    wb.save(path)


def journal_sheet(ws, jn, currencies=None, *, locale="zh-CN"):
    """jn: core.report_model.Journal（画进给定工作表，见 balance_sheet_sheet）"""
    if currencies is None:
        currencies = jn.currencies
    warn(jn)
    styled(ws, "A1", bilingual(locale, f"序时账 {jn.start} — {jn.end}（不含末日）",
                               f"General Journal | {jn.start} to {jn.end} (end date excluded)"), TITLE)
    styled(ws, "A2", bilingual(locale, BASE_NOTE.format(base=jn.functional_currency) + " 主键 = 凭证号 + 行次。",
                               BASE_NOTE_EN.format(base=jn.functional_currency) + " Entries are identified by voucher number and line number."), SUB)
    headers = ["凭证号", "行次", "日期", "支付渠道", "对方", "摘要",
               "科目类别", "一级科目", "二级科目", "明细科目", "完整科目",
               "借方", "贷方", "币种", "标签"]
    if locale == "en":
        headers = ["Voucher", "Line", "Date", "Payment channel", "Counterparty", "Description",
                   "Account class", "Account group", "Subaccount", "Detail", "Full account",
                   "Debit", "Credit", "Currency", "Tags"]
    for i, h in enumerate(headers, 1):
        styled(ws, f"{get_column_letter(i)}4", h, BOLD, fill=HEADER_FILL)

    r = 5
    for ln in jn.lines:
        styled(ws, f"A{r}", ln.voucher)
        styled(ws, f"B{r}", ln.line)
        styled(ws, f"C{r}", ln.date.isoformat())
        styled(ws, f"D{r}", ln.channel)
        styled(ws, f"E{r}", ln.payee)
        styled(ws, f"F{r}", ln.narration)
        styled(ws, f"G{r}", group_title(ln.root_cn) if locale == "en" else ln.root_cn)
        styled(ws, f"H{r}", group_title(ln.l1) if locale == "en" else ln.l1)
        styled(ws, f"I{r}", ln.l2)
        styled(ws, f"J{r}", ln.detail_account)
        styled(ws, f"K{r}", ln.account)
        styled(ws, f"L{r}", float(ln.debit) if ln.debit is not None else None,
               numfmt=NUMFMT)
        styled(ws, f"M{r}", float(ln.credit) if ln.credit is not None else None,
               numfmt=NUMFMT)
        styled(ws, f"N{r}", ln.ccy)
        styled(ws, f"O{r}", ln.tags)
        r += 1

    last = r - 1
    r += 1
    styled(ws, f"J{r}", bilingual(locale, "借贷平衡检验（分币种）", "Debit and credit check by currency"), BOLD)
    r += 1
    for ccy in currencies:
        styled(ws, f"J{r}", ccy, BOLD)
        styled(ws, f"L{r}", f'=SUMIFS(L5:L{last},N5:N{last},"{ccy}")', numfmt=NUMFMT)
        styled(ws, f"M{r}", f'=SUMIFS(M5:M{last},N5:N{last},"{ccy}")', numfmt=NUMFMT)
        styled(ws, f"N{r}", f"=L{r}-M{r}", numfmt=NUMFMT)
        ws[f"N{r}"].comment = Comment(
            bilingual(locale, "跨币种交易按汇率配平，单币种借贷差非零属正常",
                      "Cross-currency entries balance at their exchange rates. Debits and credits can differ in any one currency."), "ledger"
        )
        r += 1

    ws.freeze_panes = "A5"
    for col, w in {"A": 12, "B": 5, "C": 11, "D": 11, "E": 24, "F": 36, "G": 9,
                   "H": 15, "I": 18, "J": 14, "K": 30, "L": 12, "M": 12,
                   "N": 7, "O": 20}.items():
        ws.column_dimensions[col].width = w
    if locale == "en":
        print_layout(ws)
        ws.column_dimensions["A"].width = 53 if ws.freeze_panes != "A5" else 14
        wrap_print_text(ws, merge_paragraphs=True)


def journal_xlsx(jn, path, currencies=None):
    wb = Workbook()
    ws = wb.active
    ws.title = "序时账"
    journal_sheet(ws, jn, currencies)
    wb.save(path)


def income_sheet(ws, isd, *, locale="zh-CN"):
    """isd: core.report_model.IncomeStatement（画进给定工作表）"""
    warn(isd)
    currencies = isd.currencies
    refs = sheet_head(ws, bilingual(locale, f"利润表 {isd.start} — {isd.end}（不含末日）",
                                   f"Income Statement | {isd.start} to {isd.end} (end date excluded)"),
                      isd.rates, currencies, locale=locale)

    def render(section, groups, r):
        r = group_header(ws, r, group_title(section) if locale == "en" else section, currencies)
        l1_rows = []
        for g in groups:
            r = write_row(ws, r, group_title(g.name) if locale == "en" else g.name, g.ccy, refs, BOLD,
                          currencies=currencies)
            l1_rows.append(r - 1)
            for row in g.detail:
                r = write_row(ws, r, row.label, row.ccy, refs, SUB,
                              indent=True, comment=row.account,
                              currencies=currencies)
        styled(ws, f"A{r}", bilingual(locale, f"{section}合计", f"Total {group_title(section).lower()}"), BOLD, fill=HEADER_FILL)
        for i in range(len(currencies) + 1):
            col = get_column_letter(2 + i)
            styled(ws, f"{col}{r}",
                   "=" + "+".join(f"{col}{x}" for x in l1_rows) if l1_rows else 0,
                   BOLD, NUMFMT, HEADER_FILL)
        return r + 1, r

    r = 8
    r, inc_total = render("收入", isd.income, r)
    r += 1
    r, exp_total = render("费用", isd.expense, r)
    r += 1
    styled(ws, f"A{r}", bilingual(locale, "净利润", "Profit or loss"), BOLD)
    for i in range(len(currencies) + 1):
        col = get_column_letter(2 + i)
        styled(ws, f"{col}{r}", f"=N({col}{inc_total})-N({col}{exp_total})",
               BOLD, NUMFMT)

    ws.freeze_panes = "A7"
    ws.column_dimensions["A"].width = 38
    for i in range(len(currencies)):
        ws.column_dimensions[get_column_letter(2 + i)].width = 12
    ws.column_dimensions[get_column_letter(2 + len(currencies))].width = 14
    if locale == "en":
        print_layout(ws)
        ws.column_dimensions["A"].width = 53 if ws.freeze_panes != "A5" else 14
        wrap_print_text(ws, merge_paragraphs=True)


def income_xlsx(isd, path):
    wb = Workbook()
    ws = wb.active
    ws.title = "利润表"
    income_sheet(ws, isd)
    wb.save(path)


def cashflow_sheet(ws, cf, *, locale="zh-CN"):
    """cf: core.report_model.Cashflow（画进给定工作表）"""
    currencies = cf.currencies
    total_col = get_column_letter(2 + len(currencies))
    refs = sheet_head(
        ws, bilingual(locale, f"现金流量表（直接法） {cf.start} — {cf.end}（不含末日）",
                      f"Cash Flow Statement (direct method) | {cf.start} to {cf.end} (end date excluded)"),
        cf.rates, currencies, locale=locale)

    # 期初汇率假设（第 5 行，用于期初现金折算与汇率影响行）
    styled(ws, "A5", bilingual(locale, "期初汇率假设（上月末，可调整）", "Opening rates (previous month-end, editable)"), BOLD)
    refs_open = {}
    for i, ccy in enumerate(currencies):
        col = get_column_letter(2 + i)
        styled(ws, f"{col}5", float(cf.rates_open[ccy]), BLUE_INPUT, "0.0000", YELLOW)
        refs_open[ccy] = f"${col}$5"

    by_kind = {}
    r = 8
    for row in cf.rows:
        label = group_title(row.label) if locale == "en" else row.label
        if row.kind == "opening":
            r = write_row(ws, r, label, row.ccy, refs_open, BOLD,
                          currencies=currencies)
            by_kind["opening"] = r - 1
            by_kind["flow_first"] = r
        elif row.kind == "flow":
            r = write_row(ws, r, label, row.ccy, refs,
                          currencies=currencies)
        elif row.kind == "net":
            styled(ws, f"A{r}", label, BOLD)
            for i in range(len(currencies) + 1):
                col = get_column_letter(2 + i)
                styled(ws, f"{col}{r}",
                       f"=SUM({col}{by_kind['flow_first']}:{col}{r - 1})",
                       BOLD, NUMFMT)
            by_kind["net"] = r
            r += 1
        elif row.kind == "fx":
            styled(ws, f"A{r}", label, BOLD)
            fx_terms = "+".join(
                f"N({get_column_letter(2 + i)}{by_kind['opening']})"
                f"*({refs[c]}-{refs_open[c]})"
                for i, c in enumerate(currencies)
            )
            styled(ws, f"{total_col}{r}", f"={fx_terms}", BOLD, NUMFMT)
            ws[f"A{r}"].comment = Comment(
                bilingual(locale, "= Σ 期初现金 ×（期末汇率 − 期初汇率）；仅在本位币列有值",
                          "Opening cash multiplied by the difference between closing and opening rates. Shown in the functional currency only."), "ledger"
            )
            by_kind["fx"] = r
            r += 1
        elif row.kind == "closing":
            styled(ws, f"A{r}", label, BOLD)
            for i in range(len(currencies)):
                col = get_column_letter(2 + i)
                styled(ws, f"{col}{r}",
                       f"=N({col}{by_kind['opening']})+N({col}{by_kind['net']})",
                       BOLD, NUMFMT)
            styled(ws, f"{total_col}{r}",
                   f"=N({total_col}{by_kind['opening']})"
                   f"+N({total_col}{by_kind['net']})"
                   f"+N({total_col}{by_kind['fx']})", BOLD, NUMFMT)
            r += 1
        elif row.kind == "check":
            # 账面期末只列原币：折算列留空，免得与上一行的公式口径混淆
            styled(ws, f"A{r}", label, SUB)
            for i, ccy in enumerate(currencies):
                styled(ws, f"{get_column_letter(2 + i)}{r}",
                       float(row.ccy.get(ccy, 0)), SUB, NUMFMT)
            r += 1

    ws.freeze_panes = "A7"
    ws.column_dimensions["A"].width = 34
    for i in range(len(currencies) + 1):
        ws.column_dimensions[get_column_letter(2 + i)].width = 14
    if locale == "en":
        print_layout(ws)
        ws.column_dimensions["A"].width = 53 if ws.freeze_panes != "A5" else 14
        wrap_print_text(ws, merge_paragraphs=True)


def cashflow_xlsx(cf, path):
    wb = Workbook()
    ws = wb.active
    ws.title = "现金流量表"
    cashflow_sheet(ws, cf)
    wb.save(path)


# ── 报表附注（口径同 `/api/statements` 的 notes 段：core/notes.py）────
#
# 与本文件其余四张表同一条纪律：**这里是渲染器，不是口径**。附注的分节、
# 归属规则、模板文字全部来自 `core/notes.py`；本函数只决定「摆在第几行、
# 用哪种字体、A 列多宽」。网页与 Excel 因此永远说同一句话。

NOTES_LEAD = (
    "本附注由系统按规则自动生成：会计政策变更、会计估计变更、重分类、"
    "账户停用与删除等动作发生时登记的理由、生效期与前后对比，按固定的"
    "披露格式写入当期附注，随报表一起归档。附注不接受手工编辑——"
    "要改附注内容，改的是它背后的那件事。"
)


NOTES_LEAD_EN = (
    "These disclosures record the reasons, effective dates and comparisons for policy and estimate changes, "
    "reclassifications, account closures and account deletions. They are archived with the statements. "
    "To change a disclosure, update the underlying record."
)


def notes_sheet(ws, doc, month, *, locale="zh-CN"):
    styled(ws, "A1", bilingual(locale, f"报表附注（{month}）", f"Notes to the Financial Statements | {month}"), TITLE)
    styled(ws, "A2", bilingual(locale, NOTES_LEAD, NOTES_LEAD_EN), SUB)

    r = 4
    if doc is None:
        styled(ws, f"A{r}", "The selected source does not include a notes document.", BASE)
    for sec in doc["sections"] if doc else ():
        separator = ". " if locale == "en" else "、"
        styled(ws, f"A{r}", f"{sec['no']}{separator}{sec['title']}", BOLD, fill=GROUP_FILL)
        styled(ws, f"B{r}", sec["standard"], SUB, fill=GROUP_FILL)
        r += 1
        if sec["empty"]:
            styled(ws, f"A{r}", sec["note"])
            r += 2
            continue
        for it in sec["items"]:
            styled(ws, f"A{r}", it["heading"], BOLD)
            r += 1
            for para in it["paragraphs"]:
                for text in printable_chunks(para, 100) if locale == "en" else (para,):
                    styled(ws, f"A{r}", text)
                    r += 1
            if locale == "en" and it["kind"] == "basis" and (digest := it["fields"].get("sha256")):
                styled(ws, f"A{r}", f"Accounting policy baseline fingerprint: {digest}", SUB)
                r += 1
            r += 1
        r += 1

    ws.column_dimensions["A"].width = 110
    ws.column_dimensions["B"].width = 24 if locale == "en" else 22
    for row in ws.iter_rows(min_row=1, max_row=ws.max_row, min_col=1, max_col=1):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    if locale == "en":
        wrap_print_text(ws)
        print_layout(ws)
        ws.print_title_rows = "1:2"


def append_notes(workbook, doc, month, suffix, *, locale="zh-CN"):
    ws = workbook.create_sheet(bilingual(locale, "附注", "Notes") + suffix)
    notes_sheet(ws, doc, month, locale=locale)
    return ws


def notes_xlsx(doc, path, *, locale="zh-CN"):
    """Write the supplied structured notes document without changing its text."""
    wb = Workbook()
    ws = wb.active
    ws.title = bilingual(locale, "附注", "Notes")
    notes_sheet(ws, doc, doc["month"], locale=locale)
    wb.save(path)
