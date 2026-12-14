""
















from pathlib import Path

if __package__:
    from . import pdf_writer
else:  # 脚本直接运行，或由测试将本目录放入 sys.path
    import pdf_writer

# ── 假账户信息（PDF 内容与测试沙盒 config 共用，均为虚构）───────────
FAKE_HSBC_ACCOUNT = "Assets:HK:FakeHSBC:0001"
FAKE_ZA_ACCOUNT = "Assets:HK:FakeZA:0002"
FAKE_HOLDER_FIRST = "JOHN"
FAKE_HOLDER_LAST = "SMITH"
FAKE_HOLDER_LINE = f"MR {FAKE_HOLDER_FIRST} {FAKE_HOLDER_LAST}"
FAKE_OWN_TRANSFER_TAIL = "9999"
FAKE_MIRROR_KEYWORDS = ["FAKEALIPAY", "FAKEWISE"]  # ZA 侧镜像丢弃关键词

FONT_ASCII = pdf_writer.FONT_ASCII  # HSBC/ZA 的金额列按 Helvetica 字宽标定
FONT_CJK = pdf_writer.FONT_CJK  # AlipayHK 繁体
FONT_CJK_S = pdf_writer.FONT_CJK  # 众安投资、中行简体


def _place(page, x, y, text, fontsize=9, font=None):
    page.text(x, y, text, fontsize, font)


# ════════════════════════════════════════════════════════════════
# HSBC One 月结单（importers/hsbc_pdf.py 坐标解析）
# ════════════════════════════════════════════════════════════════
#
# 列边界抄自 importers/hsbc_pdf.py 的模块级常量（只读，不改源码）：
#   X_DETAIL_MIN=100  X_DEPOSIT_MIN=340  X_WITHDRAW_MIN=400  X_BALANCE_MIN=470
#
# 本 fixture 钉住：
# - HKD 段 + Foreign Currency Savings(USD) 段，两币种各自 B/F BALANCE
#   开出 + 自动生成期末 balance 断言（结单日次日）
# - "CASH REBATE" 关键词 → Income:HK:CashRebate
# - 户主姓名（MR JOHN SMITH）出现在转入方叙述里 → 保留，单凭姓名不能去重
# - 平凡消费 → classify() 兜底 Expenses:Uncategorized
#
# drift_withdraw_x：把 TESTMART 那笔的取款列坐标平移，用于版式漂移哨兵
# （见 tests/test_pdf_importers.py 的 test_hsbc_layout_drift_sentinel）。
# 基线取款列 x=440（落在 [400,470) 取款桶）；+30 → x=470，越过
# X_BALANCE_MIN 边界，该词被误读成"结余"而不是"取款"，导致 deposit 和
# withdraw 都是 None，整笔交易被静默丢弃（不是报错，是消失）。


def build_hsbc_pdf(path, drift_withdraw_x=0):
    doc = pdf_writer.Document()
    page = doc.new_page(width=595, height=842)
    y = 40
    _place(page, 50, y, "Hongkong and Shanghai Banking Corporation Limited")
    y += 15
    _place(page, 50, y, "HSBC One Statement")
    y += 15
    _place(page, 50, y, FAKE_HOLDER_LINE)
    y += 15
    _place(page, 50, y, "5 August 2026")
    y += 25

    DAY_X, MON_X, CCY_X, DET_X = 20, 45, 70, 110
    DEP_X, BAL_X = 345, 500
    WD_X = 440 + drift_withdraw_x

    def row(day=None, mon=None, ccy=None, detail=None, dep=None, wd=None,
            bal=None, extra_words=None):
        nonlocal y
        if day is not None:
            _place(page, DAY_X, y, str(day))
        if mon is not None:
            _place(page, MON_X, y, mon)
        if ccy is not None:
            _place(page, CCY_X, y, ccy)
        if extra_words:
            for x, t in extra_words:
                _place(page, x, y, t)
        if detail is not None:
            _place(page, DET_X, y, detail)
        if dep is not None:
            _place(page, DEP_X, y, dep)
        if wd is not None:
            _place(page, WD_X, y, wd)
        if bal is not None:
            _place(page, BAL_X, y, bal)
        y += 15

    def header():
        row(extra_words=[
            (20, "Date"), (110, "Details"),
            (345, "Deposit"), (440, "Withdrawal"), (500, "Balance"),
        ])

    # ── HKD Savings ──
    header()
    row(day=1, mon="Aug", detail="B/F BALANCE", bal="10,000.00")
    row(day=3, mon="Aug", detail="CASH REBATE", dep="50.00", bal="10,050.00")
    row(day=5, mon="Aug",
        detail=f"TRANSFER FROM {FAKE_HOLDER_FIRST} {FAKE_HOLDER_LAST}",
        dep="200.00", bal="10,250.00")
    row(day=10, mon="Aug", detail="TESTMART FIXTURE PURCHASE",
        wd="150.00", bal="10,100.00")
    _place(page, 50, y, "Total Relationship Balance")
    y += 20

    # ── Foreign Currency Savings (USD) ──
    _place(page, 50, y, "Foreign Currency Savings")
    y += 15
    header()
    row(day=1, mon="Aug", ccy="USD", detail="B/F BALANCE", bal="500.00")
    row(day=12, mon="Aug", detail="USD WIRE TEST", dep="20.00", bal="520.00")
    _place(page, 50, y, "Total Relationship Balance")
    y += 15

    doc.save(path)




















HSBC_MERCHANT_ROWS = {
    # 详情原串 → 期望 (payee, fx)；fx 为 None 表示不该有外币 meta
    "MDC P WEIXIN*FAKECAFE C CNY1.00 1.17000RT":
        ("微信支付·FAKECAFE C",
         {"fx_amount": "1.00", "fx_ccy": "CNY", "fx_rate": "1.17000"}),
    "MDC P ALIPAY*FAKESHOP CNY.90 1.16666RT":
        ("支付宝·FAKESHOP",
         {"fx_amount": "0.90", "fx_ccy": "CNY", "fx_rate": "1.16666"}),
    "MDC P FAKE MERCHANT CNY1,234.00 1.17265RT":
        ("FAKE MERCHANT",
         {"fx_amount": "1234.00", "fx_ccy": "CNY", "fx_rate": "1.17265"}),
    "POS MDC (12AUG26)P PAS*FAKECOFFEE": ("PAS*FAKECOFFEE", None),
    "MDC P WEIXIN*FAKEMEAL": ("微信支付·FAKEMEAL", None),
    "REFUND P WEIXIN*FAKEMEAL": ("微信支付·FAKEMEAL", None),
    "TESTMART FIXTURE PURCHASE": (None, None),
    "CASH REBATE 0001 CREDIT AS ADVISED": (None, None),
}


def build_hsbc_merchant_pdf(path, restate_ccy=True):
    doc = pdf_writer.Document()
    DAY_X, MON_X, CCY_X, DET_X = 20, 45, 70, 110
    DEP_X, WD_X, BAL_X = 345, 440, 500
    state = {"page": None, "y": 0}

    def new_page():
        state["page"] = doc.new_page(width=595, height=842)
        state["y"] = 40

    def text(x, t):
        _place(state["page"], x, state["y"], t)

    def row(day=None, mon=None, ccy=None, detail=None, dep=None, wd=None,
            bal=None):
        for x, t in ((DAY_X, day), (MON_X, mon), (CCY_X, ccy),
                     (DET_X, detail), (DEP_X, dep), (WD_X, wd), (BAL_X, bal)):
            if t is not None:
                text(x, str(t))
        state["y"] += 15

    def header(with_ccy=False):
        cols = [(20, "Date"), (110, "Details"), (345, "Deposit"),
                (440, "Withdrawal"), (500, "Balance")]
        if with_ccy:
            cols = cols + [(CCY_X, "CCY")]
        for x, t in cols:
            text(x, t)
        state["y"] += 15

    # ── 第 1 页：HKD 段 ──
    new_page()
    for line in ("Hongkong and Shanghai Banking Corporation Limited",
                 "HSBC One Statement", FAKE_HOLDER_LINE, "29 August 2026"):
        text(50, line)
        state["y"] += 15
    state["y"] += 10
    header()
    row(day=31, mon="Jul", detail="B/F BALANCE", bal="2,000.00")
    row(day=1, mon="Aug", detail="MDC P WEIXIN*FAKECAFE C CNY1.00 1.17000RT",
        wd="1.17", bal="1,998.83")
    row(day=3, mon="Aug", detail="CASH REBATE 0001 CREDIT AS ADVISED",
        dep="0.01", bal="1,998.84")
    row(day=5, mon="Aug", detail="MDC P ALIPAY*FAKESHOP CNY.90 1.16666RT",
        wd="1.05", bal="1,997.79")
    row(day=8, mon="Aug", detail="MDC P FAKE MERCHANT CNY1,234.00 1.17265RT",
        wd="1,447.05", bal="550.74")
    row(day=12, mon="Aug", detail="POS MDC (12AUG26)P PAS*FAKECOFFEE",
        wd="45.00", bal="505.74")
    row(day=14, mon="Aug", detail="TESTMART FIXTURE PURCHASE",
        wd="5.74", bal="500.00")
    text(50, "Total Relationship Balance")
    state["y"] += 20

    # ── 第 2 页：外币段开头（有标题） ──
    new_page()
    text(50, "Foreign Currency Savings")
    state["y"] += 15
    header(with_ccy=True)
    row(ccy="CNY", day=31, mon="Jul", detail="B/F BALANCE", bal="100.00")
    row(day=3, mon="Aug", detail="MDC P WEIXIN*FAKEMEAL", wd="5.00",
        bal="95.00")

    # ── 第 3 页：外币段续页（**无标题**，只有带 CCY 列的表头） ──
    new_page()
    header(with_ccy=True)
    row(ccy="CNY" if restate_ccy else None, day=10, mon="Aug",
        detail="REFUND P WEIXIN*FAKEMEAL", dep="5.00", bal="100.00")
    text(50, "Total Relationship Balance")
    state["y"] += 15

    doc.save(path)




























def build_za_pdf(path, drift_deposit_x=0):
    doc = pdf_writer.Document()
    page = doc.new_page(width=595, height=842)
    y = 40
    _place(page, 50, y, "CONSOLIDATED MONTHLY STATEMENT")
    y += 15
    _place(page, 50, y, "ZA Bank Limited")
    y += 15
    _place(page, 50, y, "Statement Date : 05 Aug 2026")
    y += 25

    DATE_X = [20, 45, 70]  # 日/月/年三个独立词，都落在 x0<112 的日期列
    DET_X = 120
    DEP_X1, WD_X1, BAL_X1 = 400, 460, 520

    def _place_right(x1, text, fontsize=9):
        _place(page, x1 - pdf_writer.text_width(text, fontsize), y, text, fontsize)

    def row(date=None, details=None, dep=None, wd=None, bal=None, dep_drift=0):
        nonlocal y
        if date is not None:
            d, m, yr = date.split()
            _place(page, DATE_X[0], y, d)
            _place(page, DATE_X[1], y, m)
            _place(page, DATE_X[2], y, yr)
        if details is not None:
            _place(page, DET_X, y, details)
        if dep is not None:
            _place_right(DEP_X1 + dep_drift, dep)
        if wd is not None:
            _place_right(WD_X1, wd)
        if bal is not None:
            _place_right(BAL_X1, bal)
        y += 15

    def header():
        nonlocal y
        _place(page, 20, y, "Date")
        _place(page, 120, y, "Details")
        _place(page, 380, y, "Deposit")
        _place(page, 440, y, "Withdrawal")
        _place(page, 500, y, "Balance")
        y += 15

    def section_title(name):
        nonlocal y
        _place(page, 50, y, name)
        y += 15

    def ccy_marker(code):
        nonlocal y
        _place(page, 20, y, code)
        y += 15

    # ── HKD Savings ──
    section_title("HKD Savings")
    header()
    row(details="Opening balance", bal="10,000.00")
    row(date="06 Aug 2026", details="Salary XYZ Corp", dep="5,000.00")
    row(date="07 Aug 2026", details="TESTSHOP FIXTURE PURCHASE",
        wd="1,200.00", bal="13,800.00")

    # ── HKD Savings Pot（同币种第二张分表，测试期末按币种汇总）──
    section_title("HKD Savings Pot")
    header()
    row(details="Opening balance", bal="2,000.00")
    row(date="08 Aug 2026", details="FAKEALIPAY PAYMENT",
        wd="300.00", bal="1,700.00")

    # ── Foreign-Currency Savings：USD 子表（含一条跨行续行）──
    section_title("Foreign-Currency Savings")
    ccy_marker("USD")
    header()
    row(details="Opening balance", bal="500.00")
    row(date="09 Aug 2026", details="PAYMENT TO", wd="100.00")
    row(details=f"SOME MERCHANT {FAKE_OWN_TRANSFER_TAIL}", bal="400.00")  # 续行，无日期

    # ── Foreign-Currency Savings：CNY 子表（同表内切换币种，无需新表头）──
    ccy_marker("CNY")
    row(details="Opening balance", bal="800.00")
    row(date="10 Aug 2026", details="Dividend ABC Corp", dep="50.00",
        bal="850.00", dep_drift=drift_deposit_x)

    _place(page, 50, y, "Important Notice")
    y += 15

    doc.save(path)


# ════════════════════════════════════════════════════════════════
# AlipayHK 交易記錄證明（importers/alipayhk.py 行序状态机）
# ════════════════════════════════════════════════════════════════
#
# 该解析器不吃坐标，只吃 `page.get_text("text").splitlines()` 的行序——
# parse_lines() 已有纯文本单测，这里补的是"真 PDF → 行序"这一层胶水，
# 以及版式漂移对**行序**（而非坐标）的影响。
#
# 本 fixture 钉住：
# - 标准两笔（一笔支付、一笔退款）：日期/时间/流水号/类型/商户/金额
#   逐行状态机正确切分
# - "退款" tx_type → tags 含 refund，且退款不判定为 Income（与已有
#   纯文本测试同口径）
#
# merge_merchant_amount：把商户名与金额行合并成同一次文本绘制
# （模拟结单生成器换版式后，两个字段被排进同一物理行），用于版式漂移
# 哨兵——AMOUNT_RE 是整行锚定匹配（^...$），合并后那一行既不是纯金额行
# 也不是日期行，parse_lines 的 merchant_parts 收集循环会一路吃到下一笔
# 交易的日期行为止，整块交易判定"无法解析"而跳过（笔数减少，非报错）。


def build_alipayhk_pdf(path, merge_merchant_amount=False):
    doc = pdf_writer.Document()
    page = doc.new_page(width=595, height=842)

    def line(text):
        nonlocal y
        _place(page, 50, y, text, font=FONT_CJK)
        y += 15

    y = 40
    line("AlipayHK")
    line("交易記錄證明")
    y += 10

    for l in ["26 Jul 2026", "22:03:11", "202607262203110001", "支付", "Payment"]:
        line(l)
    if merge_merchant_amount:
        line("TESTMART FIXTURE - HKD 87.43")
    else:
        line("TESTMART FIXTURE")
        line("- HKD 87.43")

    for l in ["13 Jul 2026", "11:08:09", "202607131108090001", "退款", "Refund",
              "SOME MERCHANT B", "+ HKD 942.05"]:
        line(l)

    doc.save(path)

























FAKE_ZI_ACCOUNT = "Assets:Invest:FakeZA"
FAKE_ZI_CASH = "Assets:Invest:FakeZA:Cash"
FAKE_ZI_INCOME = "Income:Invest:FakeZA"
FAKE_ZI_FEES = "Expenses:Invest:Fees"
FAKE_ZI_TAIL = "8888"

_ZI_LINES_PER_PAGE = 46


def _zi_header(period, stmt_date, total):
    return [
        "Investment Account Monthly Statement 投资账户月结单",
        period,
        "FIXTURE TESTER 测试用户",
        f"Statement Date 结单日期: {stmt_date}",
        "1,1/F,TEST TOWER",
        "Account Number 账户号码: 624" + FAKE_ZI_TAIL * 2,
        "No.1 TEST ROAD",
        "Total Amount 总金额 : ",
        f"4 HKD {total}",
        "Testville,Testland",
        "Hong Kong S.A.R.",
        "ZA Bank Limited 眾安銀行有限公司",
        "bank.za.group",
    ]


_ZI_HOLD_COLS = ["Opening Balance", "期初结余", "Closing Balance", "期终结余",
                 "Currency", "币种", "Reference Price", "参考价",
                 "Market Value", "市值", "Market Value", "(HKD or eqv.)",
                 "等值港币市值"]
_ZI_TXN_COLS = ["Trade Date", "交易日期", "Settlement Date", "交收日期",
                "Description", "说明", "Quantity/Nominal", "数量/面值",
                "Unit Price", "单位价格", "Transaction", "Amount", "交易金额"]
_ZI_FUND_TXN_COLS = ["Date", "日期", "Description", "说明", "No. of Units",
                     "单位数目", "Currency", "币种", "Unit Price", "单位价格",
                     "Fee", "费用", "Amount", "金额"]
_ZI_INCOME_COLS = ["Date", "日期", "Description", "说明", "Bonus Share", "红股",
                   "Quantity", "股数", "Currency", "币种", "Amount", "金额"]
_ZI_FUND_INCOME_COLS = ["Date", "日期", "Description", "说明", "No. of Units",
                        "单位数目", "Currency", "币种", "Amount", "金额"]
_ZI_MOVE_COLS = ["Date", "日期", "Description", "说明", "Target Company",
                 "目标公司", "In/Out", "存入/提取", "No. of Units", "股数"]
_ZI_FUND_MOVE_COLS = ["Date", "日期", "Description", "说明", "No. of Units",
                      "单位数目", "Currency", "币种", "Fee", "费用"]


def _zi_body(holdings, trades, incomes, drift_column=None,
             drift_swap_columns=False):
    """真单行序的正文。holdings/trades/incomes 为已格式化好的字符串元组。"""
    hold_cols = list(_ZI_HOLD_COLS)
    if drift_swap_columns:
        # 期初/期末两列的英文列头对调——数值列位不变，于是「静默错读」的
        # 正是列头哨兵要挡的那一类漂移
        hold_cols[0], hold_cols[2] = hold_cols[2], hold_cols[0]
    if drift_column:
        old, new = drift_column
        hold_cols = [new if c == old else c for c in hold_cols]

    out = ["Investment Holdings 投资账户持仓", "Fund 基金",
           "Fund Name", "基金名称", *hold_cols,
           "Stock 股票", "Market 市场: US Market 美国市场",
           "Stock Name", "股票名称", *hold_cols]
    for h in holdings:
        out.extend(h)
    out += ["Market 市场: HK Market 香港市场", "Stock Name", "股票名称",
            *hold_cols]

    out += ["Confirmed Transaction 已确认交易", "Fund 基金", *_ZI_FUND_TXN_COLS,
            "Stock 股票", "Market 市场: US Market 美国市场 ",
            "Currency 币种: USD", *_ZI_TXN_COLS]
    for t in trades:
        out.extend(t)
    out += ["Market 市场: HK Market 香港市场 ", "Currency 币种: HKD",
            *_ZI_TXN_COLS]

    out += ["Fund Pending Transaction 基金处理中交易", *_ZI_FUND_TXN_COLS]

    out += ["Income and Charges Summary 收益及费用摘要", "Fund 基金",
            *_ZI_FUND_INCOME_COLS,
            "Stock 股票", "Market 市场: US Market 美国市场", *_ZI_INCOME_COLS]
    for inc in incomes:
        out.extend(inc)
    out += ["Market 市场: HK Market 香港市场", *_ZI_INCOME_COLS]

    out += ["Holdings Movement 持仓及份额变动", "Fund 基金",
            *_ZI_FUND_MOVE_COLS,
            "Stock 股票", "Market 市场: US Market 美国市场", *_ZI_MOVE_COLS,
            "Market 市场: HK Market 香港市场", *_ZI_MOVE_COLS]

    out += [
        "Important Notice 重要提示",
        "1. ",
        "The date for Confirmed Transaction refers to the date when the "
        "transaction is confirmed.",
        "2. ",
        "Investment Holdings include the settled subscription transaction(s).",
        "9. 已确认交易的日期为交易确认的日期。",
    ]
    return out


def _zi_write(path, header_lines, body, drop_page_mark_on=None):
    """按 _ZI_LINES_PER_PAGE 分页：每页 = 页眉 + `P.n of m` + 一段正文。"""
    chunks = [body[i:i + _ZI_LINES_PER_PAGE]
              for i in range(0, len(body), _ZI_LINES_PER_PAGE)] or [[]]
    total = len(chunks)
    doc = pdf_writer.Document()
    for n, chunk in enumerate(chunks, start=1):
        page = doc.new_page(width=595, height=842)
        y = 30
        lines = list(header_lines)
        if n != drop_page_mark_on:
            lines.append(f"P.{n} of {total}")
        lines += chunk
        for text in lines:
            _place(page, 40, y, text, fontsize=7, font=FONT_CJK_S)
            y += 11
    doc.save(path)


def _zi_hold(name, opening, closing, ccy, price, mv, mv_hkd):
    return (name, opening, closing, ccy, price, mv, mv_hkd)


def _zi_trade(trade_date, settle_date, side, name, qty, price, amount,
              commission="0.00", platform="0.00", settlement=None):
    return (trade_date, settle_date, side, name, qty, price, amount,
            "Commission佣金", commission, "Platform Fee 平台费", platform,
            "Settlement Amount 交收金额", settlement or amount)




def build_za_invest_hold_pdf(path, drift_column=None, drift_swap_columns=False,
                             drop_page_mark_on=None):
    header = _zi_header("01 Apr 2026 — 30 Apr 2026", "04 May 2026", "1,716.00")
    body = _zi_body(
        holdings=[
            _zi_hold("TSTA Testco Alpha 测试甲", "2", "2", "USD",
                     "100.0000", "200.00", "1,560.00"),
            _zi_hold("TSTB Testco Beta 测试乙", "0.5", "0.5", "USD",
                     "40.0000", "20.00", "156.00"),
        ],
        trades=[], incomes=[],
        drift_column=drift_column, drift_swap_columns=drift_swap_columns)
    _zi_write(path, header, body, drop_page_mark_on)




def build_za_invest_trade_pdf(path, with_sell=False):
    """两笔买入：一笔常规（带佣金+平台费），一笔**交收日 = 期末日**（跨期结算）。

    with_sell=True 时额外加一笔卖出——用于钉「卖出不自动入账、期末数量断言
    必然失败从而暴露」这条口径（真单三期从未出现过卖出）。
    """
    trades = [
        _zi_trade("05 May 2026", "06 May 2026", "BUY 买入 ",
                  "TSTA Testco Alpha 测试甲", "1", "110.0000", "111.50",
                  commission="1.00", platform="0.50", settlement="111.50"),
        _zi_trade("29 May 2026", "31 May 2026", "BUY 买入 ",
                  "TSTB Testco Beta 测试乙", "0.25", "44.0000", "11.00"),
    ]
    tsta = ("3", "360.00", "2,808.00")
    total = "2,983.50"
    if with_sell:
        trades.append(
            _zi_trade("20 May 2026", "21 May 2026", "SELL 卖出 ",
                      "TSTA Testco Alpha 测试甲", "0.5", "115.0000", "57.50"))



        tsta = ("2.5", "300.00", "2,340.00")
        total = "2,515.50"
    header = _zi_header("01 May 2026 — 31 May 2026", "03 Jun 2026", total)
    body = _zi_body(
        holdings=[
            _zi_hold("TSTA Testco Alpha 测试甲", "2", tsta[0], "USD",
                     "120.0000", tsta[1], tsta[2]),
            _zi_hold("TSTB Testco Beta 测试乙", "0.5", "0.5", "USD",
                     "45.0000", "22.50", "175.50"),
        ],
        trades=trades, incomes=[])
    _zi_write(path, header, body)




def build_za_invest_div_pdf(path):
    header = _zi_header("01 Jun 2026 — 30 Jun 2026", "02 Jul 2026", "3,334.50")
    body = _zi_body(
        holdings=[
            _zi_hold("TSTA Testco Alpha 测试甲", "3", "3", "USD",
                     "130.0000", "390.00", "3,042.00"),


            _zi_hold("TSTB Testco Beta 测试乙", "0.5", "0.75", "USD",
                     "50.0000", "37.50", "292.50"),
        ],
        trades=[],
        incomes=[(
            "15 Jun 2026",
            "Cash Dividend 现金股息 ",
            "TSTA Testco Alpha 测试甲 ",
            "Remark:CASH DIVIDEND AT USD0.50 PER SHARE ",
            "(-30% TAX) (NET: USD0.35000 PER SHARE)",
            "--", "--", "USD", "1.05",
        )])
    _zi_write(path, header, body)

















FAKE_BOC_TAIL = "0000"
FAKE_BOC_ACCOUNT = f"Assets:CN:BOC:{FAKE_BOC_TAIL}"
BOC_COLS = ["记账日期", "记账时间", "币别", "金额", "余额", "交易名称", "渠道",
            "网点名称", "附言", "对方账户名", "对方卡号/账号", "对方开户行"]
_BOC_WIDTHS = [62, 50, 34, 50, 56, 50, 46, 40, 56, 56, 56, 40]


def boc_row(day, amount, narration="合成附言", payee="合成商户",
            balance="1000.00"):
    """一行流水（12 格）。`------` 是中行表示「空」的占位，vendor 认它。"""
    return [day, "10:00:00", "人民币", amount, balance, "消费", "网上银行",
            "------", narration, payee, "------", "------"]


def build_boc_pdf(path, rows, period=("2026-06-01", "2026-09-01"),
                  password=None, tail=FAKE_BOC_TAIL):
    doc = pdf_writer.Document()
    page = doc.new_page(width=700, height=842)
    f = FONT_CJK_S
    _place(page, 40, 40, "中国银行交易流水明细清单", fontsize=12, font=f)
    _place(page, 40, 60, f"交易区间： {period[0]} 至 {period[1]}",
           fontsize=8, font=f)
    _place(page, 40, 74, "客户姓名： 合成测试", fontsize=8, font=f)



    _place(page, 300, 74, f"借记卡号： 621600******{tail}",
           fontsize=8, font=f)
    x0, y0, rh = 40, 90, 16
    xs = [x0]
    for w in _BOC_WIDTHS:
        xs.append(xs[-1] + w)
    table = [BOC_COLS] + [list(r) for r in rows]
    for i, r in enumerate(table):
        for j, cell in enumerate(r):
            _place(page, xs[j] + 2, y0 + i * rh + 11, str(cell),
                   fontsize=6, font=f)
    for i in range(len(table) + 1):
        page.line((xs[0], y0 + i * rh), (xs[-1], y0 + i * rh))
    for x in xs:
        page.line((x, y0), (x, y0 + len(table) * rh))
    doc.save(path, password=password or None)
    return path


def main():
    fixtures = Path(__file__).parent
    build_hsbc_pdf(fixtures / "hsbc_sample.pdf")
    build_za_pdf(fixtures / "za_sample.pdf")
    build_alipayhk_pdf(fixtures / "alipayhk_sample.pdf")
    build_za_invest_hold_pdf(fixtures / "za_invest_hold_sample.pdf")
    build_za_invest_trade_pdf(fixtures / "za_invest_trade_sample.pdf")
    build_za_invest_div_pdf(fixtures / "za_invest_div_sample.pdf")
    print("生成完成：hsbc_sample.pdf / za_sample.pdf / alipayhk_sample.pdf / "
          "za_invest_{hold,trade,div}_sample.pdf")


if __name__ == "__main__":
    main()
