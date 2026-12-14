"""Filename and month contracts shared by source observation and parsing."""
import re
from datetime import date
from pathlib import PurePath, PurePosixPath, PureWindowsPath


WISE_ORIGINAL_CURRENCY_PATH = "evidence/wise-original-currency.yaml"
WISE_FUNDING_RECORDS_PATH = 'evidence/wise-funding.yaml'
WISE_FUNDING_CSV_GLOB = 'imports/*/wise-funding-*.csv'
WISE_UNVERIFIED_PREFIX = '@wise_funding/csv_unverified/'
WISE_STATEMENT_CHANNEL = "wise_statement"

API_FILES = {"wise": "transferwise.yaml", "ibkr": "ibkr.yaml", "kraken": "kraken.yaml"}
BALANCE_BASIS_META = "balance_basis"
BALANCE_API_SNAPSHOT = "api-call-time"
BALANCE_DERIVED = "derived-from-flows"
BALANCE_WISE_STATEMENT = "wise-period-statement"

SOURCE_WECHAT_BILL = "wechat_bill"
SOURCE_ALIPAY_BILL = "alipay_bill"
WECHATHK_SHOTS = "wechathk_shots"

CREDENTIAL_EXT = {".yaml", ".yml", ".pem", ".key", ".p12", ".pfx", ".env",
                  ".pkcs12", ".jks"}

TRANSIENT_SOURCE_SUFFIXES = (".part", ".tmp")

WINDOWED = frozenset({"alipay_cn", "wechat", "boc", "alipayhk", "za",
                      "za_invest", "demo_csv"})

# 写 [0-9] 而不是 \d：Python 的 \d 匹配全角数字（坑 31）
FILENAME_RE = re.compile(
    r"^wechathk-([0-9]{4}-[0-9]{2})-([0-9]{1,2})\.(png|jpg|jpeg)$", re.I)
_STATEMENT_DAY = r"([0-9]{4}-[0-9]{2}-[0-9]{2})"
_WISE_STATEMENTS = (
    re.compile(rf"statement_[0-9]+_[A-Z]{{3}}_{_STATEMENT_DAY}_{_STATEMENT_DAY}\.csv", re.I | re.ASCII),
    re.compile(rf"statement_{_STATEMENT_DAY}_{_STATEMENT_DAY}_csv\.zip", re.I | re.ASCII),
)


def wise_statement_period(name):
    """Inclusive dates from an untouched, provider-named Wise export."""
    for pattern in _WISE_STATEMENTS:
        if match := pattern.fullmatch(str(name)):
            try:
                start, end = map(date.fromisoformat, match.groups())
            except ValueError:
                return None
            return (start, end) if start <= end else None
    return None


def window(month):
    """`(月初, 次月 1 日)`。"""
    y, m = (int(x) for x in str(month).split("-"))
    start = date(y, m, 1)
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return start, nxt


def shot_month(name):
    m = FILENAME_RE.match(source_file_basename(name))
    return m.group(1) if m else None


def with_sources(txns, sections):
    """给每笔交易标上来源账单文件：`[(来源文件名, Transaction), ...]`。

    判据是 `meta.lineno` 落在哪一节之后。节头之前的交易（不该有）与拿不到
    行号的交易一律标空来源，跨源配对够不着它们。
    """
    out = []
    for e in txns:
        ln = (e.meta or {}).get("lineno") or 0
        src = ""
        for start, name in sections:
            if start <= ln:
                src = name
            else:
                break
        out.append((src, e))
    return out


def source_file_basename(value, *, windows=None):
    """Interpret the filename without looking at the filesystem."""
    if windows is None:
        path_type = PurePath
    else:
        path_type = PureWindowsPath if windows else PurePosixPath
    return path_type(str(value)).name


def alipayhk_report_name(month):
    return f"review/{month}-alipayhk.yaml"


def wallet_filename(name):
    match = re.fullmatch(r'(alipay_cn|wechat|alipayhk)-wallet-(acct-[0-9]{4,})-([0-9]{4}-[0-9]{2})\.(csv|xlsx|pdf)',
                         str(name),flags=re.IGNORECASE)
    if not match:
        return None
    return dict(channel=match[1].lower(),account_id=match[2].lower(),month=match[3],ext='.'+match[4].lower())
