"""行情刷新的纯计算核心（F-31 第①件）：异动熔断 + 同日幂等判定。

**零 I/O**——不碰网络、不碰文件系统。取价（`scripts/fetch_prices.py`）与
落盘（`core/application/price_updates.py`）分别留在各自入口，
这里只对「已取到的报价」与「prices.bean 现有文本」做判定：与
`core/invest_view.py` 同一条纪律（core 层不得依赖 scripts 层），也让判据
本身可以脱离网络单独钉测试。

三件事：
  1. `parse_existing()`——把 prices.bean 现有文本抽成按 (标的, 报价币) 分组、
     按日期升序的价格序列（只认标准价格行，其余行原样忽略）。
  2. `plan()`——本次取到的报价里，哪些能写、哪些同日已有跳过、哪些被
     异动熔断拦下（坑 117 长效护栏：2:1 拆股是新价对旧价 −50%，新价配
     旧股数会让市值无声腰斩）。**熔断可被机读到的拆股事件放行**——
     偏离超阈值但窗口内查到拆股 → 不拦、进 `corporate_actions`；
     查不到才维持警告（待办 16 逃生门的第一半）。
  3. `format_line()`——决定写下去的那一行长什么样，与既有 CLI 脚本
     （`scripts/fetch_prices.py`）的格式逐字节一致，写入来源不该从行本身
     的格式上被分辨出来。
"""

import re
from decimal import Decimal

# 拆股/并股护栏：新价与该标的最近一条已知价比对，偏离超过此阈值一律拒写、
# 只报警不落盘。40% 是特意留出常规波动余量后选的——2:1 拆股是 −50%，3:1
# 并股是 +200%，两者都远超「一天之内正常涨跌」的量级（含加密资产的暴涨
# 暴跌），40% 已经足够把两类事件之间的正常波动排除在熔断范围之外。
# 常量而非写死在判断式里：数字本身承载着「为什么是这个数」，改动需要
# 重新过一遍这段注释里的推理，不是随手调一个阈值。
DEVIATION_THRESHOLD = Decimal("0.40")

_PRICE_LINE_RE = re.compile(
    r"^([0-9]{4}-[0-9]{2}-[0-9]{2})\s+price\s+([A-Za-z][A-Za-z0-9._-]*)\s+"
    r"(-?[0-9]+(?:\.[0-9]+)?)\s+([A-Za-z][A-Za-z0-9._-]*)\b"
)


def parse_existing(text):
    """prices.bean 现有文本 → {(commodity, quote): [(date_str, Decimal), ...]}
    升序。

    只认标准价格行（`YYYY-MM-DD price SYMBOL PRICE QUOTE`，`;` 尾注可有可
    无），非价格行（option/plugin/注释/空行）原样忽略——与
    `core/month_state.prices_digest` 反过来的同一份宽容：那边关心的是
    「非价格行也算变动」，这里只关心价格行本身，互不冲突。
    """
    out = {}
    for raw in text.splitlines():
        m = _PRICE_LINE_RE.match(raw.strip())
        if not m:
            continue
        d, sym, price, quote = m.groups()
        out.setdefault((sym, quote), []).append((d, Decimal(price)))
    for v in out.values():
        v.sort(key=lambda t: t[0])
    return out


def quantize(v):
    ""





    v = Decimal(str(v))
    digits = 6 if v < 1 else (4 if v < 1000 else 2)
    return v.quantize(Decimal(1).scaleb(-digits))


def format_line(date_str, symbol, price, quote):
    """一行价格指令，格式与 `scripts/fetch_prices.py` 的自动取价行一致
    （含 `; auto` 尾注——`core/month_state.prices_digest` 与既有取价管道
    的幂等过滤都认这个尾注，写入来源不该在行格式上被分辨出来）。"""
    return f"{date_str} price {symbol}  {price} {quote}  ; auto"



def legacy_batch(text, quotes, day):
    """Replace one day's old automatic lines with the original CLI format."""
    lines = [line for line in text.splitlines()
             if not (line.startswith(day + " price") and "; auto" in line)
             and not line.startswith(f"; {day} 自动取价")]
    lines.append(f"; {day} 自动取价（法币 er-api/frankfurter，加密 Kraken，美股 Yahoo）")
    for (base, quote), value in sorted(quotes.items()):
        digits = 6 if value < 1 else (4 if value < 1000 else 2)
        lines.append(f"{day} price {base}  {value:.{digits}f} {quote}  ; auto")
    return "\n".join(lines) + "\n"


def plan(existing, quotes, day, splits=None):
    ""








































    from core import corporate_actions as ca

    splits = splits or {}
    to_write, skipped, warnings, actions = [], [], [], []
    for (sym, quote), (d, price) in sorted(quotes.items()):
        history = existing.get((sym, quote)) or []
        if any(hd == d for hd, _ in history):
            skipped.append({"symbol": sym, "quote": quote, "date": d})
            continue
        if history:
            last_date, last_price = history[-1]
            if last_price != 0:
                deviation = abs(price - last_price) / last_price
                if deviation > DEVIATION_THRESHOLD:
                    hits = ca.splits_between(splits.get(sym) or [],
                                             after=last_date, upto=d)
                    row = {
                        "symbol": sym, "quote": quote,
                        "old_date": last_date, "old_price": str(last_price),
                        "new_price": str(price), "deviation": str(deviation),
                    }
                    if hits:
                        ratio = "、".join(s.ratio_text for s in hits)
                        row["ratio"] = ratio
                        row["effective"] = hits[-1].date.isoformat()
                        row["message"] = (
                            f"{sym} 新价 {price} 较 {last_date} 旧价 "
                            f"{last_price} 偏离 {deviation * 100:.0f}%，"
                            f"已机读到 {ratio} 拆股（生效日 "
                            f"{hits[-1].date.isoformat()}）：新价照写，"
                            f"持仓数量须由公司行动分录同步重整")
                        actions.append(row)
                        to_write.append((d, sym, price, quote))
                        continue
                    row["message"] = (
                        f"{sym} 新价 {price} 较 {last_date} 旧价 "
                        f"{last_price} 偏离 {deviation * 100:.0f}%，"
                        "未查到拆股事件，疑似真实异动，拒写待人工确认")
                    warnings.append(row)
                    continue
        to_write.append((d, sym, price, quote))
    return {"to_write": to_write, "skipped_same_day": skipped,
            "warnings": warnings, "corporate_actions": actions}
