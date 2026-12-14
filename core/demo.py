""




























import os
import re
import shutil
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import yaml

from config import channels as ch
from core import blocks
from core.application import account_booking as booking
from core.composition.policy_commands import freeze_genesis, publication as policy_publication
from core.composition.booking_files import write_account_block

DEMO_DIR = "demo"
MONTH = "2026-07"
OPEN_DATE = "2026-06-01"          # 所有科目的开户日
PAD_DATE = "2026-06-30"           # 期初 pad 日
BALANCE_DATE = "2026-07-01"       # 期初断言日
MONTH_END = "2026-07-31"

MARK_IN = f";; >>> auto-import {MONTH}（演示账本生成，勿手改本块）"
MARK_OUT = f";; <<< auto-import {MONTH}"

MONTH_RE = re.compile(r"[0-9]{4}-[0-9]{2}")


DEFAULT_TAILS = {"boc": "6666", "hsbc": "8888", "za": "9999"}

MAX_INSTANCES = 8   # 演示账的实例数护栏（防手滑造出几百个科目）

# 演示账自己的公允价值单位成本表（勾了该渠道才写进去）。
#
# 这里原先是**从主账本的 policy.yaml 里按关键词捞**（`"Kraken" in k`）——
# 于是演示账能不能重计量 BTC，取决于跑它的那台机器上主账本恰好有没有登记
# 同名科目。绿色包/全新机器上主账本是空脚手架（unit_cost 为空），演示账
# 就静默地不做公允价值重计量；数据搬出仓库之后，开发机也会变成那样。
#
# 演示账创建的科目本来就写死在本模块（`_decls()` / `_manual_lines()`），
# 单位成本表理应同源：报价币与调整兄弟科目在这里显式声明，与主账本无关。
# 兄弟科目而非子科目——坑 4：余额断言覆盖整个子科目树。
# QQQM 的报价币必须是 USD（见 PRICES 附近注释：投资页按此报价币取价）。
DEMO_UNIT_COST = {
    "kraken": {"Assets:Intangible:Kraken":
               ["EUR", "Assets:Intangible:Kraken-FVAdj"]},
    "ibkr": {"Assets:Invest:IBKR:QQQM":
             ["USD", "Assets:Invest:IBKR:QQQM-FVAdj"]},
}


class DemoError(Exception):
    """答卷本身不合法。field 供前端定位控件。"""

    def __init__(self, msg, field=None):
        super().__init__(msg)
        self.field = field


# ── 模拟数据 ────────────────────────────────────────────────────
#
# 池键 = channel 或 wechat:main / wechat:alt；金额为该渠道原币。
# Income: 开头的科目按收入记（钱进资产账户）。

POOL = {
    "alipay_cn": [
        ("02", "肯德基", "外卖午餐", "Expenses:Dining", "32.50"),
        ("04", "滴滴出行", "打车", "Expenses:Transport", "23.60"),
        ("06", "中国移动", "话费充值", "Expenses:Telecom", "50.00"),
        ("08", "Apple Store", "iPad Air", "Expenses:Shopping", "3699.00"),
        ("11", "国家电网", "电费", "Expenses:Utilities", "187.40"),
        ("13", "美团", "外卖晚餐", "Expenses:Dining", "45.50"),
        ("16", "京东", "日用百货", "Expenses:Groceries", "156.80"),
        ("19", "盒马鲜生", "水果生鲜", "Expenses:Groceries", "88.20"),
        ("24", "美团单车", "骑行月卡", "Expenses:Transport", "16.80"),
        ("28", "饿了么", "外卖午餐", "Expenses:Dining", "28.00"),
    ],
    "wechat:main": [
        ("01", "永辉超市", "日用采购", "Expenses:Groceries", "92.35"),
        ("03", "瑞幸咖啡", "拿铁", "Expenses:Dining", "19.90"),
        ("05", "沙县小吃", "午餐", "Expenses:Dining", "18.00"),
        ("07", "万达影城", "电影票两张", "Expenses:Entertainment", "99.80"),
        ("10", "快剪理发", "理发", "Expenses:Shopping", "45.00"),
        ("12", "7-Eleven", "便利店", "Expenses:Groceries", "24.60"),
        ("15", "老王面馆", "晚餐", "Expenses:Dining", "26.00"),
        ("19", "拼多多", "科沃斯扫地机器人", "Expenses:Shopping", "2899.00"),
        ("21", "喜茶", "奶茶", "Expenses:Dining", "16.00"),
        ("23", "中石化", "加油", "Expenses:Transport", "300.00"),
        ("27", "永辉超市", "周末采购", "Expenses:Groceries", "137.50"),
        ("30", "美宜佳", "夜宵", "Expenses:Dining", "21.30"),
    ],
    "wechat:alt": [
        ("06", "社区停车场", "停车月卡", "Expenses:Transport", "120.00"),
        ("14", "罗森便利店", "零食", "Expenses:Groceries", "18.70"),
        ("22", "顺丰速运", "寄件", "Expenses:Shopping", "23.00"),
        ("29", "全家便利店", "早餐", "Expenses:Dining", "12.50"),
    ],
    "boc": [
        ("01", "链家地产", "7 月房租", "Expenses:Rent", "4500.00"),
        ("10", "示例科技有限公司", "7 月工资", "Income:Salary", "18500.00"),
        ("20", "小区物业", "物业费", "Expenses:Utilities", "380.00"),
    ],
    "hsbc": [
        ("05", "惠康超市", "食品杂货", "Expenses:Groceries", "321.50"),
        ("09", "港铁", "八达通增值", "Expenses:Transport", "200.00"),
        ("17", "翠华餐厅", "晚餐", "Expenses:Dining", "156.00"),
        ("26", "汇丰银行", "账户月费", "Expenses:Fees", "60.00"),
    ],
    "za": [
        ("08", "大家乐", "午餐", "Expenses:Dining", "52.00"),
        ("18", "城巴", "车费", "Expenses:Transport", "19.60"),
    ],
    "alipayhk": [
        ("06", "7-Eleven", "便利店", "Expenses:Groceries", "23.50"),
        ("15", "澳洲牛奶公司", "早餐", "Expenses:Dining", "58.00"),
    ],
}


OPENING = {
    # 坑 4：余额宝是 Alipay 的子科目，父子同日断言会与 pad 打架，不设期初
    "alipay_cn": [("Assets:CN:Alipay", "6320.45", "CNY")],
    "wechat:main": [("Assets:CN:WeChat:Main", "4850.60", "CNY")],
    "wechat:alt": [("Assets:CN:WeChat:Alt", "458.20", "CNY")],
    "boc": [("Assets:CN:BOC:{tail}", "32406.15", "CNY")],
    "hsbc": [("Assets:HK:HSBC:{tail}", "18650.30", "HKD")],
    "za": [("Assets:HK:ZA:{tail}", "6200.00", "HKD")],
    "alipayhk": [("Assets:HK:AlipayHK", "820.55", "HKD")],
    "wise": [("Assets:HK:Wise", "3100.00", "HKD")],
    "ibkr": [("Assets:Invest:IBKR:Cash", "8000.00", "HKD")],
}

# 引导演示要用的公共科目（渠道科目之外的部分）
COMMON_DECLS = [
    ("Equity:Opening-Balances", ["CNY", "HKD"], "期初权益", "开账净投入"),
    ("Equity:FXTranslation", ["CNY"], "外币折算对冲", "技术科目（不列报）"),
    ("Assets:FixedAssets:Cost", ["CNY"], "固定资产", "原值"),
    ("Assets:FixedAssets:AccumDep", ["CNY"], "累计折旧", "累计折旧"),





    ("Expenses:Depreciation", ["CNY"], "折旧费用", "折旧费用"),
    ("Income:Salary", ["CNY"], "工资收入", "工资"),
    ("Income:Interest", ["CNY", "HKD"], "投资收益", "利息收入"),
    ("Income:FairValueChange", ["CNY"], "公允价值变动损益", "公允价值变动损益"),
    ("Income:FXGainLoss", ["CNY"], "汇兑损益", "汇兑损益"),
    ("Expenses:Dining", ["CNY", "HKD"], "生活费用", "餐饮"),
    ("Expenses:Groceries", ["CNY", "HKD"], "生活费用", "超市与日用"),
    ("Expenses:Transport", ["CNY", "HKD"], "生活费用", "交通出行"),
    ("Expenses:Utilities", ["CNY"], "生活费用", "水电与物业"),
    ("Expenses:Telecom", ["CNY"], "生活费用", "通讯"),
    ("Expenses:Rent", ["CNY"], "生活费用", "房租"),
    ("Expenses:Shopping", ["CNY", "HKD"], "生活费用", "购物"),
    ("Expenses:Entertainment", ["CNY"], "文教娱乐", "娱乐"),
    ("Expenses:Fees", ["CNY", "HKD"], "金融与投资费用", "银行手续费"),
]

# 行情表：(日期, 商品, 价, 报价币)。
# 法币对 CNY **故意漂移**（好让汇兑损益有数）；BTC 报价币必须是 EUR、
# QQQM 必须是 USD——投资页读的是主仓库 policy 的 unit_cost 报价币。
PRICES = [
    ("2026-06-30", "HKD", "0.9180", "CNY"),
    ("2026-07-31", "HKD", "0.9210", "CNY"),
    ("2026-06-30", "USD", "7.1800", "CNY"),
    ("2026-07-31", "USD", "7.1650", "CNY"),
    ("2026-06-30", "EUR", "7.7500", "CNY"),
    ("2026-07-31", "EUR", "7.7320", "CNY"),
    ("2026-06-30", "BTC", "43600.00", "EUR"),
    ("2026-07-31", "BTC", "44800.00", "EUR"),



    ("2026-07-31", "QQQM", "290.52", "USD"),
]

RATE = {(d, c): Decimal(p) for d, c, p, q in PRICES if q == "CNY"}
PX = {(d, c): Decimal(p) for d, c, p, q in PRICES if q != "CNY"}

# 投资持仓预置（各渠道第 1 个实例）
BTC_QTY = Decimal("0.05")
BTC_COST_PER = Decimal("336000.00")     # 认定成本单价（CNY，权益腿免疫汇率）
QQQM_QTY = Decimal("2")
QQQM_COST_PER_HKD = Decimal("2210.00")  # 07-02 买入价（HKD，同币种现金腿）
QQQM_BUY_DAY = "02"


def _cny2(v) -> Decimal:
    return Decimal(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# ── 实例模型 ────────────────────────────────────────────────────
#
# 一个实例 = {channel, n, label, tail?}。同渠道可有任意多个（受 MAX_INSTANCES
# 护栏）。微信 n=1/2 对应解析器写死的主号/小号，n≥3 与其他渠道的 n>1 一样
# 走合成兄弟科目。

def _slot_of(inst):
    if inst["channel"] == "wechat":
        return {1: "main", 2: "alt"}.get(inst["n"])
    return None


def _pool_key(inst):
    """该实例对应的交易池键；没有池（额外实例）返回 None。"""
    if inst["channel"] == "wechat":
        s = _slot_of(inst)
        return f"wechat:{s}" if s else None
    return inst["channel"] if inst["n"] == 1 else None


def _default_label(c, inst):
    if inst["channel"] == "wechat":
        s = _slot_of(inst)
        if s:
            name = next((x["name"] for x in ch.slots(c) if x["key"] == s), s)
            return f"{c['name']}（{name}）"
        return f"{c['name']} {inst['n']}"
    if inst.get("tail"):
        return f"{c['name']} {inst['tail']}"
    if inst["n"] > 1:
        return f"{c['name']} {inst['n']}"
    return c["name"]


def _instance_account(c, inst):
    ""
    tpl = (c.get("accounts") or [{}])[0]
    if inst["channel"] == "wechat":
        s = _slot_of(inst)
        if s:
            slot = next((x for x in ch.slots(c) if x["key"] == s), {})
            return tpl.get("path", "").format(**{**inst, **slot})
        return f"Assets:CN:WeChat:N{inst['n']}"
    path = tpl.get("path", "").format(**inst)
    if inst["n"] > 1 and not inst.get("tail"):
        return f"{path}-{inst['n']}"
    return path


def _clean_assets(raw):
    if not raw:
        raise DemoError("至少选择一个账户", "assets")
    out, counts = [], {}
    for a in raw:
        cid = str(a.get("channel") or "").strip()
        c = ch.by_id(cid)
        if c is None:
            raise DemoError(f"不支持的来源：{cid or '（空）'}", "assets")
        if ch.is_enrichment(c):
            raise DemoError(f"{c['name']}是辅助单据，不是账户", "assets")
        n = int(a.get("n") or 1)
        if not 1 <= n <= MAX_INSTANCES:
            raise DemoError(f"{c['name']} 的实例序号超出范围：{n}", "assets")
        counts[cid] = counts.get(cid, 0) + 1
        if counts[cid] > MAX_INSTANCES:
            raise DemoError(f"{c['name']} 最多添加 {MAX_INSTANCES} 个", "assets")
        inst = {"channel": cid, "n": n}

        for need in ch.needs(c):
            if need.get("secret"):
                continue
            k = need["key"]
            v = str(a.get(k) or "").strip()
            if ch.is_optional(need) and not v:
                continue                  # 选填没填：不落键（坑 189）
            if k == "tail":
                v = v or str(int(DEFAULT_TAILS.get(cid, "1000")) + n - 1)
            inst[k] = v
        raw_label = str(a.get("label") or "").strip()
        inst["label"] = raw_label or _default_label(c, inst)
        if raw_label:
            inst["_custom"] = True   # 下划线键不落盘，仅供科目命名用
        out.append(inst)

    accounts = [_instance_account(ch.by_id(i["channel"]), i) for i in out]
    dup = {x for x in accounts if accounts.count(x) > 1}
    if dup:
        raise DemoError(f"这些账户重复了：{'、'.join(sorted(dup))}", "assets")
    return out


# ── 大额支出候选：实时扫池 ──────────────────────────────────────

def capital_candidates(selected_keys, min_cny=500):
    """选中来源交易池里金额达到阈值的支出，按阈值实时筛（不写死清单）。"""
    try:
        floor = Decimal(str(min_cny))
    except Exception:
        raise DemoError(f"阈值不合法：{min_cny!r}", "min")
    out = []
    r_hkd = RATE[(MONTH_END, "HKD")]
    for key in selected_keys or []:
        ccy = "HKD" if key in ("hsbc", "za", "alipayhk") else "CNY"
        for day, payee, narration, other, amount in POOL.get(key) or []:
            if other.startswith("Income:"):
                continue
            amt = Decimal(amount)
            amt_cny = _cny2(amt * (r_hkd if ccy == "HKD" else 1))
            if amt_cny < floor:
                continue
            out.append({
                "id": f"{key}:{day}", "key": key, "day": day,
                "date": f"{MONTH}-{day}", "payee": payee,
                "narration": narration, "amount": float(amt), "ccy": ccy,
                "amount_cny": float(amt_cny), "suggest": narration,
            })
    return out


# ── 答卷解析 ────────────────────────────────────────────────────

def _num(v, field, minimum=0.01):
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise DemoError(f"金额不合法：{v!r}", field)
    if f < minimum:
        raise DemoError(f"金额应不小于 {minimum}：{v!r}", field)
    return f


def _residual(v, field):
    try:
        pct = float(v if v is not None else 10)
    except (TypeError, ValueError):
        raise DemoError(f"残值率不合法：{v!r}", field)
    if not 0 <= pct <= 90:
        raise DemoError(f"残值率应在 0-90%：{pct}", field)
    return round(pct / 100, 4)


def _clean_fixed(raw, field, default_years=3):
    out = []
    for r in raw or []:
        name = str(r.get("name") or "").strip()
        if not name:
            raise DemoError("固定资产要有名字", field)
        bought = str(r.get("bought") or "").strip()
        # 不静默替换：格式不对就明说是哪一件的哪个字段
        if not MONTH_RE.fullmatch(bought):
            raise DemoError(
                f"「{name}」的购置时间应为年-月（如 2025-10），收到：{bought or '（空）'}",
                field)
        years = int(r.get("life_years") or default_years)
        if not 1 <= years <= 20:
            raise DemoError(f"「{name}」的折旧年限应在 1-20 年：{years}", field)
        out.append({
            "name": name,
            "cost": round(_num(r.get("cost"), field), 2),
            "bought": bought,
            "life_years": years,
            "method": (str(r.get("method") or "straight_line").strip()
                       or "straight_line"),
            "residual_rate": _residual(r.get("residual_pct"), field),
        })
    return out


# 当月大额支出的确认不再走引导答卷——它们由真提取进审核队列，
# 用户在四步法第③步逐条确认（逐件折旧口径也在那里选）。


# ── 渲染 ────────────────────────────────────────────────────────

def _manual_lines(instances):
    ""




    lines = []
    kraken_on = any(i["channel"] == "kraken" and i["n"] == 1 for i in instances)
    ibkr_on = any(i["channel"] == "ibkr" and i["n"] == 1 for i in instances)


    if kraken_on:
        cost = _cny2(BTC_QTY * BTC_COST_PER)
        lines += [
            f'{PAD_DATE} * "Kraken" "期初持仓（认定成本）"',
            f"  Assets:Intangible:Kraken   {BTC_QTY} BTC {{{BTC_COST_PER} CNY}}",
            f"  Equity:Opening-Balances   -{cost} CNY",
            "",
        ]

    if ibkr_on:
        total = _cny2(QQQM_QTY * QQQM_COST_PER_HKD)
        cash_left = _cny2(Decimal(OPENING["ibkr"][0][1]) - QQQM_QTY * QQQM_COST_PER_HKD)
        lines += [
            f'{MONTH}-{QQQM_BUY_DAY} * "盈透证券" "买入 QQQM"',
            f"  Assets:Invest:IBKR:QQQM        {QQQM_QTY} QQQM {{{QQQM_COST_PER_HKD} HKD}}",
            f"  Assets:Invest:IBKR:Cash    -{total} HKD",
            "",

            f"2026-08-01 balance Assets:Invest:IBKR:Cash  {cash_left} HKD",
            "",
        ]
    return lines


def _closing_amount(inst, opening_rows):
    """某实例的月末余额 = 期初 ± 交易池流水（精确可推）。"""
    acct = _instance_account(ch.by_id(inst["channel"]), inst)
    base = {r["account"]: (Decimal(r["amount"]), r["currency"])
            for r in opening_rows}
    if acct not in base:
        return None
    amt, ccy = base[acct]
    for _day, _payee, _narr, other, amount in POOL.get(_pool_key(inst)) or []:
        d = Decimal(amount)
        amt += d if other.startswith("Income:") else -d
    return _cny2(amt), ccy


def _write_bills(demo_root, instances, opening_rows):
    """把交易池物化成每渠道一份演示格式 CSV（importers/demo_csv.py 的格式），
    文件名 = 渠道规范落盘名换 .csv 扩展（uploads.state 认这个变体）。

    末尾带 bal 行 = 期末余额断言，对应真渠道「银行结单自动生成断言」——
    提取后进 auto_balances，随并账写入账本，对账状态卡即「已对账」。
    """
    d = demo_root / "imports" / MONTH
    d.mkdir(parents=True, exist_ok=True)
    count = 0
    for inst in instances:
        key = _pool_key(inst)
        c = ch.by_id(inst["channel"])
        if not key or c.get("kind") != "file" or not POOL.get(key):
            continue
        try:
            name = ch.target_name(c, MONTH, _slot_of(inst))
        except ValueError:
            continue
        name = name.rsplit(".", 1)[0] + ".csv"
        acct = _instance_account(c, inst)
        ccy = (c.get("accounts") or [{}])[0].get("ccy", "CNY")
        rows = ["# ledger-demo v1",
                "type,date,payee,narration,account,counter,amount,currency"]
        for day, payee, narration, other, amount in POOL[key]:
            rows.append(f"txn,{MONTH}-{day},{payee},{narration},"
                        f"{acct},{other},{amount},{ccy}")
            count += 1
        closing = _closing_amount(inst, opening_rows)
        if closing:
            amt, cy = closing
            rows.append(f"bal,2026-08-01,,,{acct},,{amt},{cy}")
        (d / name).write_text("\n".join(rows) + "\n",
                              encoding="utf-8", newline="\n")
    return count


def _accum_dep_opening(opening_assets):
    """开账前各期折旧的累计额（负数余额，随期初一并入账）。

    与折旧引擎同一套计算（policy.depreciation_schedule / accum_through），
    只是把「开账前」那段折进期初权益；开账当月起由引擎逐期出分录——
    否则开账前折旧会挤进「本期综合收益」，权益区与利润表打不平。
    """
    from config import policy
    total = Decimal("0")
    cutoff = date(int(PAD_DATE[:4]), int(PAD_DATE[5:7]), int(PAD_DATE[8:10]))
    for r in opening_assets:
        item = {"name": r["name"], "date": f"{r['bought']}-01",
                "cost": r["cost"], "currency": "CNY",
                "life_months": r["life_years"] * 12,
                "residual_rate": r["residual_rate"]}
        sched = policy.depreciation_schedule(item)
        total += Decimal(str(policy.accum_through(sched, cutoff)["accum"]))
    return _cny2(total)


def _opening_rows(instances, fixed_total):
    ""




    rows, sums = [], {}
    for inst in instances:
        cid, n = inst["channel"], inst["n"]
        if cid == "wechat":
            if n == 1:
                base = OPENING["wechat:main"][0]
                factor = Decimal("1")
            elif n == 2:
                base = OPENING["wechat:alt"][0]
                factor = Decimal("1")
            else:
                base = OPENING["wechat:main"][0]
                factor = Decimal("0.5") ** (n - 2)
        else:
            table = OPENING.get(cid)
            if not table:
                continue
            base = table[0]
            factor = Decimal("0.5") ** (n - 1)
        _tpl_acct, amount, ccy = base
        acct = _instance_account(ch.by_id(cid), inst)
        amt = _cny2(Decimal(amount) * factor)
        rows.append({
            "account": acct, "amount": str(amt), "currency": ccy,
            "pad_date": PAD_DATE, "balance_date": BALANCE_DATE, "note": "",
        })
        sums[ccy] = sums.get(ccy, Decimal("0")) + amt
    if fixed_total > 0:
        rows.append({
            "account": "Assets:FixedAssets:Cost",
            "amount": f"{fixed_total:.2f}", "currency": "CNY",
            "pad_date": PAD_DATE, "balance_date": BALANCE_DATE,
            "note": "期初固定资产按原值入账",
        })
        sums["CNY"] = sums.get("CNY", Decimal("0")) + Decimal(str(fixed_total))
    return rows, sums


def _decls(instances, dep_open=OPEN_DATE):
    ""




    decls = []
    for inst in instances:
        c = ch.by_id(inst["channel"])
        tpl = (c.get("accounts") or [{}])[0]
        acct = _instance_account(c, inst)


        if inst.get("_custom") or inst["n"] > 1:
            cn_l2 = inst["label"]
        else:
            cn_l2 = tpl.get("cn_l2", "")
            slot = next((x for x in ch.slots(c)
                         if x["key"] == _slot_of(inst)), {})
            cn_l2 = cn_l2.format(**{**inst, **slot}) if cn_l2 else inst["label"]
        decls.append({"account": acct, "currencies": [tpl.get("ccy", "CNY")],
                      "cn_l1": tpl.get("cn_l1", "其他货币资金"),
                      "cn_l2": cn_l2, "date": OPEN_DATE, "note": ""})

        if inst["channel"] == "alipay_cn" and inst["n"] == 1 \
                and len(c.get("accounts") or []) > 1:
            t2 = c["accounts"][1]
            decls.append({"account": t2["path"], "currencies": [t2["ccy"]],
                          "cn_l1": t2["cn_l1"], "cn_l2": t2["cn_l2"],
                          "date": OPEN_DATE, "note": ""})

    for path, ccys, l1, l2 in COMMON_DECLS:
        d = dep_open if path in ("Assets:FixedAssets:AccumDep",
                                 "Expenses:Depreciation") else OPEN_DATE
        decls.append({"account": path, "currencies": list(ccys),
                      "cn_l1": l1, "cn_l2": l2, "date": d, "note": ""})

    if any(i["channel"] == "kraken" and i["n"] == 1 for i in instances):
        decls.append({"account": "Assets:Intangible:Kraken-FVAdj",
                      "currencies": ["CNY"], "cn_l1": "无形资产",
                      "cn_l2": "加密资产公允价值调整",
                      "date": OPEN_DATE, "note": ""})
    if any(i["channel"] == "ibkr" and i["n"] == 1 for i in instances):
        decls.append({"account": "Assets:Invest:IBKR:QQQM",
                      "currencies": ["QQQM"], "cn_l1": "交易性金融资产",
                      "cn_l2": "IBKR QQQM", "date": OPEN_DATE, "note": ""})
        decls.append({"account": "Assets:Invest:IBKR:QQQM-FVAdj",
                      "currencies": ["CNY"], "cn_l1": "交易性金融资产",
                      "cn_l2": "QQQM 公允价值调整",
                      "date": OPEN_DATE, "note": ""})
    return decls


def _run_stage(demo_root, stage, *, portable_sources=False):
    ""





    import subprocess
    import sys as _sys
    code_root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, PYTHONUTF8="1", LEDGER_ROOT=str(demo_root))
    from core.contracts.source_job import PORTABLE_DEMO_ROOT_ENV
    env.pop(PORTABLE_DEMO_ROOT_ENV, None)
    if portable_sources:
        env[PORTABLE_DEMO_ROOT_ENV] = str(Path(demo_root).resolve())
    env.pop("LEDGER_RUN_ID", None)
    env.pop("LEDGER_WRITE_LEASE", None)
    r = subprocess.run(
        [_sys.executable, str(code_root / "scripts" / "close_month.py"),
         MONTH, stage],
        cwd=str(code_root), env=env, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=600)
    if r.returncode != 0:
        tail = "\n".join(((r.stdout or "") + "\n" + (r.stderr or ""))
                         .strip().splitlines()[-8:])
        raise DemoError(f"演示账本 {stage} 阶段未通过：\n{tail}")


def _write_policy(demo_root, pol_answers, instances, policy_template=None):
    """A demo uses the product template and synthetic holdings only."""
    from core import workspaces

    src = Path(policy_template) if policy_template else workspaces.POLICY_TEMPLATE
    pol = yaml.safe_load(src.read_text(encoding="utf-8"))
    pol["fixed_assets"]["capitalize_min"]["CNY"] = pol_answers["capitalize_min"]
    pol["fixed_assets"]["life_months"] = pol_answers["default_life_years"] * 12
    # 三个真键（引擎分支已存在，坑 21 正面清单）：答卷直接落政策文件
    pol["fixed_assets"]["treatment"] = pol_answers["fixed_assets_treatment"]
    pol["fixed_assets"]["method"] = pol_answers["fixed_assets_method"]
    pol["crypto"]["measurement"] = pol_answers["crypto_measurement"]

    picked = {i["channel"] for i in instances if i["n"] == 1}
    keep = {}
    for chan, entry in DEMO_UNIT_COST.items():
        if chan in picked:
            keep.update(entry)
    pol["fair_value"]["unit_cost"] = keep
    pol["fair_value"]["snapshot"] = {}

    (demo_root / "config" / "policy.yaml").write_text(
        yaml.safe_dump(pol, allow_unicode=True, sort_keys=False, width=100),
        encoding="utf-8")
    from core.adapters.accounting_engine_state import install
    install(demo_root)


def _write_durables(demo_root, opening_assets):
    ""




    from core.domain.accounting_policy import make_id
    items = []
    for r in opening_assets:
        d = f"{r['bought']}-01"
        items.append({
            "id": make_id(r["name"], d, r["cost"]),
            "name": r["name"], "date": d, "cost": r["cost"],
            "currency": "CNY", "life_months": r["life_years"] * 12,
            "residual_rate": r["residual_rate"],
            "method": r.get("method", "straight_line"),
        })
    (demo_root / "config" / "durables.yaml").write_text(
        "# 演示账本的耐用品台账（建账引导生成）\n" +
        (yaml.safe_dump(items, allow_unicode=True, sort_keys=False)
         if items else "[]\n"),
        encoding="utf-8")
    return items


# ── 主入口 ──────────────────────────────────────────────────────

def provision(main_root, payload, stage="extract", dir_name=DEMO_DIR, policy_template=None, *,
              portable_sources=False, queries, write_block=write_account_block):
    """生成演示工作区并真跑提取，产出「确认就绪」态。可重复调用：整目录重建。

    stage：provision 末尾对工作区真跑到哪一步。缺省 "extract"（账单已
    替用户收好、识别完，落在四步法第③步「确认」）；None 仅供测试快速
    构造未提取工作区——产品路径永远走 extract。结账由用户在界面上
    亲手点「结账出报表」完成，机器不代劳（第一轮闭环必须由用户驱动）。

    dir_name：工作区目录名。缺省 "demo"（本地/直连）；演示站按会话隔离，
    api_ops 传 demo-<sid>——名字由服务端生成，这里只做形状校验兜底。

    portable_sources 为随包演示输出可迁移的账单分节名称。
    """
    main_root = Path(main_root)
    if not re.fullmatch(r"demo(-[0-9a-f]{16})?", dir_name):
        raise DemoError(f"工作区目录名不合法：{dir_name}")
    demo_root = main_root / dir_name

    instances = _clean_assets(payload.get("assets"))

    pol_in = payload.get("policy") or {}
    pol_answers = {
        "functional_currency": "CNY",
        "capitalize_min": int(pol_in.get("capitalize_min") or 500),
        "default_life_years": int(pol_in.get("default_life_years") or 3),
        "crypto_measurement": str(pol_in.get("crypto_measurement")
                                  or "fair_value"),
        "fixed_assets_method": str(pol_in.get("fixed_assets_method")
                                   or "straight_line"),
        "fixed_assets_treatment": str(pol_in.get("fixed_assets_treatment")
                                      or "capitalize"),
    }
    if pol_answers["capitalize_min"] < 1:
        raise DemoError("确认门槛应为正数", "policy")

    # 费用化口径下没有固定资产会计：期初资产不入账、大额支出保持费用
    capitalize = pol_answers["fixed_assets_treatment"] == "capitalize"
    opening_assets = _clean_fixed(payload.get("opening_assets"),
                                  "opening_assets",
                                  pol_answers["default_life_years"]) \
        if capitalize else []

    # ── 落盘 ────────────────────────────────────────────────────
    if demo_root.exists():
        shutil.rmtree(demo_root)
    (demo_root / "config").mkdir(parents=True)

    _write_policy(demo_root, pol_answers, instances, policy_template)




    setup_rows = []
    for i in instances:
        row = {k: v for k, v in i.items() if v and not k.startswith("_")}
        s = _slot_of(i)
        if s:
            row["slot"] = s
        setup_rows.append(row)
    (demo_root / "config" / "setup.yaml").write_text(
        "# 演示账本的账户清单（初始化引导生成；n = 同渠道第几个）\n" +
        yaml.safe_dump({"version": 1, "assets": setup_rows},
                       allow_unicode=True, sort_keys=False), encoding="utf-8")

    dep_open = min([f"{r['bought']}-01" for r in opening_assets],
                   default=OPEN_DATE)
    dep_open = min(dep_open, OPEN_DATE)
    r_acc = booking.save_accounts(demo_root, _decls(instances, dep_open), queries=queries, write_block=write_block)

    durables = _write_durables(demo_root, opening_assets if capitalize else [])
    fixed_total = sum(r["cost"] for r in opening_assets)

    rows, _opening_sums = _opening_rows(instances, fixed_total)
    # 开账前各期折旧凝入期初（负余额），开账后由折旧引擎逐期出分录
    accum0 = _accum_dep_opening(opening_assets)
    if accum0 > 0:
        rows.append({
            "account": "Assets:FixedAssets:AccumDep",
            "amount": str(-accum0), "currency": "CNY",
            "pad_date": PAD_DATE, "balance_date": BALANCE_DATE,
            "note": "开账前累计折旧（随期初权益入账）",
        })
    r_open = booking.save_opening(demo_root, rows, write_block=write_block,
                                  policy_files=policy_publication.policy_files) if rows else None

    # 钱包/银行流水 → 演示格式 CSV（真文件走真提取链）
    txn_count = _write_bills(demo_root, instances, rows)

    mf = demo_root / "ledger" / MONTH[:4] / f"{MONTH[5:7]}.bean"
    # 手工区只放 API 自动同步渠道的分录（期初建仓/当月买入/对账断言）；
    # 账单流水由用户驱动的 apply 写进自动块——重新提取时队列决定按
    # txn_id 保留（close_month 既有合并语义），重新入账不丢确认
    mf.parent.mkdir(parents=True, exist_ok=True)
    mf.write_text(
        f"; {MONTH} 月度序时账（演示账本；手工区为 API 自动同步分录，"
        "账单流水经确认后由并账写入自动块）\n\n"
        + "\n".join(_manual_lines(instances)) + "\n\n"
        + MARK_IN + "\n\n" + MARK_OUT + "\n",
        encoding="utf-8", newline="\n")





    (demo_root / "config" / "rules.yaml").write_text(
        "# 商户关键词分类规则（审核队列可自动追加）\nrules:\n",
        encoding="utf-8")

    (demo_root / "prices.bean").write_text(
        "; 演示账本行情（月末汇率与投资标的报价）\n" +
        "".join(f"{d} price {c} {p} {q}\n" for d, c, p, q in PRICES),
        encoding="utf-8")



    for name in ("depreciation.bean", "fairvalue.bean", "fxreval.bean"):
        (demo_root / "ledger" / name).write_text(
            ";; 由结账引擎生成\n", encoding="utf-8")

    (demo_root / "main.bean").write_text(
        'option "title" "incake · 演示账本"\n'
        'option "operating_currency" "CNY"\n'
        'option "operating_currency" "HKD"\n\n'
        'include "accounts.bean"\n'
        'include "opening.bean"\n'
        'include "prices.bean"\n'
        f'include "ledger/{MONTH[:4]}/{MONTH[5:7]}.bean"\n'
        'include "ledger/depreciation.bean"\n'
        'include "ledger/fairvalue.bean"\n'
        'include "ledger/fxreval.bean"\n',
        encoding="utf-8")

    # 答卷存档（政策答案已直接落 policy.yaml 真键，此处备查）
    (demo_root / "config" / "onboarding.yaml").write_text(
        yaml.safe_dump({
            "version": 3,
            "completed_on": date.today().isoformat(),
            "policy": {
                "functional_currency": pol_answers["functional_currency"],
                "fixed_assets": {
                    "capitalize_min_cny": pol_answers["capitalize_min"],
                    "method": pol_answers["fixed_assets_method"],
                    "treatment": pol_answers["fixed_assets_treatment"],
                    "default_life_years": pol_answers["default_life_years"],
                },
                "crypto": {"measurement": pol_answers["crypto_measurement"]},
            },
            "assets": [{k: v for k, v in i.items()
                        if v and not k.startswith("_")} for i in instances],
            "opening_assets": opening_assets,
        }, allow_unicode=True, sort_keys=False), encoding="utf-8")

    freeze_genesis(demo_root, MONTH)

    # ── 硬门槛一：账本必须加载零报错 ────────────────────────────
    from core.journal import loader as bc_loader
    _, errors, _ = bc_loader.load_file(str(demo_root / "main.bean"))
    if errors:
        first = "; ".join(str(getattr(e, "message", e)) for e in errors[:3])
        raise DemoError(f"生成的演示账本没有通过校验：{first}")

    # ── 硬门槛二：真跑识别与提取（账单替用户收好、认完，落在「确认」步）──
    if stage:
        _run_stage(demo_root, stage, portable_sources=portable_sources)

    return {
        "workspace": "demo",
        "root": str(demo_root),
        "month": MONTH,
        "accounts": r_acc.get("count"),
        "transactions": txn_count,
        "durables": len(durables),
        "opening_rows": len(rows),
        "stage": stage,
        "opening_written": (r_open or {}).get("mode"),
    }
