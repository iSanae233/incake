""






































from core.contracts.source_formats import FILENAME_RE, WECHATHK_SHOTS as CHANNEL, shot_month
import hashlib
from core.contracts.importer_versions import IMPORTER_VERSIONS
from importers.ocr_amounts import (
    OcrUnavailable, Line, _crop_scales, _distinct_crop_scales, _verify_amount_lines, _verify_refund_lines,
    _MINUS, _FULLWIDTH, _AMOUNT_RE, _AMOUNT_TAIL_RE, _squash, _normalize_amount,
    parse_amount, _explicit_amount, _verified_amount, parse_refund_requested,
)

VERSION = IMPORTER_VERSIONS["wechathk_shots"]

import asyncio
import difflib
import re
import statistics
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from importers.ingestion import Importer as BeangulpImporter




OCR_SCALE = 2.0
#: 要求的识别语言。中文 Windows 11 自带；英文版 Windows 要用户自己加装
OCR_LANG = "zh-Hans-CN"


# ── 1. OCR ──────────────────────────────────────────────────────

_ASCII_WORD = re.compile(r"[A-Za-z0-9&'.]")


def join_words(words):
    """OCR 词 → 一行文本。WinRT 对中文按**字**切词、词间一律补空格
    （「美 团 平 台 商 户」）；这里只在两个拉丁字母/数字之间留空格
    （「Manner Coffee」「Microworks ACG Ltd」），其余全部拼紧。"""
    out = ""
    for w in words:
        w = (w or "").strip()
        if not w:
            continue
        if out and _ASCII_WORD.match(out[-1]) and _ASCII_WORD.match(w[0]):
            out += " "
        out += w
    return out


async def _ocr_async(data, scale, lang):
    try:
        from winrt.windows.globalization import Language
        from winrt.windows.graphics.imaging import (
            BitmapAlphaMode, BitmapBounds, BitmapDecoder, BitmapInterpolationMode,
            BitmapPixelFormat, BitmapTransform, ColorManagementMode,
            ExifOrientationMode)
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import (DataWriter,
                                                   InMemoryRandomAccessStream)
    except Exception as exc:                       # noqa: BLE001
        raise OcrUnavailable(
            "这台电脑上的应用缺少截图文字识别组件，读不了截图。请更新到最新"
            "版本的应用后重新识别", log=f"winrt import: {type(exc).__name__}")

    tags = [str(lg.language_tag) for lg in
            OcrEngine.available_recognizer_languages]
    pick = lang if lang in tags else next(
        (t for t in tags if t.lower().startswith("zh-hans")), None)
    eng = OcrEngine.try_create_from_language(Language(pick)) if pick else None
    if eng is None:
        raise OcrUnavailable(
            "这台电脑的 Windows 没有中文（简体）文字识别组件，读不了截图。"
            "请在 Windows「设置 → 时间和语言 → 语言和区域」里添加「中文"
            "（简体，中国）」语言（含光学字符识别），然后回到这里重新识别",
            log="no zh-Hans recognizer; have: " + ",".join(tags))

    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(data)
    await writer.store_async()
    writer.detach_stream()
    stream.seek(0)
    dec = await BitmapDecoder.create_async(stream)
    width, height = dec.pixel_width, dec.pixel_height

    cap = float(OcrEngine.max_image_dimension or 10000)
    s = max(1.0, min(scale, cap / max(width, height)))
    t = BitmapTransform()
    t.scaled_width = int(width * s)
    t.scaled_height = int(height * s)
    t.interpolation_mode = BitmapInterpolationMode.FANT
    bmp = await dec.get_software_bitmap_transformed_async(
        BitmapPixelFormat.BGRA8, BitmapAlphaMode.PREMULTIPLIED, t,
        ExifOrientationMode.IGNORE_EXIF_ORIENTATION,
        ColorManagementMode.DO_NOT_COLOR_MANAGE)
    res = await eng.recognize_async(bmp)
    lines = []
    for ln in res.lines:
        ws = list(ln.words)
        if not ws:
            continue
        rs = [w.bounding_rect for w in ws]
        lines.append(Line(
            x0=min(r.x for r in rs) / s, y0=min(r.y for r in rs) / s,
            x1=max(r.x + r.width for r in rs) / s,
            y1=max(r.y + r.height for r in rs) / s,
            text=join_words([w.text for w in ws])))
    # 整页 OCR 即使能 parse，也可能漏掉一个数字。只从原图金额区域补读，
    # 不用交易/银行数据作候选；至少两种尺度明确读出两位分且无冲突才接受。
    async def read_crop(box, factor):
        x0, y0, x1, y1 = box
        transform = BitmapTransform()
        transform.scaled_width = int(width * factor)
        transform.scaled_height = int(height * factor)
        transform.interpolation_mode = BitmapInterpolationMode.FANT
        bx, by = int(x0 * factor), int(y0 * factor)
        transform.bounds = BitmapBounds(
            bx, by, int(x1 * factor) - bx, int(y1 * factor) - by)
        crop = await dec.get_software_bitmap_transformed_async(
            BitmapPixelFormat.BGRA8, BitmapAlphaMode.PREMULTIPLIED, transform,
            ExifOrientationMode.IGNORE_EXIF_ORIENTATION,
            ColorManagementMode.DO_NOT_COLOR_MANAGE)
        result = await eng.recognize_async(crop)
        return [join_words([w.text for w in ln.words]) for ln in result.lines]

    scales = _crop_scales(width, height, cap)
    lines = await _verify_amount_lines(lines, width, height, read_crop, scales)
    lines = await _verify_refund_lines(lines, width, height, read_crop, scales)
    return width, height, lines


def ocr_bytes(data, scale=OCR_SCALE, lang=OCR_LANG):
    """图片字节 → `(宽, 高, [Line])`。引擎不可用抛 `OcrUnavailable`；
    图片本身解不开（不是图、坏图）抛别的异常（调用方当 parse_failed）。"""
    import platform
    if platform.system() == "Darwin":
        from importers import macos_ocr
        return asyncio.run(macos_ocr.recognize(bytes(data), scale, lang))
    if platform.system() != "Windows":
        raise OcrUnavailable(
            "截图文字识别只在 Windows 和 macOS 上可用，这台电脑读不了截图",
            log=f"platform {platform.system()}")
    return asyncio.run(_ocr_async(bytes(data), scale, lang))


def ocr_image(path, scale=OCR_SCALE, lang=OCR_LANG):
    return ocr_bytes(Path(path).read_bytes(), scale, lang)


def ocr_available():
    """`(True, None)` 或 `(False, OcrUnavailable)`——测试与自检用的探针。"""
    try:
        import platform
        if platform.system() == "Darwin":
            from importers import macos_ocr
            macos_ocr.probe(OCR_LANG)
            return True, None
        if platform.system() != "Windows":
            raise OcrUnavailable("非 Windows", log="platform")

        async def probe():
            from winrt.windows.globalization import Language   # noqa: F401
            from winrt.windows.media.ocr import OcrEngine
            tags = [str(lg.language_tag)
                    for lg in OcrEngine.available_recognizer_languages]
            if not any(t.lower().startswith("zh-hans") for t in tags):
                raise OcrUnavailable("无中文识别组件", log=",".join(tags))
        asyncio.run(probe())
        return True, None
    except OcrUnavailable as exc:
        return False, exc
    except Exception as exc:                       # noqa: BLE001
        return False, OcrUnavailable("组件缺失", log=type(exc).__name__)


# ── 2. 版面解析（纯函数）────────────────────────────────────────

# OCR 常见错字的归一：减号读成「一」「—」，「$」读成「S」「5」，小数点读成
# 全角句点/逗号/顿号，冒号读成全角冒号或句点
# 行尾的「形似金额」：符号 + HK（含 K 的错字）+ 数字开头的一小段。读得出读不出
# 都算——并行里的金额读坏了也要拆出来占位，交给补读，不能让整行当商户名
_DATE_RE = re.compile(
    r"^([0-9]{1,2})月([0-9]{1,2})日\s*([0-9]{1,2})[:：.．。]?([0-9]{2})$")
_EN_DATE_RE = re.compile(r"^([0-9]{2})-([0-9]{2})([0-9]{2}):([0-9]{2})$")
# 「像日期」：读不全也要当条目边界用，否则它会被当成下一条的商户首行
_DATEISH_RE = re.compile(r"月.{0,3}日|[0-9]{1,2}\s*[:：.．]\s*[0-9]{2}\s*$")
_SECTION_RE = re.compile(r"^([0-9]{4})年([0-9]{1,2})月$")
_EN_SECTION_RE = re.compile(r"^([0-9]{4})-([0-9]{2})$")
_TITLES = {"交易记录", "transactions"}
_REFUND_RE = re.compile(r"^退款\s*[" + re.escape(_MINUS) + r"~～·・•]?\s*(.+)$")
_TRANSFER_RE = re.compile(r"^WeChat\s*转账\s*[" + re.escape(_MINUS) + r"~～·・•]?\s*(.*)$",
                          re.I)
_EN_KIND_RE = re.compile(r"^(Refund|Transfer)\s*[-–—−]\s*(\S.*)$", re.I)


def parse_date(text):
    """`10月08日 16:16` → `(月, 日, "HH:MM")`；读不出 None。

    时刻里「:0」两个字形常被并读成「℃」（形如 `10℃5` = 10:05），只在「日」
    之后的时刻段里还原——月日段的「℃」不猜，照旧读不出。"""
    t = _squash(text)
    if "日" in t:
        head, _sep, tail = t.partition("日")
        t = head + "日" + tail.replace("℃", ":0")
    m = _DATE_RE.match(t) or _EN_DATE_RE.match(t)
    if not m:
        return None
    mo, d, hh, mm = (int(x) for x in m.groups())
    # The screenshot omits the year. February 29 remains possible until the year is known.
    if not (1 <= mo <= 12 and 1 <= d <= monthrange(2000, mo)[1] and hh <= 23 and mm <= 59):
        return None
    return mo, d, f"{hh:02d}:{mm:02d}"


def parse_section(text):
    ""
    t = _squash(text)
    m = _SECTION_RE.match(t) or _EN_SECTION_RE.match(t)
    if not m:
        return None
    y, mo = int(m[1]), int(m[2])
    return (y, mo) if 1 <= mo <= 12 else None


def clean_merchant(parts):
    """商户行（可两行）→ `(种类, 展示名)`。

    种类：`payment` | `refund`（「退款-xx」，展示名取 xx）| `transfer`
    （「WeChat转账-转给xx」，展示名保留整串、破折号归一成「-」）。"""
    name = join_words(parts)
    english = _EN_KIND_RE.match(name)
    if english:
        label, counterparty = english.groups()
        if label.casefold() == "refund":
            return "refund", counterparty
        return "transfer", f"Transfer-{counterparty}"
    m = _REFUND_RE.match(name)
    if m:
        kind, rest = "refund", m.group(1).strip()
        mt = _TRANSFER_RE.match(rest)
        if mt:
            return kind, f"WeChat转账-{mt.group(1).strip()}".rstrip("-")
        return kind, rest
    mt = _TRANSFER_RE.match(name)
    if mt:
        return "transfer", f"WeChat转账-{mt.group(1).strip()}".rstrip("-")
    return "payment", name


@dataclass
class ShotItem:
    """一张截图里读出的一条交易（年份待定：页面只印月日）。"""
    month: int
    day: int
    time: str
    amount: Decimal
    merchant: str
    kind: str
    note: str = ""
    year: int = 0
    refs: list = field(default_factory=list)
    #: 商户首行在图中的纵坐标（多遍识别补读用；不进去重键）
    y: float = 0.0
    #: 仅来自该消费行完整的「已申请退款(HK$...)」备注；不代表已到账。
    refund_requested_amount: Decimal | None = None
    refund_requested_currency: str | None = None

    @property
    def date(self):
        return date(self.year, self.month, self.day)

    @property
    def key(self):
        return (self.month, self.day, self.time, self.amount)


def _median(xs, default):
    xs = [x for x in xs if x > 0]
    return statistics.median(xs) if xs else default


def parse_layout(lines, width, height):
    """OCR 行 → `{"items": [ShotItem], "partial": n, "unreadable": n,
    "sections": [(年, 月)]}`。纯函数：不碰 OCR、不碰文件、不读时钟。"""
    W, H = float(width), float(height)
    lines = sorted(lines, key=lambda ln: (ln.y0, ln.x0))
    title = next((ln for ln in lines if _squash(ln.text).casefold() in _TITLES), None)
    top = (title.y1 + title.h) if title else 0.0
    body = [ln for ln in lines if ln.y0 >= top]

    dates = [ln for ln in body if parse_date(ln.text)]
    if not dates:
        return {"items": [], "partial": 0, "unreadable": 0, "unreadable_at": [],
                "line_height": 20.0,
                "sections": [s for s in (parse_section(ln.text) for ln in body) if s]}
    col_x = statistics.median(ln.x0 for ln in dates)
    tol_x = 0.05 * W
    right_edge = 0.82 * W



    frag = [ln for ln in body if abs(ln.x0 - col_x) > tol_x
            and ln.x0 > col_x and ln.x1 < right_edge]
    merged_body, eaten = [], set()
    for ln in body:
        if abs(ln.x0 - col_x) <= tol_x:
            for f in sorted(frag, key=lambda f: f.x0):
                hh = max(ln.h, f.h)
                if id(f) not in eaten and abs(f.cy - ln.cy) < 0.4 * hh \
                        and 0 <= f.x0 - ln.x1 < 2.5 * hh:
                    ln = Line(ln.x0, min(ln.y0, f.y0), f.x1, max(ln.y1, f.y1),
                              join_words([ln.text, f.text]))
                    eaten.add(id(f))
        merged_body.append(ln)
    body = [ln for ln in merged_body if id(ln) not in eaten]

    sections, left, right = [], [], []
    for ln in body:
        sec = parse_section(ln.text)
        if sec and ln.x0 < col_x - tol_x / 2:
            sections.append((ln, sec))
            continue
        if abs(ln.x0 - col_x) <= tol_x:
            m = _AMOUNT_TAIL_RE.match(ln.text)
            if m and m.group(1).strip() and ln.x1 >= right_edge:
                # OCR 把超长商户名与金额并成了一行：从尾部拆开
                cut = ln.x0 + (ln.x1 - ln.x0) * len(m.group(1)) / max(len(ln.text), 1)
                left.append(Line(ln.x0, ln.y0, cut, ln.y1, m.group(1)))
                right.append(Line(cut, ln.y0, ln.x1, ln.y1, m.group(2)))
            else:
                left.append(ln)
        elif ln.x1 >= right_edge:
            right.append(ln)

    lh = _median([ln.h for ln in left if not parse_date(ln.text)],
                 _median([ln.h for ln in dates], 20.0))
    vals = {id(ln): parse_amount(ln.text) for ln in right}
    # 右列里「形似金额」的行（读得出、读不出都算）——金额只认与商户首行
    # 同高的那一个；读不出的照样占位，挡住它被当成备注
    amountish = [ln for ln in right
                 if vals[id(ln)] is not None or re.match(
                     r"^\s*[+" + re.escape(_MINUS) + r"]\s*H", ln.text)]
    notes = [ln for ln in right if ln not in amountish]

    def aligned_amount(ln):
        """与该行同高的金额行（读不出返回 (行, None)；没有返回 None）。"""
        hit = [a for a in amountish if abs(a.cy - ln.cy) <= 0.6 * lh]
        if not hit:
            return None
        a = min(hit, key=lambda a: abs(a.cy - ln.cy))
        return a, vals[id(a)]

    # 事件流：商户行 / 日期行 / 读坏的日期行 / 分节行，按纵坐标排开
    events = [(ln.y0, "section", ln) for ln, _s in sections]
    for ln in left:
        if parse_date(ln.text):
            events.append((ln.y0, "date", ln))
        elif _DATEISH_RE.search(_squash(ln.text)) and \
                sum(ch.isdigit() for ch in ln.text) >= 3:
            events.append((ln.y0, "baddate", ln))     # 读坏的日期行仍是边界
        else:
            events.append((ln.y0, "merchant", ln))
    events.sort(key=lambda e: e[0])

    # 分组：日期行是条目的下边界。组内若有第二行也对着一个金额，说明中间
    # 那条的日期行整个没被识别出来——从那一行拆开，前半截没有日期，不猜
    groups, pending = [], []
    for _y, kind, ln in events:
        if kind == "merchant":
            if pending and aligned_amount(ln) is not None:
                groups.append((pending, "nodate"))
                pending = []
            pending.append(ln)
            continue
        if kind == "section":
            if pending:
                groups.append((pending, "nodate"))
            pending = []
            continue
        groups.append((pending, ln if kind == "date" else "nodate"))
        pending = []
    if pending:
        groups.append((pending, "bottom"))           # 底部被屏幕切掉日期

    items, partial, slots = [], 0, []
    for merch, end in groups:
        if not merch:
            partial += 1                              # 顶部被切：只剩日期行
            continue
        first = merch[0]
        amt = aligned_amount(first)
        cut_top = (first.y0 - top) < 0.5 * lh and first.h < 0.8 * lh
        if end == "bottom" or (not isinstance(end, str) and end.y1 > H - 2) \
                or cut_top or (amt is None and first is left[0]):
            partial += 1
            continue
        if isinstance(end, str) or amt is None or amt[1] is None:
            slots.append(first.y0)                    # 读不出：记下位置待补读
            continue
        val = amt[1]
        mo, d, hhmm = parse_date(end.text)
        kind, name = clean_merchant([ln.text for ln in merch])
        if not name or (kind == "refund" and val < 0):
            slots.append(first.y0)                    # 退款却是减号：读错了，不猜
            continue
        bound_notes = [ln.text for ln in notes
                       if end.y0 - 0.6 * lh <= ln.cy <= end.y1 + 0.6 * lh]
        raw_note = join_words(bound_notes)
        note = raw_note if re.match(r"[A-Za-z]", raw_note) else _squash(raw_note)
        requested = (parse_refund_requested("".join(bound_notes))
                     if val < 0 and kind != "refund" else None)
        items.append(ShotItem(month=mo, day=d, time=hhmm, amount=val,
                              merchant=name, kind=kind, note=note, y=first.y0,
                              refund_requested_amount=requested,
                              refund_requested_currency="HKD" if requested is not None else None))
    return {"items": items, "partial": partial, "unreadable": len(slots),
            "unreadable_at": slots, "line_height": lh,
            "sections": [sec for _ln, sec in sections]}


def fill_unreadable(doc, alt):
    """主遍读不出的条目，拿另一遍（换倍数重识别）同一位置读出来的补上。

    只补**主遍读不出**的位置：主遍读出来的不拿别的遍去「纠正」——两遍读数
    不同时没有裁判，宁缺不猜。默认 OCR 已在进入版面解析前对残缺金额做
    原像素补读；这里仍不覆盖已读条目的时间、商户、金额及备注。"""
    lh = doc.get("line_height") or 20.0
    left, items = [], list(doc["items"])
    for y in doc.get("unreadable_at") or []:
        hit = next((it for it in alt["items"] if abs(it.y - y) < 0.5 * lh), None)
        if hit is None:
            left.append(y)
        else:
            items.append(hit)
    items.sort(key=lambda it: it.y)
    return {**doc, "items": items, "unreadable": len(left), "unreadable_at": left}


# ── 3. 年份与合并去重 ────────────────────────────────────────────

def resolve_year(month, target, sections=()):
    ""

    for y, mo in sections:
        if mo == month:
            return y
    ty, tm = (int(x) for x in str(target).split("-"))
    best = min((ty - 1, ty, ty + 1),
               key=lambda y: abs((y * 12 + month) - (ty * 12 + tm)))
    return best


def _similar(a, b):
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.5


def merge_shots(shots, target):
    ""



    secs = [s for _n, doc in shots for s in doc.get("sections") or []]
    merged = []
    uncertain_annotations = set()
    for name, doc in shots:
        taken = set()
        for it in doc.get("items") or []:
            it = ShotItem(**{**it.__dict__, "refs": [name]})
            it.year = resolve_year(it.month, target, secs)
            hit = next((m for m in merged
                        if id(m) not in taken and m.key == it.key
                        and m.year == it.year and name not in m.refs
                        and _similar(m.merchant, it.merchant)), None)
            if hit is not None:
                taken.add(id(hit))
                hit.refs.append(name)
                if len(it.merchant) > len(hit.merchant):
                    hit.merchant = it.merchant     # 取读得更全的那一版
                if it.note and not hit.note:
                    hit.note = it.note
                if hit.refund_requested_amount is not None and it.refund_requested_amount is not None \
                        and hit.refund_requested_amount != it.refund_requested_amount:
                    hit.refund_requested_amount = hit.refund_requested_currency = None
                    uncertain_annotations.add(id(hit))
                if id(hit) not in uncertain_annotations and hit.refund_requested_amount is None \
                        and it.refund_requested_amount is not None:
                    hit.refund_requested_amount = it.refund_requested_amount
                    hit.refund_requested_currency = it.refund_requested_currency
                continue
            merged.append(it)
            taken.add(id(it))
    merged.sort(key=lambda m: (m.year, m.month, m.day, m.time))
    return merged


# ── 4. 文件层与 beangulp 接缝 ───────────────────────────────────




FALLBACK_SCALES = (3.0, 1.5, 2.5)

_cache = {}


def parse_file(path, ocr=None):
    """一张截图 → `parse_layout` 结果 + `width/height/passes`。

    主遍按 `OCR_SCALE` 识别；有读不出的条目时依次换 `FALLBACK_SCALES` 重识别，
    只补那几个位置（`fill_unreadable`）。`ocr(path, scale)` 可注入（测试）。
    识别复核与贴合钩子按路径及原图实际内容复用本进程的识别结果。"""
    p = Path(path)
    if ocr is not None:
        return _parse_passes(lambda scale: ocr(p, scale=scale))
    return parse_snapshot(p, p.read_bytes())


def parse_snapshot(path, image):
    key = (str(Path(path).resolve()), hashlib.sha256(image).hexdigest())
    if key not in _cache:
        _cache[key] = _parse_passes(lambda scale: ocr_bytes(image, scale=scale))
    return _cache[key]


def _parse_passes(recognize):
    w, h, lines = recognize(OCR_SCALE)
    doc = parse_layout(lines, w, h)
    passes = 1
    for s in FALLBACK_SCALES:
        if not doc["unreadable"]:
            break
        w2, h2, l2 = recognize(s)
        doc = fill_unreadable(doc, parse_layout(l2, w2, h2))
        passes += 1
    return dict(doc, width=w, height=h, passes=passes)


class Importer(BeangulpImporter):
    """beangulp 接缝：认领 `wechathk-<月>-<n>.png|jpg`，**提取永远为空**。

    认领是为了让识别复核与提取都「看见」这些文件（可读计数、原因码）；
    真正的读图在 `parse()`，由贴合钩子（`importers/enrich.py`）与识别复核
    按需调用——提取产物里它只占一个空分节，不生任何分录。"""

    enrichment = True

    def identify(self, filepath):
        return bool(FILENAME_RE.match(Path(filepath).name))

    def account(self, filepath):
        return ""

    def date(self, filepath):
        return None

    def filename(self, filepath):
        return None

    def extract(self, filepath, existing=None):
        return []

    def parse(self, filepath):
        return parse_file(filepath)

    parse_snapshot = staticmethod(parse_snapshot)


def read_shots(paths, parse=None):
    """`[截图路径]` → `{"docs": [(文件名, 解析结果)], "files": {文件名: 状态}, "status",
    "detail"}`。OCR 不可用时整批同一个状态（同一台机器），不抛。"""
    parse = parse or parse_file
    docs, files = [], {}
    status, detail, log = "ok", None, None
    for p in sorted(paths, key=lambda p: _shot_order(Path(p).name)):
        name = Path(p).name
        try:
            original_hash = hashlib.sha256(Path(p).read_bytes()).hexdigest()
            doc = parse(p)
            if hashlib.sha256(Path(p).read_bytes()).hexdigest() != original_hash:
                raise OSError("screenshot changed during parsing")
        except OcrUnavailable as exc:
            status, detail, log = "ocr_unavailable", exc.detail, exc.log
            files[name] = {"code": "ocr_unavailable", "detail": exc.detail,
                           "log": exc.log}
            continue
        except Exception as exc:                   # noqa: BLE001
            files[name] = {"code": "parse_failed",
                           "log": f"{type(exc).__name__}: {str(exc)[:120]}"}
            continue
        n = len(doc["items"])
        files[name] = {"code": "ok" if n else "unsupported",
                       "items": n, "partial": doc.get("partial", 0),
                       "unreadable": doc.get("unreadable", 0), "sha256": original_hash}
        docs.append((name, doc))
    return {"docs": docs, "files": files, "status": status, "detail": detail,
            "log": log}


def _shot_order(name):
    m = FILENAME_RE.match(name)
    return (m.group(1), int(m.group(2))) if m else ("", 0)
