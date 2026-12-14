"""Effective policy and depreciation calculations over explicit ledger facts."""
import calendar
import datetime
import hashlib
import json
from decimal import Decimal


def set_dotted(d, dotted, value):
    cur = d
    parts = dotted.split(".")
    for p in parts[:-1]:
        cur = cur.setdefault(p, {})
    cur[parts[-1]] = value


def initial_policy(document, start_month, settings):
    """Apply explicitly validated initialization choices to the loaded policy."""
    from copy import deepcopy

    result = deepcopy(document)
    first = datetime.date.fromisoformat(start_month + "-01")
    previous = (first - datetime.timedelta(days=1)).isoformat()[:7]
    set_dotted(result, "fx.base_month", previous)
    set_dotted(result, "fx.first_month", start_month)
    set_dotted(result, "fair_value.first_month", start_month)
    set_dotted(result, "fixed_assets.treatment", settings["fixed_assets_treatment"])
    current = (result.get("fixed_assets") or {}).get("capitalize_min", {})
    if not isinstance(current, dict):
        thresholds = {currency: current for currency in currencies(result)} if current is not None else {}
        set_dotted(result, "fixed_assets.capitalize_min", thresholds)
    if settings["capitalize_min"]:
        set_dotted(result, "fixed_assets.capitalize_min." + functional_currency(result), settings["capitalize_min"])
    set_dotted(result, "crypto.measurement", settings["crypto_measurement"])
    return result


def effective(month, pol, changes):
    ""





    ch = changes
    import copy

    base = copy.deepcopy((ch["genesis"] or {}).get("body")
                         or {k: v for k, v in pol.items()
                             if k not in ("locked", "profile", "version")})
    for am in ch["amendments"]:
        if str(am.get("effective_from", "")) > str(month):
            break                      # amendments 已按生效月排序
        for dotted, v in (am.get("set") or {}).items():
            set_dotted(base, dotted, v)
    return base


def _month_add(year, month, k):
    m = month - 1 + k
    return year + m // 12, m % 12 + 1


def _month_end(year, month):
    return datetime.date(year, month, calendar.monthrange(year, month)[1])


def depreciation_terms(fixed_assets, *, fallback=None, life_months=None, residual_rate=None, method=None):
    """Resolve the base terms and optional per-asset overrides for one period."""
    fallback = fallback or {}
    life = (life_months if life_months is not None
            else fixed_assets.get("life_months", fallback.get("life_months", 36)))
    rate = (residual_rate if residual_rate is not None
            else fixed_assets.get("residual_rate", fallback.get("residual_rate", "0.10")))
    selected = (method if method is not None
                else fixed_assets.get("method", fallback.get("method", "straight_line")))
    return int(life), Decimal(str(rate)), str(selected)


def depreciation_schedule(item, pol, changes) -> dict:
    ""























    p = pol
    fa0 = p.get("fixed_assets", {}) or {}
    rounding = fa0.get("rounding", "ROUND_HALF_UP")
    q = Decimal("0.01")

    cost = Decimal(str(item["cost"]))
    ccy = item.get("currency", p.get("functional_currency", "CNY"))
    bought = item["date"]
    if isinstance(bought, str):
        bought = datetime.date.fromisoformat(bought)

    # 取值次序：政策 effective(month) 默认 → 顶层逐件字段（自始估计，
    # 逐字段覆盖、被覆盖的字段不受政策修订影响）→ estimates 时间线中
    # from ≤ month 的各条按序逐字段覆盖（**逐件的会计估计变更**，
    # 未来适用——生效月由台账 API 硬闸在最后已结账月之后）
    item_life = item.get("life_months")
    item_rate = item.get("residual_rate")
    item_method = item.get("method")
    item_estimates = sorted((item.get("estimates") or []),
                            key=lambda e: str(e.get("from", "")))

    def params_at(month_str):
        eff = (effective(month_str, p, changes).get("fixed_assets", {}) or {}
               if None in (item_life, item_rate, item_method) else {})
        life, rate, method = depreciation_terms(
            eff, fallback=fa0, life_months=item_life, residual_rate=item_rate, method=item_method)
        for e in item_estimates:
            if str(e.get("from", "")) > month_str:
                break
            if e.get("life_months") is not None:
                life = int(e["life_months"])
            if e.get("residual_rate") is not None:
                rate = Decimal(str(e["residual_rate"]))
            if e.get("method"):
                method = str(e["method"])
        return life, rate, method

    offset = 0 if fa0.get("start") == "same_month" else 1

    periods = []
    accumulated = Decimal("0")
    monthly = None         # 当前段的直线月折旧（DDB 转直线后同样用它）
    seg = (None, None, None)
    seg_life, seg_rate, seg_method = seg
    sl_locked = False      # DDB 段内已转直线
    seg_start = 0          # 当前段首期期次（用于回填段首期额）
    segments = []
    k = 1
    guard = 0
    while guard < 1200:                       # 防御：寿命不可能超过 100 年
        guard += 1
        y, m = _month_add(bought.year, bought.month, k - 1 + offset)
        d = _month_end(y, m)
        cur = params_at(f"{y:04d}-{m:02d}")

        if cur != seg:
            # 段界：用当时的账面净值与剩余寿命重算
            seg = cur
            seg_life, seg_rate, seg_method = seg
            sl_locked = False
            seg_start = k
            # 折旧总额直接对「可折旧金额」取整（cost×(1−rate)），**不是**
            # cost 减去取整后的残值——两者在临界值上差一分钱，现有账本用的是前者
            dep_at_rate = (cost * (1 - seg_rate)).quantize(q, rounding)
            depreciable_left = dep_at_rate - accumulated
            remaining = seg_life - (k - 1)
            if remaining <= 0 or depreciable_left <= 0:
                # 新估计下已到期或已提足：补足剩余，不倒挤负数
                if depreciable_left > 0:
                    periods.append((k, d, depreciable_left))
                    accumulated += depreciable_left
                break
            monthly = (depreciable_left / remaining).quantize(q, rounding)
            segments.append({"from_period": k, "from_month": f"{y:04d}-{m:02d}",
                             "life_months": seg_life, "residual_rate": seg_rate,
                             "method": seg_method, "monthly": monthly})

        depreciable_left = (cost * (1 - seg_rate)).quantize(q, rounding) - accumulated
        if depreciable_left <= 0:
            break
        if seg_method == "double_declining" and not sl_locked:
            nbv = cost - accumulated
            ddb = (nbv * 2 / seg_life).quantize(q, rounding)
            remaining = seg_life - (k - 1)
            sl = (depreciable_left / remaining).quantize(q, rounding) \
                if remaining > 0 else depreciable_left
            if ddb <= sl:
                # 递减额跌破直线额：自本期起转直线，此后各期等额
                sl_locked = True
                monthly = sl
                planned = monthly
            else:
                planned = ddb
        else:
            planned = monthly
        last = (k >= seg_life) or (planned >= depreciable_left)
        amt = depreciable_left if last else planned
        periods.append((k, d, amt))
        accumulated += amt
        if k == seg_start and segments:
            # 段首期额回填（DDB 段的首期不是直线额）；界面据此展示各段起点
            segments[-1]["monthly"] = amt
        if last:
            break
        k += 1

    if periods:
        final_life, final_rate, final_method = seg_life, seg_rate, seg_method
    else:
        final_life, final_rate, final_method = params_at(
            f"{bought.year:04d}-{bought.month:02d}")
    return {
        "name": item.get("name", ""),
        "cost": cost,
        "ccy": ccy,
        "bought": bought,
        "life_months": final_life,
        "residual_rate": final_rate,
        "method": final_method,
        "dep_total": accumulated,
        "monthly": periods[0][2] if periods else Decimal("0"),
        "periods": periods,
        # 折旧口径分段：无会计估计变更时恒为 1 段。界面据此提示
        # 「本件折旧口径自 X 月起变更过」
        "segments": segments,
    }


def accum_through(sched: dict, through: datetime.date) -> dict:
    """截至 through（报告月末）的已提期数与累计折旧。

    直接对 periods 逐期求和——分段与 DDB 下月折旧不是常数，旧实现的
    monthly × k 在这些情形下必然算错（有修订分段时中途累计已经不对，
    只是当时的消费场景没触发）。直线无修订情形与旧值逐字节一致。
    """
    k = 0
    accum = Decimal("0")
    for kk, d, amt in sched["periods"]:
        if d > through:
            break
        k = kk
        accum += amt
    return {"k": k, "accum": accum}


def make_id(name, date, cost) -> str:
    """稳定主键：fa-<购置日>-<内容哈希前4>。

    (name, date) 是既有的去重键，但改名就断链——id 落盘后跟资产走，
    此后改名或改折旧口径都不再影响身份。
    """
    h = hashlib.sha256(f"{name}|{date}|{cost}".encode("utf-8")).hexdigest()[:4]
    return f"fa-{date}-{h}"


def setting(document, dotted, default=None):
    """按 "fx.base_month" 形式取值，缺失返回 default。"""
    cur = document
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


class CurrencyScope(list):
    def __init__(self, codes, base):
        super().__init__(codes)
        self.base = base


def base_of(scope):
    return getattr(scope, "base", "CNY")


def currency_metadata(scope):
    base = base_of(scope)
    return {} if base == "CNY" else {"functional_currency": base}


def currencies(pol) -> CurrencyScope:
    """报表与计量遍历的法币集合。坑 18：不在此列的币种会被静默丢弃。"""
    return CurrencyScope(setting(pol, "currencies", ["CNY", "HKD", "USD", "EUR"]), functional_currency(pol))


def functional_currency(pol) -> str:
    return setting(pol, "functional_currency", "CNY")


def capitalize_min(pol) -> dict:
    """{币种: 资本化阈值}，值转 Decimal。"""
    raw = setting(pol, "fixed_assets.capitalize_min", {})
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raw = {currency: raw for currency in currencies(pol)}
    return {k: Decimal(str(v)) for k, v in raw.items()}


def increased_threshold(before, after):
    """Identify a single higher threshold, retaining the original currency domain."""
    from decimal import InvalidOperation

    if not isinstance(before, dict) or not isinstance(after, dict) or before.keys() != after.keys():
        return None
    try:
        old, new = ({c: Decimal(str(v)) for c, v in table.items()} for table in (before, after))
        if not all(v.is_finite() and v >= 0 for table in (old, new) for v in table.values()):
            return None
        changed = [c for c in old if new[c] != old[c]]
        if len(changed) == 1 and new[changed[0]] > old[changed[0]]:
            return changed[0], old, new
    except InvalidOperation:
        pass
    return None


def capitalize_sources(pol) -> set:
    return set(setting(pol, "fixed_assets.capitalize_sources", []) or [])


def cost_account(pol) -> str:
    return setting(pol, "fixed_assets.cost_account", "Assets:FixedAssets:Cost")


def treatment(pol) -> str:
    ""

    return setting(pol, "fixed_assets.treatment", "capitalize")


def crypto_measurement(pol) -> str:
    """加密资产计量方式。缺省 fair_value，等价性理由同 treatment。"""
    return setting(pol, "crypto.measurement", "fair_value")


def measurement_start(entry):
    first = (entry.meta or {}).get("measurement_from")
    return max(entry.date, first) if isinstance(first, datetime.date) else entry.date


def unit_cost(pol, entries=(), *, through=None) -> dict:
    """公允价值单位成本模式：{基础科目: (报价币, 调整兄弟科目)}。"""
    raw = setting(pol, "fair_value.unit_cost", {}) or {}
    from core.journal.core.data import Open
    result = {k: (v[0], v[1]) for k, v in raw.items()}
    for entry in entries:
        if isinstance(entry, Open) and (through is None or measurement_start(entry) <= through):
            base = (entry.meta or {}).get("measured_position")
            quote = (entry.meta or {}).get("measurement_currency")
            if base and quote and entry.meta.get("cn_l1") == "交易性金融资产":
                result.setdefault(base, (quote, entry.account))
    return result


def with_measurement_bindings(entries, restored):
    """Project verified prior metadata over declarations without editing the chart."""
    from core.journal.core.data import Open

    if not restored:
        return entries
    return [entry._replace(meta={**entry.meta, **restored[entry.account]})
            if isinstance(entry, Open) and entry.account in restored else entry for entry in entries]


def snapshot(pol) -> dict:
    """净值快照模式：{账户: 中文名}。"""
    return dict(setting(pol, "fair_value.snapshot", {}) or {})


def cost_method(pol) -> str:
    """投资批次成本法，缺省 weighted_average（只读 accessor）。

    取值即 `core/lots.py` 的 `WEIGHTED_AVERAGE` / `FIFO`，由枚举闸
    （`IMPLEMENTED`）保证不会漏进第三个值——写 lifo 会在加载期被拒。

    **语义边界**（见 docs/accounting-policy.md「投资成本法」）：本键只决定
    **辅助账列报与分析口径**——`/api/invest` 的持仓成本/浮盈/累计已实现、
    《台账与附注》投资台账的「批次法成本」勾稽列。账簿里的已实现/未实现
    拆分以数据源成交记录为准，三大表数字**不因此键变化**（FVTPL 下总损益
    本就不受该拆分影响）。缺省值与本键加入之前的行为逐字等价——
    `core/invest_view.py` 的 method 参数原本就默认加权平均，故加键不构成
    政策变更。
    """
    return setting(pol, "fair_value.cost_method", "weighted_average")


def invest_benchmark(pol):
    """投资收益率对比的基准标的（如 "SPY"），只读 accessor（P5）。

    缺省 None——未配置时 `/api/invest` 不下发 benchmark 段，前端也就不出
    对比入口（不出「死旋钮」）。是否真的能对比还取决于 prices.bean 里
    有没有该标的的价格序列，这一步只管「配没配」。
    """
    v = setting(pol, "invest.benchmark", None)
    return str(v) if v else None


def scheduled_setting(key, month, pol, changes, default=None, *, before_id=None):
    """Use the local configuration until its first decision records the initial value."""
    revisions = [am for am in changes["amendments"] if key in (am.get("set") or {})]
    if not revisions:
        return setting(pol, key, default)
    base = (changes.get("genesis") or {}).get("body") or {}
    value = setting(base, key, default)
    for item in revisions[0].get("items", []):
        if item["key"] == key:
            value = item["before"]
    for am in revisions:
        if am["effective_from"] > month:
            break
        if am["effective_from"] == month and before_id is not None and str(am["id"]) >= before_id:
            break
        value = am["set"][key]
    return value


def coverage_window_at(month, pol, changes):
    return scheduled_setting("audit.coverage_window_days", month, pol, changes, 7)


def ordered_changes(data):
    amendments = sorted(data.get("amendments") or [],
                        key=lambda a: (str(a.get("effective_from")), str(a.get("id"))))
    return {"genesis": data.get("genesis"), "amendments": amendments}


def digest_document(document):
    return hashlib.sha256(json.dumps(document, sort_keys=True, ensure_ascii=False,
                                     default=str).encode("utf-8")).hexdigest()[:16]


def current_segment(sched, month):
    """该月适用的分段（末段之前按 from_month 找）。"""
    cur = sched["segments"][0] if sched["segments"] else None
    for seg in sched["segments"]:
        if str(seg["from_month"]) <= str(month):
            cur = seg
        else:
            break
    return cur
