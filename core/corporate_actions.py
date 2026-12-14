""









































































from decimal import Decimal, localcontext
from fractions import Fraction

from core.lots import exact_decimal, terminates

__all__ = [
    "SPLIT_META_KEY", "SPLIT_ACTION", "RATIO_META_KEY", "SOURCE_META_KEY",
    "CALC_PREC", "CorporateActionError",
    "Split", "split_event", "ratio_of", "combined_ratio",
    "splits_between", "splits_in_period", "split_entry", "split_entries",
]

#: 语义标记：分录级 metadata 的键与值。`core/invest_view.py` 认的就是这一对，
#: 两边各写一份字面量就是两份口径，故收在这里（同 core/blocks.AUTO_MARK_IN）。
SPLIT_META_KEY = "corporate_action"
SPLIT_ACTION = "split"
RATIO_META_KEY = "split_ratio"
SOURCE_META_KEY = "split_source"

#: 比例运算的中间精度（同 core/lots.CALC_PREC 的用意：除法中间精度远高于
#: 任何落盘精度，舍入只在最后一步发生一次）
CALC_PREC = 60

ZERO = Decimal("0")
ONE = Decimal("1")


class CorporateActionError(Exception):
    """输入不合法（比例非正、批次为空、币种缺失…）。"""


# ── 事件规范化 ──────────────────────────────────────────────────

class Split:
    """一次拆股/并股：标的 + 生效日 + numerator:denominator。

    数量乘数 = numerator ÷ denominator，与 Yahoo `splitRatio` 同向：
    "2:1" 拆股 → 2/1 = 2（股数翻倍）；"1:3" 并股 → 1/3（股数三分之一）。

    刻意不是 dataclass：`numerator`/`denominator` 要在 `__init__` 里过
    「禁浮点 + 必须为正 + 比不为 1」三道校验，用 dataclass 还得再写
    `__post_init__`，不如直接写清楚。
    """

    __slots__ = ("symbol", "date", "numerator", "denominator", "source")

    def __init__(self, symbol, date, numerator, denominator, source=None):
        self.symbol = _text(symbol, "symbol")
        self.date = _date(date)
        n = _positive(numerator, "numerator")
        d = _positive(denominator, "denominator")



        frac = Fraction(n) / Fraction(d)
        self.numerator = Decimal(frac.numerator)
        self.denominator = Decimal(frac.denominator)
        if self.numerator == self.denominator:
            raise CorporateActionError(
                f"{self.symbol} {self.date} 比例为 1（"
                f"{self.numerator}:{self.denominator}）不是公司行动，拒收")
        self.source = source

    @property
    def ratio(self) -> Decimal:
        """数量乘数（精确分数在 prec=60 下求值；比例语义仍在两个整数上）。"""
        with localcontext() as ctx:
            ctx.prec = CALC_PREC
            return self.numerator / self.denominator

    @property
    def ratio_text(self) -> str:
        """人读记法 "2:1" / "1:3"（Yahoo splitRatio 同形状）。"""
        return f"{_plain(self.numerator)}:{_plain(self.denominator)}"

    @property
    def is_reverse(self) -> bool:
        """并股（股数变少）为真，正拆为假。"""
        return self.numerator < self.denominator

    def as_dict(self) -> dict:
        """可 JSON 化的记录（Decimal → str，date → ISO 串）。"""
        return {"symbol": self.symbol, "date": self.date.isoformat(),
                "numerator": _plain(self.numerator),
                "denominator": _plain(self.denominator),
                "ratio": self.ratio_text, "source": self.source}

    def __repr__(self):
        return (f"Split({self.symbol} {self.date.isoformat()} "
                f"{self.ratio_text})")

    def __eq__(self, other):
        return (isinstance(other, Split)
                and (self.symbol, self.date, self.numerator, self.denominator)
                == (other.symbol, other.date, other.numerator,
                    other.denominator))

    def __hash__(self):
        return hash((self.symbol, self.date, self.numerator, self.denominator))


def split_event(symbol, date, numerator, denominator, source=None) -> Split:
    """构造一次公司行动（`Split` 的函数式入口，与 lots.acquire() 同风格）。"""
    return Split(symbol, date, numerator, denominator, source)


def _text(v, field) -> str:
    if not isinstance(v, str) or not v.strip():
        raise CorporateActionError(f"{field} 必须是非空字符串：{v!r}")
    return v.strip()


def _date(v):
    import datetime
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    if isinstance(v, str):
        try:
            return datetime.date.fromisoformat(v)
        except ValueError:
            raise CorporateActionError(f"不是 YYYY-MM-DD 日期：{v!r}") from None
    raise CorporateActionError(f"日期类型不支持：{type(v).__name__}")


def _positive(v, field) -> Decimal:
    ""






    if isinstance(v, bool) or isinstance(v, float):
        raise CorporateActionError(
            f"{field} 不接受 {type(v).__name__}：{v!r}"
            f"（比例一律 Decimal/str/int；行情源的 float 在取价层转）")
    if isinstance(v, Decimal):
        out = v
    elif isinstance(v, int):
        out = Decimal(v)
    elif isinstance(v, str):
        try:
            out = Decimal(v)
        except Exception:
            raise CorporateActionError(f"{field} 不是合法数字：{v!r}") from None
    else:
        raise CorporateActionError(f"{field} 类型不支持：{type(v).__name__}")
    if not out.is_finite() or out <= 0:
        raise CorporateActionError(f"{field} 必须是有限正数：{out}")
    return out


def _plain(v: Decimal) -> str:
    ""
    return str(v.to_integral_value()) if v == v.to_integral_value() else str(v)


# ── 窗口判据（熔断与哨兵共用）────────────────────────────────────

def ratio_of(numerator, denominator) -> Decimal:
    """比 = numerator ÷ denominator（prec=60）。裸数字入口，供不想造
    `Split` 对象的调用方（如只有一对整数的测试与哨兵）。"""
    n, d = _positive(numerator, "numerator"), _positive(denominator,
                                                        "denominator")
    with localcontext() as ctx:
        ctx.prec = CALC_PREC
        return n / d


def combined_ratio(splits) -> Decimal:
    """一串公司行动的**净比例**（连乘）。空序列 → 1。

    一个窗口内拆两次不是假设：2:1 之后再 3:1，净比 6。熔断与哨兵都要这个
    净数，各自写一遍 for 循环就是两份口径（其中一份早晚忘了乘）。
    """
    with localcontext() as ctx:
        ctx.prec = CALC_PREC
        out = ONE
        for s in splits:
            out *= s.ratio if isinstance(s, Split) else ratio_of(
                s["numerator"], s["denominator"])
        return out


def splits_between(splits, after, upto):
    ""










    after = None if after is None else _date(after)
    upto = _date(upto)
    out = [s for s in splits
           if s.date <= upto and (after is None or s.date > after)]
    return sorted(out, key=lambda s: (s.date, s.symbol))


def splits_in_period(splits, start, end):
    """`start` 至 `end` **两端都含**的公司行动（升序）。

    服务数量守恒哨兵：结单的「期初」是期间第一天开盘的数量，「期末」是
    最后一天收盘的数量，故期间内任何一天生效的拆股都作用在期初数量上，
    两端都要含（与 `splits_between` 的左开右闭是两种不同的问题，所以是
    两个函数而不是一个带开关的函数）。
    """
    start, end = _date(start), _date(end)
    return sorted([s for s in splits if start <= s.date <= end],
                  key=lambda s: (s.date, s.symbol))


# ── 分录产出 ────────────────────────────────────────────────────

def _cost_spec(new_qty_frac, total_frac, ccy):
    """新批次的成本记法。见模块文档串「单位成本的两种写法」。

    入参是**精确分数**（不是 Decimal）：除得尽与否是分数的性质，先转
    Decimal 就已经把答案舍掉了。

    返回 (记法文本, 是否除得尽)。除得尽 → `{新单价 币}`；除不尽 →
    `{{总成本 币}}`（把必须守住的总额钉死，每股成本交给 beancount 派生）。
    """
    unit = total_frac / new_qty_frac
    if terminates(unit):
        return f"{{{_num(exact_decimal(unit))} {ccy}}}", True
    return f"{{{{{_num(exact_decimal(total_frac))} {ccy}}}}}", False


def _num(v: Decimal) -> str:
    ""









    s = format(v, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def split_entry(account, symbol, on, numerator, denominator, lots, ccy,
                source=None, narration=None, payee=None, flag="*"):
    """一个标的的一次拆股 → beancount 分录文本（**机器产出，杜绝手抄**）。

    account   持仓科目全名（如 `Assets:Invest:ZA:MNST`）
    symbol    商品代码（= 数量的单位）
    on        生效日（拆股事件日期）
    numerator / denominator   比例两端（数量乘数 = n ÷ d）
    lots      拆股**前**该科目的存活批次，升序：
              `[{"date": <date|str>, "qty": Decimal, "unit_cost": Decimal}]`
              ——形状与 `core/lots.run()` 输出的 `lots` 一致，调用方可以
              直接把引擎结果喂进来，不必再翻译一遍。
    ccy       成本币（批次成本的计价币，如 "USD"）
    source    出处（写进 `split_source` metadata，如 "yahoo"）

    返回文本以换行结尾；`lots` 为空（当时一股都没有）→ 返回空串
    （没有批次可重整，就不该产出一笔什么都不动的分录）。
    """
    ev = Split(symbol, on, numerator, denominator, source)
    ccy = _text(ccy, "ccy")
    account = _text(account, "account")
    rows = list(lots or [])
    if not rows:
        return ""

    lines = []
    title = narration or (
        f"{ev.symbol} {ev.ratio_text} "
        f"{'并股' if ev.is_reverse else '拆股'}"
        f"（程序化公司行动：数量与单位成本机械重整，市值与总成本不变）")
    head = f"{ev.date.isoformat()} {flag}"
    if payee:
        head += f' "{payee}"'
    lines.append(f'{head} "{title}"')
    lines.append(f'  {SPLIT_META_KEY}: "{SPLIT_ACTION}"')
    lines.append(f'  {RATIO_META_KEY}: "{ev.ratio_text}"')
    if ev.source:
        lines.append(f'  {SOURCE_META_KEY}: "{ev.source}"')

    inexact = []
    for row in rows:
        old_qty = _positive(row["qty"], "lots[].qty")
        old_unit = _positive(row["unit_cost"], "lots[].unit_cost")
        lot_date = _date(row["date"])
        # 全程精确分数：数量与成本的「除得尽吗」都是数论问题，先转 Decimal
        # 就已经把答案舍掉了（见 `_terminates` 的文档串）
        f_new_qty = (Fraction(old_qty) * Fraction(ev.numerator)
                     / Fraction(ev.denominator))
        f_total = Fraction(old_qty) * Fraction(old_unit)
        if not terminates(f_new_qty):
            raise CorporateActionError(
                f"{ev.symbol} {ev.ratio_text} 把批次（{lot_date} 持 {old_qty}）"
                f"整成 {f_new_qty.numerator}/{f_new_qty.denominator} 股，"
                f"不是有限小数——这是**碎股**：现实里券商按碎股折现"
                f"（cash in lieu）给一笔现金，那笔现金有对价、有已实现损益，"
                f"金额只有券商通知单知道。本模块不猜，请按通知单手记一笔"
                f"处置后再跑")
        new_qty = exact_decimal(f_new_qty)
        if new_qty <= 0:
            raise CorporateActionError(
                f"{ev.symbol} {ev.ratio_text} 把批次（{lot_date} 持 {old_qty}）"
                f"整成 {new_qty} 股：同属碎股折现，须按券商通知单单独记账")
        spec, exact = _cost_spec(f_new_qty, f_total, ccy)
        if not exact:
            inexact.append(lot_date)
        # 减仓腿带批次日：STRICT booking 下多批次必须指明消耗哪一批（坑 129）
        lines.append(f"  {account}  {_num(-old_qty)} {ev.symbol} "
                     f"{{{_num(old_unit)} {ccy}, {lot_date.isoformat()}}}")
        lines.append(f"  {account}  {_num(new_qty)} {ev.symbol} {spec}")
    if inexact:
        lines.insert(1, "  ; 每股成本除不尽，按总成本记法落盘（总额钉死，"
                        "每股成本由 beancount 派生）")
    return "\n".join(lines) + "\n"


def split_entries(actions):
    """多笔（多标的/多次）→ 一段文本，按 (日期, 标的) 升序、空行分隔。

    `actions`: `[{account, symbol, on, numerator, denominator, lots, ccy,
    source?, narration?}]`——`split_entry()` 的参数逐条打包。
    """
    rows = sorted(actions, key=lambda a: (_date(a["on"]), a["symbol"]))
    chunks = [t for t in (split_entry(**a) for a in rows) if t]
    return "\n".join(c.rstrip("\n") for c in chunks) + "\n" if chunks else ""
