"""Shared OCR lines and amount verification for the native screenshot readers."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re


class OcrUnavailable(Exception):
    ""


    reason_code = "ocr_unavailable"

    def __init__(self, detail, log=None):
        super().__init__(detail)
        self.detail = detail
        self.log = log


@dataclass(frozen=True)
class Line:
    """一行 OCR 结果（像素坐标，原图尺度）。版面解析器只吃这个。"""
    x0: float
    y0: float
    x1: float
    y1: float
    text: str

    @property
    def cy(self):
        return (self.y0 + self.y1) / 2

    @property
    def h(self):
        return self.y1 - self.y0


def _crop_scales(width, height, cap):
    """按实际变换的像素尺寸去重，不能把 cap 后的同一图计作多遍。"""
    sizes, scales = set(), []
    for requested in (2.0, 3.0, 4.0, 5.0):
        actual = min(requested, cap / max(width, height))
        size = (int(width * actual), int(height * actual))
        if size not in sizes:
            sizes.add(size)
            scales.append(actual)
    return tuple(scales)


def _distinct_crop_scales(box, scales):
    sizes, unique = set(), []
    x0, y0, x1, y1 = box
    for s in scales:
        size = (int(x1 * s) - int(x0 * s), int(y1 * s) - int(y0 * s))
        if size not in sizes:
            sizes.add(size)
            unique.append(s)
    return unique


async def _verify_amount_lines(lines, width, height, read_crop, scales=(2., 3., 4., 5.)):
    """金额词框周围的原像素补读；保留整页的商户、日期、备注与坐标。"""
    out = []
    for ln in lines:
        tail = _AMOUNT_TAIL_RE.match(ln.text)
        starts_amount = re.match(r"^\s*[+" + re.escape(_MINUS) + r"]\s*H", ln.text)
        if ln.x1 < .82 * width or not (starts_amount or tail):
            out.append(ln)
            continue
        amount_text = tail.group(2) if tail else ln.text
        if _explicit_amount(amount_text) is not None:
            out.append(ln)
            continue
        # 并行里的金额仍在最右侧；左边保留足够空白，避免只裁到最后几位。
        pad = max(12.0, ln.h * .5)
        crop_left = min(ln.x0 - pad, .70 * width) if starts_amount else .60 * width
        box = (max(0, int(crop_left)),
               max(0, int(ln.y0 - pad)), width,
               min(height, int(ln.y0 + max(48.0, 2 * ln.h))))
        readings = [await read_crop(box, s) for s in _distinct_crop_scales(box, scales)]
        val = _verified_amount(readings)
        # 数字占位保证并行仍能被拆开；不确定金额不可退回整页的可疑读数。
        text = (f"{'+' if val >= 0 else '-'}HK${abs(val):.2f}"
                if val is not None else "-HK$0?")
        if not starts_amount and tail:
            text = tail.group(1).rstrip() + " " + text
        out.append(Line(ln.x0, ln.y0, ln.x1, ln.y1, text))
    return out


async def _verify_refund_lines(lines, width, height, read_crop, scales=(2., 3., 4., 5.)):
    """完整备注读坏时，独立补读该备注；原 OCR 文本不足就原样保留。"""
    out = []
    for ln in lines:
        if ln.x1 < .82 * width or not _squash(ln.text).startswith("已申请退款") \
                or parse_refund_requested(ln.text) is not None:
            out.append(ln)
            continue
        readings = []
        for margin in (.4, 1.0):
            box = (max(0, int(ln.x0 - ln.h)),
                   max(0, int(ln.y0 - margin * ln.h)), width,
                   min(height, int(ln.y1 + margin * ln.h)))
            readings.extend([(s, await read_crop(box, s))
                             for s in _distinct_crop_scales(box, scales)])
        values = []
        valid_scales = set()
        ambiguous = False
        for scale, texts in readings:
            candidates = [v for text in texts
                          if (v := parse_refund_requested(text)) is not None]
            if len(candidates) > 1:
                ambiguous = True
            values.extend(candidates)
            if candidates:
                valid_scales.add(scale)
        if not ambiguous and len(valid_scales) >= 2 and len(set(values)) == 1:
            ln = Line(ln.x0, ln.y0, ln.x1, ln.y1,
                      f"已申请退款(HK${values[0]:.2f})")
        out.append(ln)
    return out


_MINUS = "-–—―一－−‐‑"


_FULLWIDTH = str.maketrans("０１２３４５６７８９＄＋：", "0123456789$+:")


_AMOUNT_RE = re.compile(
    r"^([+\-])HK\$([0-9]{1,7})[.,，．、。·:：]?([0-9]{2})$")


_AMOUNT_TAIL_RE = re.compile(
    r"^(.*?)\s*([+" + re.escape(_MINUS) + r"]\s*H\s*(?:K|I<|l<|1<|\|<)\s*[$S5＄]?\s*"
    r"[0-9][^\s]{0,12}(?:\s[0-9]{1,2})?)$")


def _squash(text):
    return re.sub(r"\s+", "", (text or "").translate(_FULLWIDTH))


def _normalize_amount(text):
    t = (text or "").translate(_FULLWIDTH).strip()
    t = "".join("-" if ch in _MINUS else ch for ch in t)
    t = re.sub(r"\s+", " ", t)
    # 「K」被读成「I<」「l<」「1<」
    t = re.sub(r"(?<=H)[Il1|]<", "K", t)
    # 符号、HK、$ 之间的空格与 `$` 的错字（S/5）归一成 `-HK$`
    t = re.sub(r"^([+\-]) ?H ?K ?[$S5]? ?", r"\1HK$", t)

    if re.search(r"[0-9] [0-9]$", t):
        return ""
    # 「—HK$7 89」：整数与分之间只剩一个空格
    t = re.sub(r"(?<=[0-9]) (?=[0-9]{2}$)", ".", t).replace(" ", "")
    return t


def parse_amount(text):
    ""
    m = _AMOUNT_RE.match(_normalize_amount(text))
    if not m:
        return None
    sign, ints, cents = m.groups()
    try:
        v = Decimal(f"{int(ints)}.{cents}")
    except (InvalidOperation, ValueError):
        return None
    return v if sign == "+" else -v


def _explicit_amount(text):
    """补读须明确读出分隔符和两位分，不接受纯数字串隐含的小数点。"""
    t = _normalize_amount(text)
    if not re.fullmatch(r"[+\-]HK\$[0-9]{1,7}[.,，．、。·:：][0-9]{2}", t):
        return None
    return parse_amount(t)


def _verified_amount(readings):
    """每遍最多一个金额；两遍一致且所有有效读数无冲突，才接受。"""
    values = []
    for texts in readings:
        candidates = []
        for text in texts:
            tail = _AMOUNT_TAIL_RE.match(text)
            value = _explicit_amount(tail.group(2) if tail else text)
            if value is not None:
                candidates.append(value)
        if len(candidates) > 1:
            return None
        if candidates:
            values.append(candidates[0])
    return values[0] if len(values) >= 2 and len(set(values)) == 1 else None


def parse_refund_requested(text):
    """完整部分退款备注 → 正 Decimal（HKD）；不从付款/退款行推算。"""
    m = re.fullmatch(
        r"已\s*申\s*请\s*退\s*款\s*[（(]\s*H\s*K\s*[$S5]\s*(.*?)\s*[）)]",
        (text or "").translate(_FULLWIDTH).strip())
    value = _explicit_amount("+HK$" + m[1]) if m else None
    return value if value is not None and value > 0 else None
