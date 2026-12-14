"""Exact market-price content watermark for one statement month."""
from pathlib import Path
import hashlib
import re


_PRICE_DATE_RE = re.compile(r"([0-9]{4}-[0-9]{2})-[0-9]{2}")
_METADATA_RE = re.compile(r"\s+[a-z][a-z0-9_-]*:\s")


def prices_digest(root, month):
    """`prices.bean` 中「日期 ≤ 该月月末」的行的内容摘要（stale 归因用）。

    为什么不能用 mtime：`scripts/fetch_prices.py` 每天往 prices.bean **追加
    未来日期**的行情行，文件 mtime 天天变，而某月的报表只依赖日期 ≤ 该月
    月末的价格行（重结逐字节相同已被证明）。拿 mtime 判，所有已结账月都
    永久亮着「报表落后（账本已变动）」——纯误报。

    与 `durables.estimates_digest` 同一条路子：出表时把摘要写在
    `reports/<月>/.prices.digest`，读端点按内容比对。

    口径：
      · 去掉行尾空白；纯空行与 `;` 开头的注释行整行忽略（行内 `; auto`
        尾注是行的一部分，照算——它跟着价格行一起变才对）；
      · 行首是 `YYYY-MM-DD` 且月份 > `month` 的行剔除（日期 ≤ 月末
        ⟺ 年月 ≤ 该月，不必算月末那一天是几号）；
      · 缩进的行情元数据跟随所属报价日期。独立的无日期指令始终计入。
    保留文件里的原始顺序：追加只发生在末尾，剔除未来行后的子序列不动。

    root 缺 prices.bean 时返回 ""（写端点也会写 ""，两侧一致）。
    """
    p = Path(root) / "prices.bean"
    try:
        text = p.read_text(encoding="utf-8")
    except OSError:
        return ""
    kept = []
    future_directive = False
    for raw in text.splitlines():
        line = raw.rstrip()
        s = line.strip()
        if not s or s.startswith(";"):
            continue
        if _METADATA_RE.match(line):
            if not future_directive:
                kept.append(line)
            continue
        m = _PRICE_DATE_RE.match(s)
        future_directive = bool(m and m.group(1) > str(month))
        if not future_directive:
            kept.append(line)
    return hashlib.sha256(
        "\n".join(kept).encode("utf-8")).hexdigest()[:16]
