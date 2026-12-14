""












































































from core.contracts.importer_versions import IMPORTER_VERSIONS
from core.contracts.source_errors import SourceAccountError
from core.domain.broker_accounts import ZA_INVEST_PROOF
from core.domain.investment_activities import ZAINV_INCOME, ZAINV_LABEL, ZAINV_QUANTITY

VERSION = IMPORTER_VERSIONS["za_invest"]

import re
import sys
from hashlib import sha256
from datetime import date, timedelta
from decimal import Decimal

from core.adapters import statement_pdf
from core.journal.core import amount, data
from core.journal.core.number import D
from importers.ingestion import Importer as BaseImporter

# ── 科目缺省（config/config.py 的 importers.za_invest 可整体覆盖）────────
DEFAULT_ROOT = "Assets:Invest:ZA"
DEFAULT_CASH = "Assets:Invest:ZA:Cash"
DEFAULT_INCOME = "Income:Invest:ZA"
DEFAULT_FEES = "Expenses:Invest:Fees"

# 每单位成本精度（同 core/lots.py 的 UNIT_COST_EXP）
UNIT_COST_EXP = Decimal("0.00000001")
COST_EXP = Decimal("0.01")

MARK_TITLE = "Investment Account Monthly Statement"
MARK_BANK = "ZA Bank"

PAGE_MARK_RE = re.compile(r"^P\.\d+\s+of\s+\d+$")
PERIOD_RE = re.compile(
    r"(\d{2} [A-Z][a-z]{2} \d{4})\s*[—–-]\s*(\d{2} [A-Z][a-z]{2} \d{4})")
STMT_DATE_RE = re.compile(r"Statement Date[^:]*:\s*(\d{2} [A-Z][a-z]{2} \d{4})")
ACCT_RE = re.compile(r"Account Number[^:]*:\s*([0-9]+)")
TOTAL_RE = re.compile(r"([A-Z]{3})\s+([0-9,]+\.[0-9]{2})\s*$")
DATE_RE = re.compile(r"^\d{2} [A-Z][a-z]{2} \d{4}$")
NUM_RE = re.compile(r"^-?[0-9,]+(?:\.[0-9]+)?$")
CCY_RE = re.compile(r"^[A-Z]{3}$")
DASH = "--"

SYMBOL_RE = re.compile(r"^([A-Z0-9][A-Z0-9.\-]{0,9})\s")
MARKET_RE = re.compile(
    r"^(?:Market\s*市[场場]|市[场場]\s*Market)\s*[:：]\s*(US|HK)\s*Market(?![A-Za-z])")
TXN_CCY_RE = re.compile(
    r"^(?:Currency\s*(?:币种|幣種)|(?:币种|幣種)\s*Currency)\s*[:：]\s*([A-Z]{3})$")
TAX_RE = re.compile(r"\(-\s*([0-9.]+)\s*%\s*TAX\s*\)")
GROSS_PS_RE = re.compile(r"AT\s+[A-Z]{0,3}\s*([0-9.]+)\s+PER")
NET_PS_RE = re.compile(r"NET:\s*[A-Z]{0,3}\s*([0-9.]+)\s+PER")

# ── 段落锚 ──────────────────────────────────────────────────────
HOLDINGS, CONFIRMED, PENDING, INCOME, MOVEMENT, DONE = (
    "holdings", "confirmed", "pending", "income", "movement", "done")
SECTION_ANCHORS = [
    ("Investment Holdings", HOLDINGS),
    ("Confirmed Transaction", CONFIRMED),
    ("Fund Pending Transaction", PENDING),
    ("Income and Charges Summary", INCOME),
    ("Holdings Movement", MOVEMENT),
    ("Important Notice", DONE),
]






EXPECTED_COLUMNS = {
    # 末两格是同名的「市值」与「等值港币市值」，后者的英文列头分两行
    # （`Market Value` + `(HKD or eqv.)`），故这里是七个 token 而非六列
    (HOLDINGS, "fund"): ("Fund Name", "Opening Balance", "Closing Balance",
                         "Currency", "Reference Price", "Market Value",
                         "Market Value", "(HKD or eqv.)"),
    (HOLDINGS, "stock"): ("Stock Name", "Opening Balance", "Closing Balance",
                          "Currency", "Reference Price", "Market Value",
                          "Market Value", "(HKD or eqv.)"),
    (CONFIRMED, "fund"): ("Date", "Description", "No. of Units", "Currency",
                          "Unit Price", "Fee", "Amount"),
    (CONFIRMED, "stock"): ("Trade Date", "Settlement Date", "Description",
                           "Quantity/Nominal", "Unit Price", "Transaction",
                           "Amount"),
    (PENDING, "fund"): ("Date", "Description", "No. of Units", "Currency",
                        "Unit Price", "Fee", "Amount"),
    (INCOME, "fund"): ("Date", "Description", "No. of Units", "Currency",
                       "Amount"),
    (INCOME, "stock"): ("Date", "Description", "Bonus Share", "Quantity",
                        "Currency", "Amount"),
    (MOVEMENT, "fund"): ("Date", "Description", "No. of Units", "Currency",
                         "Fee"),
    (MOVEMENT, "stock"): ("Date", "Description", "Target Company", "In/Out",
                          "No. of Units"),
}

HEADER_TOKENS = {t for cols in EXPECTED_COLUMNS.values() for t in cols}
HEADER_TOKENS |= {"(HKD or eqv.)"}

# 中文列头：**不参与列头序列比对**——列头哨兵盯的是英文列名与列序，中文
# 翻译改个字不构成版式漂移。已知清单在此，另有一条形状判据兜底（见
# `_is_cn_header`）：正在收列头时，一行纯中文短串必是中文列名。
CN_HEADERS = {
    "基金名称", "股票名称", "期初结余", "期终结余", "币种", "参考价", "市值",
    "等值港币市值", "日期", "说明", "单位数目", "单位价格", "费用", "金额",
    "交易日期", "交收日期", "数量/面值", "交易金额", "红股", "股数",
    "目标公司", "存入/提取",
}
CN_ONLY_RE = re.compile(r"^[　-〿一-鿿／/（）()：:、。]{1,12}$")


def _is_cn_header(line, collecting) -> bool:
    """这一行是中文列名吗。

    `collecting` = 当前正在收一张子表的英文列头。只有这时才启用形状判据：
    每张子表的列头一律「英文列名 + 中文列名」成对出现，英文在前，所以
    「已经收到过英文列名」这个状态本身就把数据行排除了（数据行到来时列头
    早已 flush，`collecting` 为假）。
    """
    if line in CN_HEADERS:
        return True
    return bool(collecting and CN_ONLY_RE.match(line))

LABEL_COMMISSION = "Commission"
LABEL_PLATFORM = "Platform Fee"
LABEL_SETTLEMENT = "Settlement Amount"


class LayoutDriftError(Exception):
    """结单版式与解析器的假设对不上。**当场失败，绝不静默降级**。"""


class ZaInvestError(Exception):
    """结单内容本身缺关键字段（期间/总额等）。"""


# ── 小工具 ──────────────────────────────────────────────────────

def _d(text) -> Decimal:
    return D(str(text).replace(",", ""))


def _parse_date(text) -> date:
    from datetime import datetime
    return datetime.strptime(text, "%d %b %Y").date()


def _is_num(line) -> bool:
    return bool(NUM_RE.match(line))


def _symbol_of(name: str) -> str:
    ""




    m = SYMBOL_RE.match(name.strip() + " ")
    sym = m.group(1) if m else ""
    if not sym:
        raise LayoutDriftError(f"持仓行取不出标的代码：{name!r}")
    if sym.isdigit():
        sym = "HK" + sym
    return sym


def account_for(symbol, root=DEFAULT_ROOT) -> str:
    return f"{root}:{symbol}"


# ── 解析 ────────────────────────────────────────────────────────

def _page_bodies(doc):
    """每页去掉页眉后的正文行。页眉末尾固定 `P.<n> of <m>`。"""
    bodies = []
    account = None
    for i, page in enumerate(doc):
        lines = [l.strip() for l in page.get_text("text").splitlines()]
        lines = [l for l in lines if l]
        mark = next((k for k, l in enumerate(lines) if PAGE_MARK_RE.match(l)),
                    None)
        if mark is None:
            raise LayoutDriftError(
                f"第 {i + 1} 页找不到页码锚 `P.n of m`——页眉版式变了，"
                "正文起点无法确定（拒绝按行号猜）")
        # Compare the full identifier only in memory. Different accounts may share a tail.
        numbers = ACCT_RE.findall("\n".join(lines[:mark]))
        if len(numbers) != 1 or len(numbers[0]) < 4 or (account and numbers[0] != account):
            raise SourceAccountError("za_invest_account_mismatch")
        account = numbers[0]
        bodies.append(lines[mark + 1:])
    return bodies


def _header_info(doc):
    text = doc[0].get_text("text")
    m = PERIOD_RE.search(text)
    if not m:
        raise ZaInvestError("结单里找不到期间（`01 Jul 2026 — 31 Jul 2026`）。"
                            "**期间只从内容取，不从文件名猜**")
    start, end = _parse_date(m.group(1)), _parse_date(m.group(2))
    sd = STMT_DATE_RE.search(text)
    acct = ACCT_RE.search(text)
    total_ccy = total = None
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    for k, l in enumerate(lines):
        if "Total Amount" in l:
            for cand in lines[k:k + 3]:
                t = TOTAL_RE.search(cand)
                if t:
                    total_ccy, total = t.group(1), _d(t.group(2))
                    break
            break
    return {
        "period_start": start,
        "period_end": end,
        "statement_date": _parse_date(sd.group(1)) if sd else None,
        # The ledger can distinguish two statements with the same tail without storing the full number.
        "account_tail": acct.group(1)[-4:] if acct else None,
        ZA_INVEST_PROOF: sha256(("za_invest/" + acct.group(1)).encode()).hexdigest() if acct else None,
        "total_amount": total,
        "total_ccy": total_ccy,
    }


class _Parser:
    def __init__(self):
        self.section = None
        self.asset_class = None
        self.market = None
        self.txn_ccy = None
        self.hdr = []
        self.holdings = []
        self.trades = []
        self.pending = []
        self.income = []
        self.movement = []
        self.warnings = []
        self._buf = []          # 当前段的待处理数据行

    # -- 列头哨兵 --------------------------------------------------
    def _flush_header(self):
        if not self.hdr:
            return
        key = (self.section, self.asset_class)
        expected = EXPECTED_COLUMNS.get(key)
        seen = tuple(self.hdr)
        self.hdr = []
        if expected is None:
            raise LayoutDriftError(
                f"出现了未登记的子表列头 {seen}（段 {self.section}／"
                f"类别 {self.asset_class}）")
        if seen != expected:
            raise LayoutDriftError(
                f"{self.section}／{self.asset_class} 子表列头变了：\n"
                f"  期望 {expected}\n  实际 {seen}\n"
                "列位一改，参考价/市值/数量会被静默错读——拒绝按旧假设解析")

    # -- 数据缓冲 --------------------------------------------------
    def _flush_rows(self):
        buf, self._buf = self._buf, []
        if not buf:
            return
        if self.section == HOLDINGS:
            self._parse_holdings(buf)
        elif self.section == CONFIRMED:
            self._parse_confirmed(buf)
        elif self.section == INCOME:
            self._parse_income(buf)
        elif self.section == PENDING:
            self._raw_rows(buf, self.pending, "处理中交易")
        elif self.section == MOVEMENT:
            self._raw_rows(buf, self.movement, "持仓及份额变动")

    def _raw_rows(self, buf, sink, cn):
        """没见过真行的段：原样收着 + 告警，**不猜格式、不入账**。"""
        sink.append({"asset_class": self.asset_class, "market": self.market,
                     "lines": list(buf)})
        self.warnings.append(
            f"本期「{cn}」段有 {len(buf)} 行内容，但该段在已知样本里从未出现过"
            "数据行，解析器不猜其列位、也不自动入账——请人工复核后手动记账")

    # -- 各段解析 --------------------------------------------------
    def _parse_holdings(self, buf):
        i, name_parts = 0, []
        while i < len(buf):
            line = buf[i]
            if not _is_num(line):
                name_parts.append(line)
                i += 1
                continue
            cells = buf[i:i + 6]
            if len(cells) < 6 or not (
                    _is_num(cells[0]) and _is_num(cells[1])
                    and CCY_RE.match(cells[2]) and _is_num(cells[3])
                    and _is_num(cells[4]) and _is_num(cells[5])):
                raise LayoutDriftError(
                    f"持仓行的六个数值格对不上（期初/期末/币种/参考价/市值/"
                    f"等值港币）：{cells}")
            name = " ".join(name_parts).strip()
            if not name:
                raise LayoutDriftError(f"持仓行没有名称：{cells}")
            self.holdings.append({
                "asset_class": self.asset_class,
                "market": self.market,
                "symbol": _symbol_of(name),
                "name": name,
                "opening": _d(cells[0]),
                "closing": _d(cells[1]),
                "ccy": cells[2],
                "ref_price": _d(cells[3]),
                "market_value": _d(cells[4]),
                "market_value_hkd": _d(cells[5]),
            })
            name_parts = []
            i += 6
        if name_parts:
            raise LayoutDriftError(f"持仓段末尾有名称却没有数值：{name_parts}")

    def _parse_confirmed(self, buf):
        if self.asset_class == "fund":
            self._raw_rows(buf, self.pending, "基金已确认交易")
            return
        # 股票：每笔以「交易日 + 交收日」两行日期开头
        starts = [i for i in range(len(buf) - 1)
                  if DATE_RE.match(buf[i]) and DATE_RE.match(buf[i + 1])]
        if not starts:
            raise LayoutDriftError(f"已确认交易段有内容却找不到交易日/交收日"
                                   f"两行日期开头：{buf[:6]}")
        if starts[0] != 0:
            raise LayoutDriftError(f"已确认交易段首笔之前有未知内容："
                                   f"{buf[:starts[0]]}")
        bounds = starts + [len(buf)]
        for a, b in zip(bounds, bounds[1:]):
            self._parse_one_trade(buf[a:b])

    def _parse_one_trade(self, block):
        trade_date, settle_date = _parse_date(block[0]), _parse_date(block[1])
        side, name_parts = None, []
        qty = price = amt = None
        commission = platform = settlement = None
        pending_label = None
        for line in block[2:]:
            if line.startswith(LABEL_COMMISSION):
                pending_label = "commission"
                continue
            if line.startswith(LABEL_PLATFORM):
                pending_label = "platform"
                continue
            if line.startswith(LABEL_SETTLEMENT):
                pending_label = "settlement"
                continue
            if not _is_num(line):
                if side is None:
                    up = line.upper()
                    if up.startswith("BUY"):
                        side = "BUY"
                        continue
                    if up.startswith("SELL"):
                        side = "SELL"
                        continue
                    raise LayoutDriftError(
                        f"{trade_date} 交易的说明列既不是 BUY 也不是 SELL："
                        f"{line!r}")
                name_parts.append(line)
                continue
            v = _d(line)
            if pending_label == "commission":
                commission, pending_label = v, None
            elif pending_label == "platform":
                platform, pending_label = v, None
            elif pending_label == "settlement":
                settlement, pending_label = v, None
            elif qty is None:
                qty = v
            elif price is None:
                price = v
            elif amt is None:
                amt = v
            else:
                raise LayoutDriftError(
                    f"{trade_date} 交易多出一个无归属的数值 {v}（列数变了？）")
        if side is None or qty is None or price is None or amt is None:
            raise LayoutDriftError(
                f"{trade_date} 交易缺字段：side={side} 数量={qty} "
                f"单价={price} 金额={amt}")
        name = " ".join(name_parts).strip()
        if not name:
            raise LayoutDriftError(f"{trade_date} 交易没有标的名称")
        if settlement is None:
            settlement = amt
        self.trades.append({
            "asset_class": self.asset_class,
            "market": self.market,
            "ccy": self.txn_ccy,
            "trade_date": trade_date,
            "settle_date": settle_date,
            "side": side,
            "symbol": _symbol_of(name),
            "name": name,
            "qty": qty,
            "unit_price": price,
            "amount": amt,
            "commission": commission or Decimal("0"),
            "platform_fee": platform or Decimal("0"),
            "settlement": settlement,
        })

    def _parse_income(self, buf):
        starts = [i for i, l in enumerate(buf) if DATE_RE.match(l)]
        if not starts:
            raise LayoutDriftError(f"收益及费用段有内容却没有日期行：{buf[:6]}")
        if starts[0] != 0:
            raise LayoutDriftError(f"收益及费用段首行之前有未知内容："
                                   f"{buf[:starts[0]]}")
        bounds = starts + [len(buf)]
        ncell = 4 if self.asset_class == "stock" else 3
        for a, b in zip(bounds, bounds[1:]):
            block = buf[a:b]
            cells = block[-ncell:]
            desc_parts = block[1:-ncell]
            if len(cells) != ncell or not desc_parts:
                raise LayoutDriftError(f"收益行结构对不上：{block}")
            ccy, amt = cells[-2], cells[-1]
            if not CCY_RE.match(ccy) or not _is_num(amt):
                raise LayoutDriftError(
                    f"收益行末两格应为币种+金额，实际 {cells[-2:]}")
            desc = " ".join(desc_parts)
            # 标题与备注分开：`Remark:` 起是每股毛额/税率/每股净额的备注，
            # 整段塞进 narration 会让流水与报表里那一行长得没法看
            cut = next((k for k, part in enumerate(desc_parts)
                        if part.startswith("Remark:")), len(desc_parts))
            row = {
                "event_label": desc_parts[0].strip(),
                "title": " ".join(p.strip() for p in desc_parts[:cut]).strip(),
                "remark": " ".join(p.strip()
                                   for p in desc_parts[cut:]).strip() or None,
                "asset_class": self.asset_class,
                "market": self.market,
                "date": _parse_date(block[0]),
                "description": desc,
                "ccy": ccy,
                "amount": _d(amt),
                "bonus_share": None if cells[0] == DASH else cells[0],
                "quantity": (None if ncell < 4 or cells[1] == DASH
                             else _d(cells[1])),
                "symbol": None,
                "tax_rate": None,
                "gross_per_share": None,
                "net_per_share": None,
            }
            for part in desc_parts[1:]:
                try:
                    row["symbol"] = _symbol_of(part)
                    break
                except LayoutDriftError:
                    continue
            if (m := TAX_RE.search(desc)):
                row["tax_rate"] = _d(m.group(1)) / Decimal("100")
            if (m := GROSS_PS_RE.search(desc)):
                row["gross_per_share"] = _d(m.group(1))
            if (m := NET_PS_RE.search(desc)):
                row["net_per_share"] = _d(m.group(1))
            self.income.append(row)

    # -- 主循环 ----------------------------------------------------
    def feed(self, lines):
        # 「重要提示」之后是几页法律条文，里面照样出现 "Confirmed Transaction"
        # 之类的词。DONE 一旦到达，后续整份文件都不再解析——这道闸必须在
        # 段落锚判定**之前**，否则条文里的一句话能把一个段落重新开出来。
        if self.section == DONE:
            return
        for line in lines:
            hit = next((s for k, s in SECTION_ANCHORS if line.startswith(k)),
                       None)
            if hit is not None:
                self._flush_rows()
                self._flush_header()
                self.section = hit
                # 「Fund Pending Transaction」这一行**自己就是**资产类别标题
                # （不像别的段还另起一行 `Fund 基金`）
                self.asset_class = "fund" if hit == PENDING else None
                self.market = None
                self.txn_ccy = None
                if hit == DONE:
                    return
                continue
            if self.section is None or self.section == DONE:
                continue
            if line.startswith("Fund 基金") or line.startswith("Stock 股票"):
                self._flush_rows()
                self._flush_header()
                self.asset_class = "fund" if line.startswith("Fund") else "stock"
                self.market = None
                continue
            if (m := MARKET_RE.search(line)):
                self._flush_rows()
                self._flush_header()
                self.market = m.group(1)
                # 每个市场自带 `Currency 币种: XXX`；不清空的话 HK 表漏了这行
                # 会静默沿用美股那张表的 USD
                self.txn_ccy = None
                continue
            if (m := TXN_CCY_RE.search(line)):
                self.txn_ccy = m.group(1)
                continue
            if _is_cn_header(line, bool(self.hdr)):
                continue
            if line in HEADER_TOKENS:
                self._flush_rows()
                self.hdr.append(line)
                continue
            self._flush_header()
            self._buf.append(line)
        self._flush_rows()
        self._flush_header()


def parse(filepath) -> dict:
    """一份投资月结单 → 结构化事实。纯读，不写盘、不读配置。"""
    doc = statement_pdf.open(str(filepath))
    try:
        head = _header_info(doc)
        p = _Parser()



        lines = [l for body in _page_bodies(doc) for l in body]
        p.feed(lines)
    finally:
        doc.close()
    out = dict(head)
    out.update({
        "holdings": p.holdings,
        "trades": p.trades,
        "pending": p.pending,
        "income": p.income,
        "movement": p.movement,
        "warnings": list(p.warnings),
    })
    return out


# ── 数量守恒（版式漂移哨兵之二）────────────────────────────────

def reconcile(parsed, splits=None) -> dict:
    ""





































    from core import corporate_actions as ca

    start, end = parsed["period_start"], parsed["period_end"]
    splits = splits or {}
    rows = {}
    for h in parsed["holdings"]:
        rows[h["symbol"]] = {
            "symbol": h["symbol"], "name": h["name"], "ccy": h["ccy"],
            "opening": h["opening"], "closing": h["closing"],
            "buys": Decimal("0"), "sells": Decimal("0"),
            "late_settled": Decimal("0"),
        }
    for t in parsed["trades"]:
        r = rows.setdefault(t["symbol"], {
            "symbol": t["symbol"], "name": t["name"], "ccy": t["ccy"],
            "opening": Decimal("0"), "closing": Decimal("0"),
            "buys": Decimal("0"), "sells": Decimal("0"),
            "late_settled": Decimal("0")})
        signed = t["qty"] if t["side"] == "BUY" else -t["qty"]
        if t["side"] == "BUY":
            r["buys"] += t["qty"]
        else:
            r["sells"] += t["qty"]
        if t["settle_date"] >= end:
            r["late_settled"] += signed
    pre_split_trades = {}
    for t in parsed["trades"]:
        hits = ca.splits_in_period(splits.get(t["symbol"]) or [], start, end)
        if hits and t["trade_date"] < hits[-1].date:
            pre_split_trades.setdefault(t["symbol"], []).append(
                t["trade_date"])
    for r in rows.values():
        hits = ca.splits_in_period(splits.get(r["symbol"]) or [], start, end)
        ratio = ca.combined_ratio(hits)
        r["split_ratio"] = "、".join(s.ratio_text for s in hits) or None
        r["split_dates"] = [s.date for s in hits]
        # 比为 1（无拆股）时 opening_adjusted 必须与 opening 逐字节相同，
        # 否则「无拆股月」的 residual 会因为一次无意义的乘法换了个表示法
        # （Decimal("4") * Decimal("1") == Decimal("4")，安全；仍显式短路
        # 以免日后 combined_ratio 改成别的形状时静默引入表示法漂移）
        r["opening_adjusted"] = r["opening"] if not hits else r["opening"] * ratio
        r["book_qty"] = r["closing"] + r["late_settled"]
        r["residual"] = (r["opening_adjusted"] + r["buys"] - r["sells"]
                         - r["late_settled"] - r["closing"])
        r["split_caveat"] = (
            f"本期 {r['split_ratio']} 拆股生效日之前另有成交"
            f"（{'、'.join(d.isoformat() for d in pre_split_trades[r['symbol']])}）"
            f"：那些数量同样应按比重整，本哨兵只重整期初数量，residual 不精确"
            if hits and r["symbol"] in pre_split_trades else None)
    return rows


# ── 期初批次（用户裁定：成本基础由解析器产出，不许手抄）──────────

def opening_lots(statement_path, root=DEFAULT_ROOT) -> list:
    """一份月结单 → 期初批次清单（按**期末**持仓 × 期末参考价计价）。

    纯函数、root 无关（`root` 只是科目前缀字符串）、零 I/O 副作用。
    典型用法：拿 **5 月期**单产出 **6 月 1 日**的成本基础。

    返回 `[{symbol, account, name, kind, market, qty, unit_cost, cost, ccy,
    as_of}]`，数值为 `Decimal`、日期为 `datetime.date`。要落 YAML 先过
    `to_yaml_safe()`（Decimal 不是 YAML 原生标量）。
    """
    parsed = parse(statement_path)
    end = parsed["period_end"]
    out = []
    for h in parsed["holdings"]:
        if h["closing"] == 0:
            continue
        qty, px = h["closing"], h["ref_price"]
        out.append({
            "symbol": h["symbol"],
            "account": account_for(h["symbol"], root),
            "name": h["name"],
            "kind": h["asset_class"],
            "market": h["market"],
            "qty": qty,
            "unit_cost": px,
            "cost": (qty * px).quantize(COST_EXP),
            "ccy": h["ccy"],
            "as_of": end,
        })
    out.sort(key=lambda r: r["symbol"])
    return out


def to_yaml_safe(lots) -> list:
    """Decimal → str、date → ISO 串。`yaml.safe_dump` 能直接吃。"""
    out = []
    for r in lots:
        row = {}
        for k, v in r.items():
            if isinstance(v, Decimal):
                row[k] = str(v)
            elif isinstance(v, date):
                row[k] = v.isoformat()
            else:
                row[k] = v
        out.append(row)
    return out


def opening_bean(statement_path, on=None, root=DEFAULT_ROOT,
                 equity="Equity:Opening-Balances", narration=None) -> str:
    """期初建仓分录的 beancount 文本（**机器产出，杜绝手抄**）。

    `on` 缺省 = 结单期末次日（5 月单 → 6 月 1 日，正是用户裁定的成本基础日）。
    """
    lots = opening_lots(statement_path, root)
    if not lots:
        return ""
    parsed_end = lots[0]["as_of"]
    day = on or (parsed_end + timedelta(days=1))
    if isinstance(day, str):
        day = date.fromisoformat(day)
    title = narration or f"众安投资账户期初建仓（成本 = {parsed_end} 参考价公允价值）"
    lines = [f'{day.isoformat()} * "{title}"']
    for r in lots:
        lines.append(f"  {r['account']:<34} {r['qty']} {r['symbol']} "
                     f"{{{r['unit_cost']} {r['ccy']}}}")
    lines.append(f"  {equity}")
    return "\n".join(lines) + "\n"


# ── investment importer ───────────────────────────────────────────

class Importer(BaseImporter):
    def __init__(self, config=None) -> None:
        self.config = config or {}
        self._end = None

    # -- 配置 --
    def _cfg(self):
        return ((self.config.get("importers") or {}).get("za_invest") or {})

    def _root(self):
        return self._cfg().get("account", DEFAULT_ROOT)

    def _cash(self):
        return self._cfg().get("cash_account", DEFAULT_CASH)

    def _income(self):
        return self._cfg().get("income_account", DEFAULT_INCOME)

    def _fees(self):
        return self._cfg().get("fee_account", DEFAULT_FEES)

    def identify(self, filepath: str) -> bool:
        if not str(filepath).lower().endswith(".pdf"):
            return False
        try:
            doc = statement_pdf.open(str(filepath))
        except Exception:
            return False
        try:
            if doc.is_encrypted:
                return False
            text = doc[0].get_text("text")
        finally:
            doc.close()
        # 与 importers/za.py 的银行综合月结单互斥：那份认
        # "CONSOLIDATED MONTHLY STATEMENT"，这份认投资账户抬头
        return MARK_TITLE in text and MARK_BANK in text \
            and "CONSOLIDATED MONTHLY STATEMENT" not in text

    def account(self, filepath: str) -> str:
        return self._root()

    def date(self, filepath: str):
        return self._end

    def extract(self, filepath: str, existing=None):
        parsed = parse(filepath)
        self._end = parsed["period_end"]
        return self.entries(parsed, str(filepath))

    # -- 可独立测试的纯函数 --
    def entries(self, parsed, filepath):
        if "_ledger_root" in self.config or "tails" in self._cfg():
            tails = self._cfg().get("tails") or ()
            if len(tails) != 1 or not re.fullmatch(r"[0-9]{4}", tails[0]):
                raise SourceAccountError("za_invest_account_scope")
            if parsed.get("account_tail") != tails[0]:
                raise SourceAccountError("za_invest_account_mismatch")
        root, cash = self._root(), self._cash()
        income_acct, fee_acct = self._income(), self._fees()
        end = parsed["period_end"]
        out = []

        for w in parsed["warnings"]:
            print(f"[za-invest] {w}", file=sys.stderr)
        print(f"[za-invest] 期间 {parsed['period_start']} — {end}"
              f"（结单日 {parsed['statement_date']}，账号尾号 "
              f"{parsed['account_tail']}）：持仓 {len(parsed['holdings'])} 项、"
              f"交易 {len(parsed['trades'])} 笔、收益费用 "
              f"{len(parsed['income'])} 笔", file=sys.stderr)

        # ── 已确认交易 ──
        for t in parsed["trades"]:
            ccy = t["ccy"]
            if not ccy:
                raise LayoutDriftError(
                    f"{t['trade_date']} 交易所在子表没有声明币种"
                    "（`Currency 币种: XXX` 行不见了）")
            if t["side"] == "SELL":
                # 不伪造成本结转：跳过并告警，期末数量断言会当场暴露缺口
                print(f"[za-invest] {t['trade_date']} 卖出 {t['symbol']} "
                      f"{t['qty']} 未自动入账——结单不给成本基础，批次结转要看"
                      f"会计政策。期末数量断言会失败，请手动记一笔后重跑",
                      file=sys.stderr)
                parsed["warnings"].append(
                    f"{t['trade_date']} 卖出 {t['symbol']} 未入账（需手动记账）")
                continue
            fees = t["commission"] + t["platform_fee"]
            net = t["settlement"] - fees
            if t["amount"] != t["settlement"]:
                print(f"[za-invest] {t['trade_date']} {t['symbol']}：交易金额 "
                      f"{t['amount']} 与交收金额 {t['settlement']} 不等"
                      f"（费用 {fees}）——真单里两者一向相等，请复核口径",
                      file=sys.stderr)
            unit_cost = (net / t["qty"]).quantize(UNIT_COST_EXP)
            meta = data.new_metadata(filepath, 0)
            meta["payment_method"] = "ZA Invest"
            meta["settlement_date"] = t["settle_date"]
            meta["unit_price"] = t["unit_price"]
            postings = [data.Posting(
                account_for(t["symbol"], root),
                amount.Amount(t["qty"], t["symbol"]),
                data.CostSpec(unit_cost, None, ccy, None, None, False),
                None, None, None)]
            if fees:
                postings.append(data.Posting(
                    fee_acct, amount.Amount(fees, ccy), None, None, None, None))
            postings.append(data.Posting(
                cash, amount.Amount(-t["settlement"], ccy),
                None, None, None, None))
            out.append(data.Transaction(
                meta=meta, date=t["trade_date"], flag="*", payee="ZA Bank",
                narration=f"买入 {t['name']}", tags={"za-invest"},
                links=data.EMPTY_SET, postings=postings))

        # ── 收益及费用 ──
        for r in parsed["income"]:
            meta = data.new_metadata(filepath, 0)
            meta["payment_method"] = "ZA Invest"
            if r["symbol"]:
                meta["symbol"] = r["symbol"]
            if r.get("remark"):
                meta["remark"] = r["remark"]
            for k in ("tax_rate", "gross_per_share", "net_per_share"):
                if r[k] is not None:
                    meta[k] = r[k]
            is_income = ("Dividend" in r["description"]
                         or "股息" in r["description"]
                         or "Interest" in r["description"])
            if not is_income and r.get("event_label"):
                meta[ZAINV_LABEL] = r["event_label"]
                meta[ZAINV_INCOME] = income_acct
                if r["quantity"] is not None and r.get("bonus_share"):
                    meta[ZAINV_QUANTITY] = r["quantity"]
            if is_income:
                other, flag, tags = income_acct, "*", {"za-invest"}
            else:
                # 见过的真单里这一段只有现金股息。别的形态不猜方向：
                # 打 confirmation-needed 进审核队列（同 kraken 的未知类型处置）
                other, flag = fee_acct, "!"
                tags = {"za-invest", "confirmation-needed"}
                print(f"[za-invest] {r['date']} 收益费用段出现非股息条目"
                      f"（{r['description'][:40]}），按费用暂记并待复核",
                      file=sys.stderr)
            out.append(data.Transaction(
                meta=meta, date=r["date"], flag=flag, payee="ZA Bank",
                narration=r.get("title") or r["description"], tags=tags,
                links=data.EMPTY_SET,
                postings=[
                    data.Posting(cash, amount.Amount(r["amount"], r["ccy"]),
                                 None, None, None, None),
                    data.Posting(other, None, None, None, None, None),
                ]))

        # ── 月末参考价（与 prices.bean 同一条消费路径）──
        for h in parsed["holdings"]:
            if h["closing"] == 0 and h["opening"] == 0:
                continue
            out.append(data.Price(
                data.new_metadata(filepath, 0), end, h["symbol"],
                amount.Amount(h["ref_price"], h["ccy"])))

        # ── 期末数量断言（含本期跨期结算修正）──
        for sym, r in sorted(reconcile(parsed).items()):
            if r["residual"] != 0:
                # 期初一项按拆股重整后的数报（`opening_adjusted`）：拆股月
                # 若还照原始期初报，人看到的算式自己就不成立
                opening = (f"期初 {r['opening']} × {r['split_ratio']} = "
                           f"{r['opening_adjusted']}" if r.get("split_ratio")
                           else f"期初 {r['opening']}")
                print(f"[za-invest] {sym} 数量不守恒：{opening} + 买 "
                      f"{r['buys']} − 卖 {r['sells']} − 跨期结算 "
                      f"{r['late_settled']} − 期末 {r['closing']} = "
                      f"{r['residual']}（多为上期跨期结算的尾巴，"
                      f"若非如此即版式或口径变了；本月若有拆股而这里没写"
                      f"比例，是调用方没把 splits 传进 reconcile()）",
                      file=sys.stderr)
            if r.get("split_caveat"):
                print(f"[za-invest] {sym} {r['split_caveat']}",
                      file=sys.stderr)
            if r["book_qty"] == 0:
                continue
            out.append(data.Balance(
                data.new_metadata(filepath, 0), end + timedelta(days=1),
                account_for(sym, root),
                amount.Amount(r["book_qty"], sym), None, None))
        if parsed.get(ZA_INVEST_PROOF):
            for entry in out:
                entry.meta[ZA_INVEST_PROOF] = parsed[ZA_INVEST_PROOF]
        return out
