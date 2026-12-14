import re
import sys
import typing


# 兼容"中国银行储蓄卡(1234)"与"VISA(1234)"/"MASTERCARD(1234)"等国际卡样式
card_tail_pattern = re.compile(
    r".*(?:银行|VISA|MASTERCARD|JCB).*?\(([0-9]{4})\)", re.IGNORECASE)
common_date_pattern = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2})")

# a map from currency name(chinese) to currency code(ISO 4217)
currency_code_map = {
    "人民币": "CNY",
    "港币": "HKD",
    "澳门元": "MOP",
    "美元": "USD",
    "日元": "JPY",
    "韩元": "KRW",
    "欧元": "EUR",
    "英镑": "GBP",
    "加拿大元": "CAD",
    "澳大利亚元": "AUD",
}

SAME_AS_NARRATION = object()


class BillDetailMapping(typing.NamedTuple):
    # used to match an item's narration
    narration_keywords: typing.Optional[list[str]] = None
    # used to match an item's payee
    payee_keywords: typing.Optional[list[str]] = None
    # destination account (None means not specified)
    destination_account: typing.Optional[str] = None
    # tags to append in bill item
    additional_tags: typing.Optional[list[str]] = None
    # other metadata to append in bill
    additional_metadata: typing.Optional[dict[str, object]] = None
    # priority (larger means higher priority, 0 means lowest)
    priority: int = 0
    # match logic ("OR" or "AND")
    match_logic: str = "OR"

    def canonicalize(self):
        tags = set(self.additional_tags) if self.additional_tags else set()
        metadata = self.additional_metadata.copy() if self.additional_metadata else {}
        return self.destination_account, metadata, tags, self.priority

    def match(
        self, desc: str, payee: str
    ) -> tuple[typing.Optional[str], dict[str, object], set[str], int]:
        assert self.match_logic == "OR" or self.match_logic == "AND"

        # match narration first
        narration_match = False
        if desc is not None and self.narration_keywords is not None:
            for keyword in self.narration_keywords:
                if keyword in desc:
                    narration_match = True
                    break

        # then try payee
        payee_match = False
        if payee is not None and self.payee_keywords is not None:
            keywords = (
                self.narration_keywords
                if self.payee_keywords is SAME_AS_NARRATION
                else self.payee_keywords
            )
            for keyword in keywords:
                if keyword in payee:
                    payee_match = True
                    break

        if self.match_logic == "OR" and (narration_match or payee_match):
            return self.canonicalize()
        elif self.match_logic == "AND" and narration_match and payee_match:
            return self.canonicalize()
        return None, {}, set(), 0


def match_card_tail(src):
    assert type(src) == str
    m = card_tail_pattern.match(src)
    return m[1] if m else None


def open_pdf(config, name):
    from core.adapters import statement_pdf

    doc = statement_pdf.open(name)
    if doc.is_encrypted:
        for password in config["pdf_passwords"]:
            # 成功即停：mupdf 的 authenticate 每次都会按「本次口令」重算解密密钥，
            # 后一条错口令会把前一条对的密钥覆盖掉（而 PyMuPDF 的 is_encrypted
            # 只在成功时被清、失败不回写，所以事后看不出来，页面文本却已是乱码）。
            # 库里 [旧, 新] 并存时，旧口令能开的 PDF 必须在这里就停手。
            if doc.authenticate(password):
                break
        if doc.is_encrypted:
            return None
    return doc


def find_account_by_card_number(config, card_number):
    if isinstance(card_number, int):
        card_number = str(card_number)
    for prefix, accounts in config["card_accounts"].items():
        for bank, numbers in accounts.items():
            if card_number in numbers:
                return f"{prefix}:{bank}:{card_number}"

    return None


def match_destination_and_metadata(config, desc, payee):
    account = None
    mapping = None
    priority = 0
    metadata = {}
    tags = set()

    # merge all possible results
    for m in config["detail_mappings"]:
        _mapping: BillDetailMapping = m
        new_account, new_metadata, new_tags, new_priority = _mapping.match(desc, payee)
        # check compatibility
        if account is None or new_priority > priority:
            account, mapping, priority = new_account, m, new_priority
        elif new_account is not None and new_priority == priority:
            if new_account.startswith(account):
                # new account is deeper than or equal to current account
                account, mapping = new_account, m
            elif not account.startswith(new_account):
                my_warn(
                    f"""Conflict destination accounts found for narration {desc} and payee {payee}:
Old account {account} from {mapping}
New account {new_account} from {m}

""",
                    0,
                    "",
                )

        metadata.update(new_metadata)
        tags.update(new_tags)

    return account, metadata, tags


def match_currency_code(currency_name):
    return (
        currency_code_map[currency_name] if currency_name in currency_code_map else None
    )


def unknown_account(config, expense) -> str:
    return (
        config["unknown_expense_account"]
        if expense
        else config["unknown_income_account"]
    )


def in_blacklist(config, narration):
    for b in config["importers"]["card_narration_whitelist"]:
        if b in narration:
            return False
    for b in config["importers"]["card_narration_blacklist"]:
        if b in narration:
            return True
    return False


# ---------------------------------------------------------------------------
# 本地补丁（B-54 第一件，2026-10-13）：xlsx 的 openpyxl-only 回退。
#
# CsvOrXlsxImporter 原本要求 pandas 与 openpyxl 同时在场（pd.read_excel →
# to_csv）。绿色包为瘦身排除了 pandas（packaging/build_portable.py 自述，
# 60 MB），于是微信 xlsx 在绿色包里识别静默失败（stderr 一行 WARNING）。
# 这里用 openpyxl 复刻 `pd.read_excel(path).to_csv(index=False)` 的输出——
# **逐字节相同**是硬要求：下游（微信 importer 按 CSV 行解析、metadata 正则
# 吃 full_content）拿到的必须是同一份文本，绿色包与开发环境才是同一个解析器。
# pandas 在场时调用方仍走 pandas，本函数不参与（行为逐字节不变）。
#
# 复刻的 pandas 行为（openpyxl 读取器 + python 解析器 + CSV 写出）：
#   · 读：read_only/data_only/keep_links=False 打开首张表；空单元格 → ""，
#     错误单元格 → NA，数值单元格整数值 → int、否则 float；行尾空格修剪、
#     末尾空行修剪、短行补 "" 到最宽；
#   · 解析：首行作表头（空表头 → "Unnamed: i"，重名按 pandas 的避让规则
#     改成 "x.1"/"x.2"…）；空白行不丢（实测 pandas 读 xlsx 不丢）；STR_NA_VALUES
#     里的字符串 → NA；列类型推断：全数值（含数值字符串）→ int/float 列，
#     全 datetime → 日期时间列（全零点只出日期），其余对象列逐值原样；
#   · 写：csv.writer（QUOTE_MINIMAL、`"` 引号、行尾 os.linesep），NA → ""。
# 超出上述范围的形态（布尔与数值混列、时长单元格等）不保证同字节——微信
# 账单不会出现，回退路径也只为它而设；测试对拎真实形态与边角形态。
# ---------------------------------------------------------------------------

_PANDAS_STR_NA = frozenset({
    "", "#N/A", "#N/A N/A", "#NA", "-1.#IND", "-1.#QNAN", "-NaN", "-nan",
    "1.#IND", "1.#QNAN", "<NA>", "N/A", "NA", "NULL", "NaN", "None", "n/a",
    "nan", "null"})
_NUMSTR_INT = re.compile(r"[+-]?[0-9]+")
_NUMSTR_FLOAT = re.compile(
    r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
    r"|[+-]?(?:inf|infinity)", re.IGNORECASE)


class _XlsxNA:
    """错误单元格 / NA 字符串的统一占位（pandas 里是 NaN）。"""

    __slots__ = ()


_XNA = _XlsxNA()


def _xlsx_cell(cell):
    from openpyxl.cell.cell import TYPE_ERROR, TYPE_NUMERIC

    if cell.value is None:
        return ""
    if cell.data_type == TYPE_ERROR:
        return _XNA
    if cell.data_type == TYPE_NUMERIC:
        val = int(cell.value)
        if val == cell.value:
            return val
        return float(cell.value)
    return cell.value


def _xlsx_is_na(v):
    if v is _XNA:
        return True
    if isinstance(v, float) and v != v:
        return True
    return isinstance(v, str) and v in _PANDAS_STR_NA


def _xlsx_numeric(v):
    """pandas maybe_convert_numeric 口径：('int', n) / ('float', x) / None。"""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return ("int", v)
    if isinstance(v, float):
        return ("float", v)
    if isinstance(v, str):
        if _NUMSTR_INT.fullmatch(v):
            return ("int", int(v))
        if _NUMSTR_FLOAT.fullmatch(v):
            return ("float", float(v))
    return None


def _xlsx_column(values):
    """一列（不含表头）→ 写出用的值列表（NA 已换成 ""）。"""
    import datetime as _dt

    na = [_xlsx_is_na(v) for v in values]
    live = [v for v, n in zip(values, na) if not n]
    if not live:
        return ["" for _ in values]
    nums = [_xlsx_numeric(v) for v in live]
    if all(x is not None for x in nums):
        it = iter(nums)
        if not any(na) and all(k == "int" for k, _ in nums):
            return [str(next(it)[1]) for _ in values]
        return ["" if n else repr(float(next(it)[1])) for n in na]
    if all(isinstance(v, _dt.datetime) for v in live):
        if all(v.time() == _dt.time(0) and v.tzinfo is None for v in live):
            fmt = lambda v: v.strftime("%Y-%m-%d")  # noqa: E731
        elif any(v.microsecond % 1000 for v in live):
            fmt = lambda v: v.strftime("%Y-%m-%d %H:%M:%S.%f")  # noqa: E731
        elif any(v.microsecond for v in live):
            fmt = lambda v: (v.strftime("%Y-%m-%d %H:%M:%S")  # noqa: E731
                             + f".{v.microsecond // 1000:03d}")
        else:
            fmt = lambda v: v.strftime("%Y-%m-%d %H:%M:%S")  # noqa: E731
        return ["" if n else fmt(v) for v, n in zip(values, na)]
    return ["" if n else v for v, n in zip(values, na)]


def xlsx_to_csv_text(path):
    """openpyxl-only：等价于 `pd.read_excel(path).to_csv(index=False)`。

    openpyxl 缺席时抛 ImportError（调用方据此打既有的 WARNING 行）。
    """
    import csv
    import io
    import os

    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True,
                                keep_links=False)
    try:
        ws = wb.worksheets[0]
        if wb.read_only:
            ws.reset_dimensions()
        data, last = [], -1
        for i, row in enumerate(ws.rows):
            conv = [_xlsx_cell(c) for c in row]
            while conv and isinstance(conv[-1], str) and conv[-1] == "":
                conv.pop()
            if conv:
                last = i
            data.append(conv)
        data = data[: last + 1]
    finally:
        wb.close()

    if data:
        width = max(len(r) for r in data)
        if min(len(r) for r in data) < width:
            data = [r + [""] * (width - len(r)) for r in data]

    buf = io.StringIO()
    w = csv.writer(buf, lineterminator=os.linesep, delimiter=",",
                   quotechar='"', quoting=csv.QUOTE_MINIMAL,
                   doublequote=True, escapechar=None)
    if not data:
        w.writerow([""])
        return buf.getvalue()

    header, rows = data[0], data[1:]
    unnamed = [i for i, h in enumerate(header)
               if isinstance(h, str) and h == ""]
    names = [f"Unnamed: {i}" if i in unnamed else h
             for i, h in enumerate(header)]
    # 重名改名：照抄 pandas python 解析器 `_infer_columns` 的循环（先有名列、
    # 后 Unnamed 列；改出来的名字若已被别的列占用就继续往后数）
    counts = {}
    for i in [i for i in range(len(names)) if i not in unnamed] + unnamed:
        col = old = names[i]
        cur = counts.get(col, 0)
        if cur > 0:
            while cur > 0:
                counts[old] = cur + 1
                col = f"{old}.{cur}"
                if col in names:
                    cur += 1
                else:
                    cur = counts.get(col, 0)
        names[i] = col
        counts[col] = cur + 1
    w.writerow(["" if h is _XNA else h for h in names])

    cols = [_xlsx_column([r[j] for r in rows]) for j in range(len(header))]
    for i in range(len(rows)):
        w.writerow([c[i] for c in cols])
    return buf.getvalue()


def my_assert(cond, msg, lineno, row):
    assert cond, f"{msg} on line {lineno}:\n{row}"


def my_warn(msg, lineno, row):
    print(f"WARNING: {msg} on line {lineno}:\n{row}\n", file=sys.stderr)
