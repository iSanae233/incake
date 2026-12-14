""
























































































import datetime
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
from fractions import Fraction
from typing import Optional, Union

__all__ = [
    "WEIGHTED_AVERAGE", "FIFO", "METHODS",
    "COST_EXP", "UNIT_COST_EXP",
    "terminates", "exact_decimal",
    "LotError", "OversellError",
    "Acquire", "Dispose", "Correct", "Split",
    "acquire", "dispose", "correct", "split", "run",
]

WEIGHTED_AVERAGE = "weighted_average"
FIFO = "fifo"
METHODS = (WEIGHTED_AVERAGE, FIFO)

# 成本币金额精度（分）与派生单位成本精度（8 位，够加密标的看）
COST_EXP = Decimal("0.01")
UNIT_COST_EXP = Decimal("0.00000001")
# 比例结转的中间精度：远高于任何 cost_exp，除法误差落不到舍入位上
CALC_PREC = 60

ZERO = Decimal("0")


class LotError(Exception):
    """输入不合法（类型、符号、币种、成本法名）。"""


class OversellError(LotError):
    """处置数量超过当时持仓。消息含日期与缺口，属性可供上层定位。"""

    def __init__(self, date, wanted, available):
        self.date = date
        self.wanted = wanted
        self.available = available
        self.shortfall = wanted - available
        super().__init__(
            f"{date.isoformat()} 处置数量超过持仓："
            f"欲处置 {wanted}，可用 {available}，缺口 {self.shortfall}"
        )


# ---------------------------------------------------------------- 事件类型

@dataclass(frozen=True)
class Acquire:
    """带成本基础的取得。seq 缺省时按输入序号排；ref 是调用方的血缘键。"""

    date: datetime.date
    qty: Decimal
    unit_cost: Decimal
    cost_ccy: str
    seq: Optional[int] = None
    ref: Optional[str] = None


@dataclass(frozen=True)
class Dispose:
    """处置。proceeds=None 表示非卖出处置（转出/以币付费），按零对价结转。"""

    date: datetime.date
    qty: Decimal
    proceeds: Optional[Decimal] = None
    proceeds_ccy: Optional[str] = None
    seq: Optional[int] = None
    ref: Optional[str] = None


@dataclass(frozen=True)
class Correct:
    """数量/期初修正：核减数量与成本池，**不产生已实现损益**。

    没有 proceeds 字段——不是「零对价」，是「压根不是一笔处置」。两者在
    数量与成本上走同一条批次消耗，差别只在损益：dispose(proceeds=None)
    记 realized = −结转成本，Correct 记 0。
    """

    date: datetime.date
    qty: Decimal
    seq: Optional[int] = None
    ref: Optional[str] = None


@dataclass(frozen=True)
class Split:
    ""













    date: datetime.date
    numerator: Decimal
    denominator: Decimal
    seq: Optional[int] = None
    ref: Optional[str] = None

    @property
    def ratio_text(self) -> str:
        """人读的比例记法（Yahoo splitRatio 同一形状）："2:1" / "1:3"。"""
        return f"{_plain(self.numerator)}:{_plain(self.denominator)}"


Event = Union[Acquire, Dispose, Correct, Split]


def _plain(v: Decimal) -> str:
    ""





    return str(v.to_integral_value()) if v == v.to_integral_value() else str(v)


def _dec(value, field) -> Decimal:
    """金额/数量转 Decimal。**浮点直接拒收**——本仓库铁律：金额禁浮点。"""
    if isinstance(value, bool) or isinstance(value, float):
        raise LotError(f"{field} 不接受 {type(value).__name__}："
                       f"{value!r}（金额与数量一律 Decimal/str/int）")
    if isinstance(value, Decimal):
        out = value
    elif isinstance(value, int):
        out = Decimal(value)
    elif isinstance(value, str):
        try:
            out = Decimal(value)
        except InvalidOperation:
            raise LotError(f"{field} 不是合法数字：{value!r}") from None
    else:
        raise LotError(f"{field} 类型不支持：{type(value).__name__}")
    if not out.is_finite():
        raise LotError(f"{field} 必须是有限数：{out}")
    return out


def _date(value, field) -> datetime.date:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str):
        try:
            return datetime.date.fromisoformat(value)
        except ValueError:
            raise LotError(f"{field} 不是 YYYY-MM-DD 日期：{value!r}") from None
    raise LotError(f"{field} 类型不支持：{type(value).__name__}")


def _seq(value, field) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise LotError(f"{field} 必须是整数或 None：{value!r}")
    return value


def _ccy(value, field) -> str:
    if not isinstance(value, str) or not value.strip():
        raise LotError(f"{field} 必须是非空币种字符串：{value!r}")
    return value


def acquire(date, qty, unit_cost, cost_ccy, seq=None, ref=None) -> Acquire:
    """构造一笔取得：qty > 0，unit_cost >= 0（空投/零成本转入用 0）。"""
    q = _dec(qty, "acquire.qty")
    if q <= 0:
        raise LotError(f"acquire.qty 必须为正：{q}")
    u = _dec(unit_cost, "acquire.unit_cost")
    if u < 0:
        raise LotError(f"acquire.unit_cost 不可为负：{u}")
    return Acquire(_date(date, "acquire.date"), q, u,
                   _ccy(cost_ccy, "acquire.cost_ccy"),
                   _seq(seq, "acquire.seq"), ref)


def dispose(date, qty, proceeds=None, proceeds_ccy=None, seq=None,
            ref=None) -> Dispose:
    """构造一笔处置：qty > 0；proceeds=None 即非卖出处置（零对价）。

    proceeds_ccy 缺省沿用成本币（本切片成本币单一）。
    """
    q = _dec(qty, "dispose.qty")
    if q <= 0:
        raise LotError(f"dispose.qty 必须为正：{q}")
    p = None if proceeds is None else _dec(proceeds, "dispose.proceeds")
    ccy = None if proceeds_ccy is None else _ccy(proceeds_ccy,
                                                 "dispose.proceeds_ccy")
    return Dispose(_date(date, "dispose.date"), q, p, ccy,
                   _seq(seq, "dispose.seq"), ref)


def correct(date, qty, seq=None, ref=None) -> Correct:
    """构造一笔数量修正：qty > 0（核减的绝对数量），无对价、不记损益。"""
    q = _dec(qty, "correct.qty")
    if q <= 0:
        raise LotError(f"correct.qty 必须为正：{q}")
    return Correct(_date(date, "correct.date"), q,
                   _seq(seq, "correct.seq"), ref)


def split(date, numerator, denominator, seq=None, ref=None) -> Split:
    """构造一笔拆股/并股：numerator > 0、denominator > 0。

    比 = numerator ÷ denominator 即数量乘数，与 Yahoo `splitRatio` 同向
    （"2:1" 拆股 → numerator=2, denominator=1 → 数量翻倍；"1:3" 并股 →
    numerator=1, denominator=3 → 数量三分之一）。

    **比 == 1 直接拒收**：那不是一次公司行动，是一条噪音——真要写进事件流
    只会在批次表上留下一次无意义的重整记录，把「拆过股」这个事实污染掉。
    """
    n = _dec(numerator, "split.numerator")
    d = _dec(denominator, "split.denominator")
    if n <= 0 or d <= 0:
        raise LotError(f"split 的比例两端必须为正：{n}:{d}")
    if n == d:
        raise LotError(f"split 比例为 1（{n}:{d}）不是公司行动，拒收")




    frac = Fraction(n) / Fraction(d)
    return Split(_date(date, "split.date"),
                 Decimal(frac.numerator), Decimal(frac.denominator),
                 _seq(seq, "split.seq"), ref)


# ---------------------------------------------------------------- 引擎

def terminates(frac: Fraction) -> bool:
    ""








    den = frac.denominator
    for p in (2, 5):
        while den % p == 0:
            den //= p
    return den == 1


def exact_decimal(frac: Fraction) -> Decimal:
    """分母只含 2/5 因子的既约分数 → **精确**的 Decimal（不经上下文舍入）。

    `terminates(frac)` 为真是前提，否则抛 `LotError`。整数运算做完再一次
    scaleb，全程没有一次除法、也就没有一次舍入——Decimal 的算术上下文
    （缺省 prec=28）完全不参与，故结果与调用处的上下文无关。
    """
    num, den = frac.numerator, frac.denominator
    k2 = k5 = 0
    d = den
    while d % 2 == 0:
        d //= 2
        k2 += 1
    while d % 5 == 0:
        d //= 5
        k5 += 1
    if d != 1:
        raise LotError(f"{frac} 无法精确表示为十进制小数")
    k = max(k2, k5)
    return Decimal(num * 10 ** k // den).scaleb(-k)


def _q(value: Decimal, exp: Decimal) -> Decimal:
    return value.quantize(exp, rounding=ROUND_HALF_UP)


def _prorate(total: Decimal, part: Decimal, whole: Decimal,
             exp: Decimal) -> Decimal:
    """按数量比例结转成本：quantize(total × part ÷ whole)，HALF_UP。"""
    with localcontext() as ctx:
        ctx.prec = CALC_PREC
        return _q(total * part / whole, exp)


def _order(events):
    """(日期, seq) 稳定排序；seq 缺省 = 输入序号，故同日同序按输入顺序。

    同日的取得与处置谁先谁后由调用方用 seq（或输入顺序）决定——引擎不
    替你重排，「同日先买后卖」写反了就是超卖，这正是应有的行为。
    """
    tagged = list(enumerate(events))
    return [ev for _, ev in sorted(
        tagged, key=lambda t: (t[1].date, t[0] if t[1].seq is None
                               else t[1].seq))]


def _validate(events, cost_exp, unit_cost_exp, qty_exp):
    for exp, name in ((cost_exp, "cost_exp"),
                      (unit_cost_exp, "unit_cost_exp")):
        if not isinstance(exp, Decimal) or not exp.is_finite() or exp <= 0:
            raise LotError(f"{name} 必须是正的 Decimal 量化步长：{exp!r}")
    if qty_exp is not None:
        if not isinstance(qty_exp, Decimal) or not qty_exp.is_finite() \
                or qty_exp <= 0:
            raise LotError(f"qty_exp 必须是正的 Decimal 量化步长：{qty_exp!r}")
    ccy = None
    for ev in events:
        if not isinstance(ev, (Acquire, Dispose, Correct, Split)):
            raise LotError(f"事件必须由 acquire()/dispose()/correct()/split() "
                           f"构造：{type(ev).__name__}")
        if isinstance(ev, Acquire):
            if ccy is None:
                ccy = ev.cost_ccy
            elif ev.cost_ccy != ccy:
                raise LotError(f"{ev.date.isoformat()} 成本币种不一致："
                               f"{ev.cost_ccy} ≠ {ccy}（跨币种成本不在本切片）")
    for ev in events:
        if isinstance(ev, Dispose) and ev.proceeds is not None \
                and ev.proceeds_ccy is not None:
            if ccy is None:
                ccy = ev.proceeds_ccy
            elif ev.proceeds_ccy != ccy:
                raise LotError(f"{ev.date.isoformat()} 对价币种 "
                               f"{ev.proceeds_ccy} 与成本币 {ccy} 不一致"
                               f"（跨币种损益不在本切片）")
    return ccy


def run(events, method=WEIGHTED_AVERAGE, *, cost_exp=COST_EXP,
        unit_cost_exp=UNIT_COST_EXP, qty_exp=None) -> dict:
    """跑一个标的的批次辅助账。

    events: acquire()/dispose()/correct() 构造的事件（顺序随意，引擎按
        (日期, seq) 排）
    method: "weighted_average" | "fifo"
    cost_exp / unit_cost_exp / qty_exp: 量化步长（qty_exp=None 即数量不舍入）

    返回 dict：
      method, cost_ccy
      lots        [{date, qty, unit_cost, cost}]  期末批次表（加权平均下单池）
      disposals   [{date, qty, cost_basis, proceeds, realized, ref}]  逐笔处置
      corrections [{date, qty, cost_basis, ref}]  逐笔数量/期初修正（无损益）
      splits      [{date, numerator, denominator, ratio_text, qty_before,
                    qty_after, qty_delta, qty_rounding, ref}]  逐次公司行动
      ending_qty / ending_cost / realized_pnl
      acquired_qty / acquired_cost / disposed_qty / disposed_cost /
      corrected_qty / corrected_cost / split_qty_delta  （守恒对账用）

    守恒（任何事件序列都成立，测试逐条守）：
      acquired_qty  − disposed_qty  − corrected_qty
                                    + split_qty_delta == ending_qty
      acquired_cost − disposed_cost − corrected_cost  == ending_cost
      realized_pnl  只由 disposals 贡献，corrections 与 splits 恒零影响

    数量守恒式比成本守恒式多一项 `split_qty_delta`，成本守恒式**一字不动**
    ——这正是拆股的会计实质在守恒等式上的投影：数量变了，钱没变。
    """
    if method not in METHODS:
        raise LotError(f"未知成本法：{method!r}（可选 {list(METHODS)}）")
    events = list(events)
    cost_ccy = _validate(events, cost_exp, unit_cost_exp, qty_exp)

    lots = []       # 存活批次（FIFO 序）：{date, qty, cost}
    disposals = []
    corrections = []
    splits = []
    acquired_qty = acquired_cost = ZERO
    disposed_qty = disposed_cost = realized_pnl = ZERO
    corrected_qty = corrected_cost = ZERO
    split_qty_delta = ZERO

    for ev in _order(events):
        if isinstance(ev, Split):
            # 拆股：全部存活批次逐个按比重整数量，**成本一分不动**。
            # 空持仓（一股都没有）时是无操作——照样如实记一条，
            # 「那天确实拆了股」是事实，与当时是否持有无关。
            before = sum((lot["qty"] for lot in lots), ZERO)
            rounding = ZERO
            for lot in lots:





                frac = (Fraction(lot["qty"]) * Fraction(ev.numerator)
                        / Fraction(ev.denominator))
                if terminates(frac):
                    exact = exact_decimal(frac)
                else:
                    with localcontext() as ctx:
                        ctx.prec = CALC_PREC
                        exact = lot["qty"] * ev.numerator / ev.denominator
                new = exact if qty_exp is None else _q(exact, qty_exp)
                if new <= 0:
                    # 并股把一个批次量化到零股：现实里这是「碎股折现」
                    # （cash in lieu），有一笔现金对价和一笔已实现损益，
                    # 本引擎无从得知那笔现金是多少。留着 qty=0 而 cost>0
                    # 的批次会让派生单位成本除零、也会让成本守恒式说谎，
                    # 所以**报错**：这一笔必须由人按券商通知单另行记账。
                    raise LotError(
                        f"{ev.date.isoformat()} {ev.ratio_text} 并股把批次"
                        f"（{lot['date'].isoformat()} 持 {lot['qty']}、成本 "
                        f"{lot['cost']}）在 qty_exp={qty_exp} 精度下整到 "
                        f"{new} 股：这是碎股折现（cash in lieu），对价与"
                        f"已实现损益须按券商通知单单独记一笔，本引擎不猜")
                rounding += exact - new
                lot["qty"] = new
            after = sum((lot["qty"] for lot in lots), ZERO)
            splits.append({
                "date": ev.date,
                "numerator": ev.numerator,
                "denominator": ev.denominator,
                "ratio_text": ev.ratio_text,
                "qty_before": before,
                "qty_after": after,
                "qty_delta": after - before,
                "qty_rounding": rounding,
                "ref": ev.ref,
            })
            split_qty_delta += after - before
            continue

        qty = ev.qty if qty_exp is None else _q(ev.qty, qty_exp)
        if qty <= 0:
            raise LotError(f"{ev.date.isoformat()} 数量在 qty_exp={qty_exp} "
                           f"精度下取整为 {qty}，无法处理")

        if isinstance(ev, Acquire):
            cost = _q(qty * ev.unit_cost, cost_exp)
            acquired_qty += qty
            acquired_cost += cost
            if method == FIFO or not lots:
                lots.append({"date": ev.date, "qty": qty, "cost": cost})
            else:  # 加权平均：坍缩进单池，池的日期取最近一次取得日
                pool = lots[0]
                pool["qty"] += qty
                pool["cost"] += cost
                pool["date"] = ev.date
            continue

        held = sum((lot["qty"] for lot in lots), ZERO)
        if qty > held:
            raise OversellError(ev.date, qty, held)

        need = qty
        basis = ZERO
        while need > 0:
            lot = lots[0]
            if lot["qty"] <= need:
                # 整批消耗：吃掉剩余成本全额，绝不重算（残差不留在账上）
                take_qty, take_cost = lot["qty"], lot["cost"]
                lots.pop(0)
            else:
                take_qty = need
                take_cost = _prorate(lot["cost"], need, lot["qty"], cost_exp)
                lot["qty"] -= take_qty
                lot["cost"] -= take_cost
            need -= take_qty
            basis += take_cost

        if isinstance(ev, Correct):
            # 修正：数量与成本池已按当时均价核减完毕（上面那段与处置共用），
            # 到此为止——**不碰 realized_pnl**。核减掉的成本在账本上的对手方
            # 是期初权益（Equity:Opening-Balances），不是损益科目。
            corrections.append({"date": ev.date, "qty": qty,
                                "cost_basis": basis, "ref": ev.ref})
            corrected_qty += qty
            corrected_cost += basis
            continue

        proceeds = None if ev.proceeds is None else _q(ev.proceeds, cost_exp)
        realized = (proceeds if proceeds is not None else ZERO) - basis
        disposals.append({"date": ev.date, "qty": qty, "cost_basis": basis,
                          "proceeds": proceeds, "realized": realized,
                          "ref": ev.ref})
        disposed_qty += qty
        disposed_cost += basis
        realized_pnl += realized

    out_lots = [{"date": lot["date"], "qty": lot["qty"],
                 "unit_cost": _prorate(lot["cost"], Decimal(1), lot["qty"],
                                       unit_cost_exp),
                 "cost": lot["cost"]} for lot in lots]
    return {
        "method": method,
        "cost_ccy": cost_ccy,
        "lots": out_lots,
        "disposals": disposals,
        "corrections": corrections,
        "splits": splits,
        "ending_qty": sum((lot["qty"] for lot in lots), ZERO),
        "ending_cost": sum((lot["cost"] for lot in lots), ZERO),
        "realized_pnl": realized_pnl,
        "acquired_qty": acquired_qty,
        "acquired_cost": acquired_cost,
        "disposed_qty": disposed_qty,
        "disposed_cost": disposed_cost,
        "corrected_qty": corrected_qty,
        "corrected_cost": corrected_cost,
        "split_qty_delta": split_qty_delta,
    }
