"""汇丰 One 月结单 PDF 解析器。

- HKD 主账户段 + Foreign Currency Savings 段（CCY 列标币种），同记一个账户的多币种
- 跨币种绑卡消费（WEIXIN* 等）以本结单为记账主来源（金额、汇率为实扣）
- 保留全部银行资金流水；有对侧证据的 ZA→汇丰重复由 core.matching 折叠
- 结单期末余额自动生成 balance 断言（结单日次日）；期初仍打印 stderr 供 opening.bean
- 卡消费的商户串清洗进 payee、外币原值与汇率进 meta，narration 保持结单原串
  （见下方「商户串清洗」一节）
"""









from core.contracts.importer_versions import IMPORTER_VERSIONS

VERSION = IMPORTER_VERSIONS["hsbc"]

import re
import sys
from datetime import datetime, timedelta

from core.adapters import statement_pdf
from core.journal.core import amount, data
from core.journal.core.number import D
from importers.ingestion import Importer as BaseImporter

from importers import PAYEE_RAW_META
from importers.bank_transfers import incoming_transfer, own_target, wise_transfer

DAY_RE = re.compile(r"^\d{1,2}$")
CCY_RE = re.compile(r"^[A-Z]{3}$")
STMT_DATE_RE = re.compile(r"^(\d{1,2}) ([A-Z][a-z]+) (\d{4})$")
MONTHS = {
    "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
    "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
}
MONTHS_FULL = {
    "January": 1, "February": 2, "March": 3, "April": 4, "May": 5, "June": 6,
    "July": 7, "August": 8, "September": 9, "October": 10, "November": 11,
    "December": 12,
}

# 列边界（PDF 坐标，页宽约 595）
X_DETAIL_MIN = 100
X_DEPOSIT_MIN = 340
X_WITHDRAW_MIN = 400
X_BALANCE_MIN = 470


































_SPEND_PREFIX_RES = (
    re.compile(r"^MDC P (?P<rest>.+)$"),
    re.compile(r"^REFUND P (?P<rest>.+)$"),
    re.compile(r"^POS MDC \(\d{2}[A-Z]{3}\d{2}\)P (?P<rest>.+)$"),
)
_FX_TAIL_RE = re.compile(
    r"^(?P<merchant>.*\S)\s+(?P<ccy>[A-Z]{3})"
    r"(?P<amt>(?:\d{1,3}(?:,\d{3})+|\d*)\.\d{2})\s+(?P<rate>\d+\.\d+)RT$"
)

CHANNEL_CN = (("WEIXIN*", "微信支付"), ("ALIPAY*", "支付宝"))


def clean_merchant(narration):
    """结单原串 → `(payee, fx)`。

    `payee`：清洗后的商户名；认不出的形态返回 None（调用方维持 payee 为空）。
    `fx`：`{"fx_amount", "fx_ccy", "fx_rate"}`（Decimal 字符串），没有外币
    尾段时为 None。只在认出了前缀的行上才认尾段（宁窄勿宽）。
    """
    text = (narration or "").strip()
    for rx in _SPEND_PREFIX_RES:
        m = rx.match(text)
        if m:
            break
    else:
        return None, None
    rest = m["rest"].strip()
    fx = None
    t = _FX_TAIL_RE.match(rest)
    if t:
        rest = t["merchant"].strip()
        fx = {
            "fx_amount": str(D(t["amt"].replace(",", ""))),
            "fx_ccy": t["ccy"],
            "fx_rate": str(D(t["rate"])),
        }
    for raw, cn in CHANNEL_CN:
        if rest.startswith(raw) and rest[len(raw):].strip():
            rest = f"{cn}·{rest[len(raw):].strip()}"
            break
    return (rest or None), fx


def cluster_lines(words):
    """把 (x0,y0,x1,y1,word,...) 聚成行：按 y 排序，间距 <3 归同一行"""
    rows = []
    for w in sorted(words, key=lambda w: (w[1], w[0])):
        if rows and abs(w[1] - rows[-1][0]) < 3:
            rows[-1][1].append(w)
        else:
            rows.append([w[1], [w]])
    return [sorted(r[1], key=lambda w: w[0]) for r in rows]


class Importer(BaseImporter):
    def __init__(self, config) -> None:
        self.config = config
        self.end = None

    def identify(self, filepath: str) -> bool:
        if not filepath.lower().endswith(".pdf"):
            return False
        try:
            doc = statement_pdf.open(filepath)
        except Exception:
            return False
        if doc.is_encrypted:
            return False
        text = doc[0].get_text("text")
        return "Hongkong and Shanghai Banking" in text and "HSBC One" in text

    def account(self, filepath: str) -> str:
        from core.statement_ownership import statement_account
        return statement_account(self.config, "hsbc", filepath, self.config["importers"]["hsbc_pdf"]["account"])

    def date(self, filepath: str):
        return self.end

    def extract(self, filepath: str, existing=None):
        cfg_account = self.account(filepath)
        # 实例层（core/instance_config）：没有、或不止一个汇丰实例时为空——
        # 明确报错，不再像占位年代那样静默记进不存在的科目（坑 188）
        assert cfg_account, ("判不出这份汇丰结单记进哪个账户："
                             "资产来源里没有汇丰账户，或有不止一个")
        doc = statement_pdf.open(filepath)

        # 姓名不证明资金来自另一份已导入的账单，不能据此丢弃银行事实。
        stmt_date = None
        first_text = doc[0].get_text("text").splitlines()
        for line in first_text:
            line = line.strip()
            if stmt_date is None and (m := STMT_DATE_RE.match(line)):
                if m[2] in MONTHS_FULL:
                    stmt_date = datetime(
                        int(m[3]), MONTHS_FULL[m[2]], int(m[1])
                    ).date()
        assert stmt_date, "无法从结单解析出 statement date"
        self.end = stmt_date

        entries = []
        openings, closings, running = {}, {}, {}
        active_currencies = set()
        # 外币段最近一次出现的币种（跨页延续用，见下方表头分支）
        last_fx_ccy = None

        for page in doc:
            in_table = False
            fx_mode = False
            currency = "HKD"
            cur_date = None
            pending = []

            for row in cluster_lines(page.get_text("words")):
                texts = [w[4] for w in row]
                joined = " ".join(texts)

                if "Foreign Currency Savings" in joined:
                    fx_mode = True
                    currency = last_fx_ccy
                    in_table = False
                    continue
                if (
                    "Date" in texts and "Deposit" in texts
                    and "Withdrawal" in texts and "Balance" in texts
                ):
                    in_table = True
                    pending = []





                    if "CCY" in texts and not fx_mode:
                        fx_mode = True
                        currency = last_fx_ccy
                    continue
                if joined.startswith("Total Relationship"):
                    in_table = False
                    continue
                if not in_table:
                    continue

                # 逐词分类
                day = mon = None
                details = []
                words, amounts = statement_pdf.cash_columns(
                    row, X_DEPOSIT_MIN, (X_WITHDRAW_MIN, X_BALANCE_MIN))
                deposit, withdraw, balance = [D(v) if v is not None else None for v in amounts]
                for x0, _, _, _, word, *_ in words:
                    if x0 < X_DETAIL_MIN:
                        if fx_mode and CCY_RE.match(word):
                            currency = last_fx_ccy = word
                        elif DAY_RE.match(word):
                            day = int(word)
                        elif word[:3] in MONTHS:
                            mon = MONTHS[word[:3]]
                    else:
                        details.append(word)
                if not currency and any(v is not None for v in amounts):
                    raise statement_pdf.StatementPDFError("汇丰外币结单缺少可核实的币种。")

                if day and mon:
                    year = stmt_date.year - 1 if mon > stmt_date.month else stmt_date.year
                    cur_date = datetime(year, mon, day).date()

                detail_text = " ".join(details)
                if "B/F BALANCE" in detail_text:
                    if deposit is not None or withdraw is not None:
                        raise statement_pdf.StatementPDFError("汇丰期初结余列错位。")
                    if balance is not None:
                        openings[currency] = (cur_date, balance)
                        running.setdefault(currency, balance)
                    pending = []
                    continue

                if details:
                    pending.append(detail_text)
                if deposit is None and withdraw is None:
                    if balance is not None and (pending or running.get(currency) != balance):
                        raise statement_pdf.StatementPDFError("汇丰结余行缺少明确的交易金额。")
                    continue
                active_currencies.add(currency)
                delta = deposit if deposit is not None else -withdraw
                if currency in running:
                    running[currency] += delta
                if balance is not None:
                    if currency in running and running[currency] != balance:
                        raise statement_pdf.StatementPDFError("汇丰流水与结余不符。")
                    running[currency] = balance
                    closings[currency] = (cur_date, balance)
                else:
                    closings.pop(currency, None)

                # 一笔交易闭合
                narration = " ".join(pending).strip()
                pending = []
                from importers.rules import classify

                payee, fx = clean_merchant(narration)
                units = amount.Amount(delta, currency)
                if deposit is not None:
                    if "CASH REBATE" in narration:
                        other = "Income:HK:CashRebate"
                    else:
                        other = classify(
                            self.config, narration, payee or "",
                            "Income:Uncategorized",
                            month=cur_date.strftime("%Y-%m"), direction="in",
                        )
                else:
                    other = classify(
                        self.config, narration, payee or "",
                        "Expenses:Uncategorized",
                        month=cur_date.strftime("%Y-%m"), direction="out",
                    )

                meta = data.new_metadata(filepath, 0)
                meta["payment_method"] = "HSBC One"
                if deposit is None and withdraw > 0 and payee is None:
                    if wise_transfer(narration):
                        meta["transfer_recipient"] = "wise"
                        other = "Expenses:Uncategorized"
                    elif target := own_target(narration, cfg_account, self.config.get("bank_references", {}),
                                              providers=self.config.get("bank_providers")):
                        meta["own_transfer_target"] = target
                        other = "Expenses:Uncategorized"
                elif withdraw is None and deposit > 0 and incoming_transfer(narration):
                    meta["bank_transfer_receipt"] = True
                if payee is not None:
                    # 账单原文的对方栏（空）——条目 id 按它算，见本模块
                    # 「商户串清洗」一节与 core/queue.txn_id
                    meta[PAYEE_RAW_META] = ""
                if fx:
                    meta.update(fx)
                entries.append(
                    data.Transaction(
                        meta=meta,
                        date=cur_date,
                        flag="*",
                        payee=payee,
                        narration=narration,
                        tags=set(),
                        links=data.EMPTY_SET,
                        postings=[
                            data.Posting(cfg_account, units, None, None, None, None),
                            data.Posting(other, None, None, None, None, None),
                        ],
                    )
                )

        for ccy, (d, bal) in openings.items():
            print(f"[汇丰期初] {d} {ccy} {bal}（供 opening.bean 使用）", file=sys.stderr)
            if ccy not in active_currencies:
                closings.setdefault(ccy, (d, bal))
        for ccy, (d, bal) in sorted(closings.items()):
            print(f"[汇丰期末] {d} {ccy} {bal} → 自动断言 {stmt_date + timedelta(days=1)}",
                  file=sys.stderr)
            entries.append(
                data.Balance(
                    data.new_metadata(filepath, 0),
                    stmt_date + timedelta(days=1),
                    cfg_account,
                    amount.Amount(bal, ccy),
                    None,
                    None,
                )
            )

        return entries
