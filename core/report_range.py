"""区间报表载荷：`GET /api/statements/range` 的唯一实现（F-36 第②件）。

**本模块不是第二个渲染器**（坑 19/36/43 的纪律）。它的输入就是
`scripts/report_json.statements_payload()` 产出的**单月载荷**——已结账月
读归档里那一份（as-issued 定稿数，本来也是同一个函数落的盘），进行中月
现算一份。本模块只做两件纯搬运的事：

1. **对齐**：把 N 个月的载荷按行项目对齐成「一行 × 多月列」的骨架。
   不对齐的话前端要自己按 label 配对——那是前端在做口径归并，一旦某月
   多出一个行项目，两张表就会错位而且不报错。
2. **累计列**：按行的性质算区间合计（见下），不是把所有数字一律相加。

三张表的累计口径（写进契约，不是实现细节）：

- **利润表**：全部行项目 = 各月相加。收入费用是期间流量，可加。
- **现金流量表**：流量行/净变动/汇率影响 = 各月相加；**期初取区间首月、
  期末取区间末月**（`core.report_model.CF_ROW_KIND` 分类）。把期初余额
  也相加得到的是「三个月的期初之和」，没有会计意义；分开取之后
  「区间期初 + Σ净变动 + Σ汇率影响 = 区间期末」这条勾稽自然成立。
- **资产负债表**：累计列 **null**，契约标「不适用」。它是时点表，各月列
  就是该月**期末**；把两个月末的资产加起来不是任何一个数。

**逐月列的口径与单月接口逐字一致**：已结账月 = 那一版归档的定稿数
（`archives/<月>/<最新 vN>/outputs/statements.json`，与
`/api/statements?asof=vN` 读的是同一个文件），进行中月 = 现行为
（与不带 asof 的 `/api/statements` 同）。每月列都带 `closed` 与 `source`，
前端不必自己判断哪一列是定稿的。

**金额不走浮点**：载荷里的数是 `report_json.num()` round 到 2 位的 float，
累计时先 `Decimal(str(v))` 再相加、再 round——直接 `sum(float)` 在 24 列
上会攒出分位误差，而这类误差正好落在「检验行不归零」的位置上。
"""

import re
from decimal import Decimal

from core import report_model as rm
from core.statement_payloads import NoMonth, statements_payload
from core.number_codec import num

MONTH_RE = re.compile(r"(?!0000)[0-9]{4}-(0[1-9]|1[0-2])")

# 区间上限（个月）。与 `scripts/report_export.py:MAX_MONTHS` 是同一个数，
# 那边 import 本模块的常量以免两处漂移。
MAX_MONTHS = 24

BS_TOTAL_NOTE = ("资产负债表是时点表：各月列为该月期末余额，区间累计不适用"
                 "（累计列一律 null）")


class RangeError(ValueError):
    """区间请求形状不合法。`field` ∈ from / to。"""

    def __init__(self, msg, field=None, status=400):
        super().__init__(msg)
        self.field = field
        self.status = status


# ── 期间 ────────────────────────────────────────────────────────

def month_seq(start, end):
    """[start..end] 逐月（含两端）。调用方保证 start <= end。"""
    y, m = int(start[:4]), int(start[5:7])
    out = []
    while True:
        cur = f"{y:04d}-{m:02d}"
        out.append(cur)
        if cur == end:
            return out
        m += 1
        if m == 13:
            y, m = y + 1, 1


def parse_span(frm, to):
    """校验 from/to 并返回月份序列。格式/次序/上限三种错都是 400。"""
    for key, val in (("from", frm), ("to", to)):
        if not val or not MONTH_RE.fullmatch(str(val)):
            raise RangeError(f"{key} 格式应为 YYYY-MM：{val!r}", field=key)
    if frm > to:
        raise RangeError(f"区间起点晚于终点：{frm} → {to}", field="from")
    months = month_seq(frm, to)
    if len(months) > MAX_MONTHS:
        raise RangeError(
            f"区间最多 {MAX_MONTHS} 个月，本次 {len(months)} 个月"
            f"（{frm} → {to}）", field="to")
    return months


# ── 取数：逐月载荷 ──────────────────────────────────────────────

def month_payload(root, month, live, *, files):
    """该月的单月载荷 + 来源标记。

    `live(month)` 是「现算一份」的钩子（webapp 传一个闭好缓存/币种表/附注
    钩子的 lambda）——本模块不读政策、不碰缓存，与 report_json 同一条
    「一切外部输入从参数进来」的纪律。

    已结账月优先读归档：那才是定稿数。归档缺失（本功能之前手工结的月、
    或归档目录被搬走）时退回现算，并如实报 `source="live"`——不假装。
    """
    name = files.formal_archive(root, month, None)
    if name:
        arc = files.archive_payload(root, month, name)
        if arc is not None:
            return arc["statements"], {"source": "as_issued", "archive": name,
                                       "created_at": arc["created_at"]}
    return live(month), {"source": "live", "archive": None, "created_at": None}


# ── 对齐与累计 ──────────────────────────────────────────────────

def _dec(v):
    """载荷里的 2 位小数 float → Decimal（禁浮点累加，见模块文档串）。"""
    return Decimal(str(v or 0))


def _add_ccy(acc, d):
    for c, v in (d or {}).items():
        acc[c] = acc.get(c, Decimal("0")) + _dec(v)
    return acc


def _ccy_out(acc):
    return {c: num(v) for c, v in acc.items() if v}


def _amount_cells(per_month, months, additive):
    """一行的「多月列 + 累计列」。

    `per_month`: {月: {"ccy": {...}, "cny": float}}（缺的月自动补零列——
    某月没有这个行项目时列里显示 0 而不是空洞，前端零判空）。
    `additive` 为假时累计列是 null。
    """
    cells = {}
    acc_ccy, acc_cny = {}, Decimal("0")
    for m in months:
        v = per_month.get(m) or {"ccy": {}, "cny": 0.0}
        cells[m] = {"ccy": dict(v.get("ccy") or {}), "cny": num(v.get("cny", 0))}
        if additive:
            _add_ccy(acc_ccy, v.get("ccy"))
            acc_cny += _dec(v.get("cny"))
    total = ({"ccy": _ccy_out(acc_ccy), "cny": num(acc_cny)}
             if additive else None)
    return {"months": cells, "total": total}


def _scalar_cells(per_month, months, additive):
    """只有 CNY 一个数的行（权益合计、检验行、利润表合计…）。"""
    cells, acc = {}, Decimal("0")
    for m in months:
        v = per_month.get(m, 0)
        cells[m] = num(v)
        if additive:
            acc += _dec(v)
    return {"months": cells, "total": num(acc) if additive else None}


def _ordered(keys_by_month, months):
    """跨月合并出一份**保序**的键清单：按月份先后取首次出现的顺序。

    各月的组/行顺序都来自 `core/report_model.py` 的固定表序，所以「首次
    出现序」与那份表序一致；某月多出一个行项目时它会插在它在那个月里的
    相对位置上，不会跑到末尾去。
    """
    out, seen = [], set()
    for m in months:
        for k in keys_by_month.get(m, ()):
            if k not in seen:
                seen.add(k)
                out.append(k)
    return out


def _merge_section(payloads, months, key, additive):
    """三大表里「组 → 行」两层结构（资产负债表的 assets/liabs）的对齐。"""
    groups_by_month = {m: [g["group"] for g in payloads[m]["bs"][key]]
                       for m in months}
    out = []
    for gname in _ordered(groups_by_month, months):
        rows_by_month, sub = {}, {}
        cells_by_row = {}
        for m in months:
            g = next((x for x in payloads[m]["bs"][key]
                      if x["group"] == gname), None)
            if g is None:
                rows_by_month[m] = []
                continue
            rows_by_month[m] = [r["label"] for r in g["rows"]]
            for r in g["rows"]:
                cells_by_row.setdefault(r["label"], {})[m] = r
            sub[m] = {"ccy": g["sub_ccy"], "cny": g["sub_cny"]}
        rows = [{"label": lb,
                 **_amount_cells(cells_by_row.get(lb, {}), months, additive)}
                for lb in _ordered(rows_by_month, months)]
        out.append({"group": gname, "rows": rows,
                    "sub": _amount_cells(sub, months, additive)})
    return out


def _merge_is(payloads, months, key):
    """利润表「组 → 明细」两层（组本身有金额，与资产负债表的小计不同）。"""
    groups_by_month = {m: [g["group"] for g in payloads[m]["is"][key]]
                       for m in months}
    out = []
    for gname in _ordered(groups_by_month, months):
        gcells, det_by_month, cells_by_row = {}, {}, {}
        for m in months:
            g = next((x for x in payloads[m]["is"][key]
                      if x["group"] == gname), None)
            if g is None:
                det_by_month[m] = []
                continue
            gcells[m] = {"ccy": g["ccy"], "cny": g["cny"]}
            det_by_month[m] = [r["label"] for r in g["detail"]]
            for r in g["detail"]:
                cells_by_row.setdefault(r["label"], {})[m] = r
        detail = [{"label": lb,
                   **_amount_cells(cells_by_row.get(lb, {}), months, True)}
                  for lb in _ordered(det_by_month, months)]
        out.append({"group": gname, **_amount_cells(gcells, months, True),
                    "detail": detail})
    return out


def _merge_cf(payloads, months):
    """现金流量表：逐行按 `CF_ROW_KIND` 决定累计口径（见模块文档串）。"""
    labels_by_month = {m: [r["label"] for r in payloads[m]["cf"]]
                       for m in months}
    rows = []
    for lb in _ordered(labels_by_month, months):
        kind = rm.CF_ROW_KIND.get(lb)
        per = {}
        for m in months:
            r = next((x for x in payloads[m]["cf"] if x["label"] == lb), None)
            if r is not None:
                per[m] = r
        cells = _amount_cells(per, months, kind in rm.CF_ADDITIVE)
        if kind in rm.CF_FIRST or kind in rm.CF_LAST:
            pick = months[0] if kind in rm.CF_FIRST else months[-1]
            cells["total"] = dict(cells["months"][pick])
        elif kind is None:
            # 认不出来的行（`cashflow()` 将来加了新行而这里没跟上）：
            # 累计列给 null 而不是瞎加——宁可少一个数，不给一个错的数。
            cells["total"] = None
        rows.append({"label": lb, "kind": kind or "unknown", **cells})
    return rows


# ── 载荷 ────────────────────────────────────────────────────────

def range_payload(root, months, live, month_meta, *, files):
    """区间载荷。`month_meta(month, payload, src)` 由调用方给出每月的元信息。

    `months` 已由 `parse_span()` 校验并由调用方筛掉「没有数据的月」。
    """
    payloads, metas = {}, []
    for m in months:
        doc, src = month_payload(root, m, live, files=files)
        payloads[m] = doc
        metas.append(month_meta(m, doc, src))

    bases = {doc.get("functional_currency", "CNY") for doc in payloads.values()}
    if len(bases) != 1:
        raise RangeError("所选月份的记账本位币不同，无法合计。")
    base = bases.pop()
    bs = {
        "assets": _merge_section(payloads, months, "assets", False),
        "liabs": _merge_section(payloads, months, "liabs", False),
        "a_total": _amount_cells(
            {m: {"ccy": payloads[m]["bs"]["a_ccy"],
                 "cny": payloads[m]["bs"]["a_cny"]} for m in months},
            months, False),
        "l_total": _amount_cells(
            {m: {"ccy": payloads[m]["bs"]["l_ccy"],
                 "cny": payloads[m]["bs"]["l_cny"]} for m in months},
            months, False),
        "equity": {
            "opening": _amount_cells(
                {m: {"ccy": payloads[m]["bs"]["eq_ccy"],
                     "cny": payloads[m]["bs"]["fixed"]} for m in months},
                months, False),
            "pnl": _amount_cells(
                {m: {"ccy": payloads[m]["bs"]["pnl_ccy"],
                     "cny": payloads[m]["bs"]["pnl_cny"]} for m in months},
                months, False),
            "total": _scalar_cells(
                {m: payloads[m]["bs"]["eq_total"] for m in months},
                months, False),
        },
        "check": _scalar_cells(
            {m: payloads[m]["bs"]["check"] for m in months}, months, False),
        "total_note": BS_TOTAL_NOTE,
    }
    isd = {
        "inc": _merge_is(payloads, months, "inc"),
        "exp": _merge_is(payloads, months, "exp"),
        "inc_total": _scalar_cells(
            {m: payloads[m]["is"]["inc_total"] for m in months}, months, True),
        "exp_total": _scalar_cells(
            {m: payloads[m]["is"]["exp_total"] for m in months}, months, True),
        "net": _scalar_cells(
            {m: payloads[m]["is"]["net"] for m in months}, months, True),
    }
    return {
        "from": months[0], "to": months[-1],
        **({"functional_currency": base} if base != "CNY" else {}),
        "months": metas,
        "bs": bs,
        "is": isd,
        "cf": {"rows": _merge_cf(payloads, months)},
        # 序时账区间 = **逐月分节**，不是合并成一条长流水：凭证号在月内
        # 唯一（`report_model.journal` 按月起号），跨月拼起来会出现重号；
        # 而且用户看序时账本来就是「翻某个月」，合并反而失去边界。
        "journal": {"months": [{"m": m, "rows": payloads[m]["journal"]}
                               for m in months]},
        "rates": {m: payloads[m]["rates"] for m in months},
        "rates_open": {m: payloads[m]["rates_open"] for m in months},
    }


def live_payload_fn(entries, **kw):
    """`month_payload` 的 live 钩子：现算一个月的 statements 载荷。

    月份不可用时 `statements_payload` 抛 `NoMonth`——调用方已按
    `months_available` 筛过，走到这里还抛就是真出了岔子，原样上抛。
    """
    def live(month):
        return statements_payload(entries, month, **kw)
    return live


__all__ = ["MAX_MONTHS", "NoMonth", "RangeError", "month_seq", "parse_span",
           "range_payload", "live_payload_fn", "BS_TOTAL_NOTE"]
