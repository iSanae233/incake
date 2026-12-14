""
















from decimal import Decimal
from pathlib import Path

W, H = 588, 1280
TITLE_Y = 110            # 「交易记录」上沿
FIRST_Y = 207            # 第一条商户首行上沿
ROW_GAP = 117            # 相邻两条的间距（单行商户）
LINE2 = 36               # 两行商户的第二行下移
DATE_DY = 39             # 日期行相对商户（末行）的下移
MERCHANT_X = 108
AMOUNT_X1 = 563
SECTION_X = 24

FONT = Path(r"C:\Windows\Fonts\msyh.ttc")
FONT_BOLD = Path(r"C:\Windows\Fonts\msyhbd.ttc")


def item(merchant, md, hm, amount, note="", line2=""):
    ""

    return {"merchant": merchant, "line2": line2, "md": md, "hm": hm,
            "amount": amount, "note": note}


def section(year, month):
    return {"section": f"{year}年{month:02d}月"}


def _amount_text(a):

    sign = "+" if a.startswith("+") else "−"
    return f"{sign}HK${a.lstrip('+-')}"


def _date_text(md, hm):
    m, d = md.split("-")
    return f"{m}月{d}日 {hm}"


def layout(rows, top_cut=None, start_y=FIRST_Y):
    """行 → `[(x0, y0, x1, y1, 文本, 种类)]`，种类 merchant/date/amount/note/
    section/title。`top_cut`：一条只露出日期行的「被切掉一半」的条目。"""
    out = [(245, TITLE_Y, 342, TITLE_Y + 24, "交易记录", "title"),
           (62, 38, 154, 58, "23:32", "status")]
    y = start_y
    if top_cut:

        out.append((MERCHANT_X, y - 30, MERCHANT_X + 140, y - 11,
                    _date_text(top_cut["md"], top_cut["hm"]), "date"))
        y += 60
    for r in rows:
        if "section" in r:
            out.append((SECTION_X, y - 20, SECTION_X + 110, y - 2,
                        r["section"], "section"))
            y += 40
            continue
        out.append((MERCHANT_X, y, MERCHANT_X + 22 * len(r["merchant"]), y + 22,
                    r["merchant"], "merchant"))
        at = _amount_text(r["amount"])
        out.append((AMOUNT_X1 - 13 * len(at), y, AMOUNT_X1, y + 22, at, "amount"))
        last = y
        if r["line2"]:
            last = y + LINE2
            out.append((MERCHANT_X, last, MERCHANT_X + 22 * len(r["line2"]),
                        last + 22, r["line2"], "merchant"))
        dy = last + DATE_DY
        out.append((MERCHANT_X, dy, MERCHANT_X + 140, dy + 19,
                    _date_text(r["md"], r["hm"]), "date"))
        if r["note"]:
            out.append((AMOUNT_X1 - 20 * len(r["note"]), dy, AMOUNT_X1, dy + 19,
                        r["note"], "note"))
        y = last + ROW_GAP
    return out


def shot_lines(rows, top_cut=None, bottom_cut=None):
    """合成「OCR 行」。`bottom_cut`：最后再画一条只露出商户与金额、日期行
    落在屏幕外的条目。"""
    from importers.wechathk_shots import Line
    boxes = layout(rows, top_cut=top_cut)
    if bottom_cut:
        y = max(b[3] for b in boxes) + 40
        at = _amount_text(bottom_cut["amount"])
        boxes.append((MERCHANT_X, y, MERCHANT_X + 100, y + 22,
                      bottom_cut["merchant"], "merchant"))
        boxes.append((AMOUNT_X1 - 13 * len(at), y, AMOUNT_X1, y + 22, at, "amount"))
    return [Line(x0, y0, x1, y1, t) for x0, y0, x1, y1, t, _k in boxes]


def fonts_available():
    return FONT.exists() and FONT_BOLD.exists()


def render_shot(path, rows):
    """按 `layout()` 的几何用 PIL 画一张截图（PNG）。"""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (W, H), "white")
    dr = ImageDraw.Draw(img)
    dr.rectangle([0, 0, W, 155], fill=(237, 237, 237))
    f_title = ImageFont.truetype(str(FONT_BOLD), 24)
    f_merch = ImageFont.truetype(str(FONT), 21)
    f_amt = ImageFont.truetype(str(FONT_BOLD), 22)
    f_date = ImageFont.truetype(str(FONT), 18)
    f_note = ImageFont.truetype(str(FONT), 16)
    for x0, y0, x1, _y1, text, kind in layout(rows):
        if kind == "title":
            dr.text((x0, y0), text, font=f_title, fill=(0, 0, 0))
        elif kind == "status":
            continue
        elif kind == "merchant":
            dr.text((x0, y0), text, font=f_merch, fill=(25, 25, 25))
        elif kind == "date":
            dr.text((x0, y0), text, font=f_date, fill=(140, 140, 140))
        elif kind == "section":
            dr.text((x0, y0), text, font=f_date, fill=(60, 60, 60))
        elif kind == "amount":
            color = (230, 170, 0) if text.startswith("+") else (0, 0, 0)
            w = dr.textlength(text, font=f_amt)
            dr.text((AMOUNT_X1 - w, y0), text, font=f_amt, fill=color)
        elif kind == "note":
            w = dr.textlength(text, font=f_note)
            dr.text((AMOUNT_X1 - w, y0), text, font=f_note, fill=(230, 60, 60))
    # 每条之间的分隔线与左侧图标（版式噪声，OCR 不该把它们读成字）
    for x0, y0, _x1, _y1, _t, kind in layout(rows):
        if kind == "merchant" and x0 == MERCHANT_X:
            dr.ellipse([24, y0 + 2, 84, y0 + 62], fill=(7, 193, 96))
    img.save(path)
    return Path(path)


# ── 合成众安综合月结单（只为贴合用例） ─────────────────────────────

FAKE_ZA_ACCOUNT = "Assets:HK:FakeZA:0002"


def build_za_pdf(path, rows, statement_date="05 Sep 2026",
                 opening="1,000.00"):
    ""
    from tests.fixtures import pdf_writer
    from tests.fixtures.build_pdfs import _place

    doc = pdf_writer.Document()
    page = doc.new_page(width=595, height=842)
    y = 40
    _place(page, 50, y, "CONSOLIDATED MONTHLY STATEMENT")
    y += 15
    _place(page, 50, y, "ZA Bank Limited")
    y += 15
    _place(page, 50, y, f"Statement Date : {statement_date}")
    y += 25
    DATE_X = [20, 45, 70]
    DEP_X1, WD_X1, BAL_X1 = 400, 460, 520

    def right(x1, text):
        _place(page, x1 - pdf_writer.text_width(text), y, text)

    _place(page, 50, y, "HKD Savings")
    y += 15
    for x, t in ((20, "Date"), (120, "Details"), (380, "Deposit"),
                 (440, "Withdrawal"), (500, "Balance")):
        _place(page, x, y, t)
    y += 15
    _place(page, 120, y, "Opening balance")
    right(BAL_X1, opening)
    y += 15
    bal = Decimal(opening.replace(",", ""))
    for date, details, dep, wd in rows:
        d, m, yr = date.split()
        for x, t in zip(DATE_X, (d, m, yr)):
            _place(page, x, y, t)
        _place(page, 120, y, details)
        if dep:
            right(DEP_X1, dep)
            bal += Decimal(dep)
        if wd:
            right(WD_X1, wd)
            bal -= Decimal(wd)
        right(BAL_X1, f"{bal:,.2f}")
        y += 15
    _place(page, 50, y, "Important Notice")
    doc.save(path)
    return Path(path)
