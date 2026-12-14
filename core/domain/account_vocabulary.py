"""Ledger account taxonomy and names shared by registration and reporting."""
import re
from collections import Counter
from functools import lru_cache
from hashlib import blake2s

from core.journal.core.data import Open


ROOT_CN = {"Assets": "资产", "Liabilities": "负债", "Equity": "权益",
           "Income": "收入", "Expenses": "费用"}

ACCUM_DEP_L1 = "累计折旧"
RECEIVABLE_CN_L1 = "其他应收款"
PAYABLE_CN_L1 = "其他应付款"
CREDIT_CARD = "credit_card"
PREPAYMENT_CN_L1 = "预付账款"
CARD_AUTHORIZATIONS = "Assets:Clearing:CardAuthorizations"
UNCATEGORIZED = ("Expenses:Uncategorized", "Income:Uncategorized")
MARKET_ASSET_GROUPS = frozenset(("交易性金融资产", "无形资产"))
_USER_PARTY_LIABILITY = re.compile(r"Liabilities:User:U[0-9]{4,}")
_USER_PARTY_ASSET = re.compile(r"Assets:User:U[0-9]{4,}")
LEGACY_HUABEI_ACCOUNT = "Liabilities:CN:Huabei"
LEGACY_MONTHLY_PAYMENT_ACCOUNT = "Liabilities:CN:DouyinMonthly"
LEGACY_LINGQIANTONG_ACCOUNT = "Assets:CN:WeChat:LingQianTong"


@lru_cache(maxsize=128)
def legal_tender(day):
    """Dated CLDR legal tender, excluding non-tender commodities and placeholders."""
    from babel.core import get_global
    from babel.numbers import get_territory_currencies
    return frozenset(code for territory in get_global("territory_currencies")
                     for code in get_territory_currencies(territory, day, tender=True))


def ordinary_counter_group(account, cn_l1):
    ""
    return (
        account.startswith("Assets:") and account != CARD_AUTHORIZATIONS and cn_l1 == RECEIVABLE_CN_L1
        or _USER_PARTY_LIABILITY.fullmatch(account) is not None and cn_l1 == PAYABLE_CN_L1
    )


def ordinary_counter_leaf(row):
    return (ordinary_counter_group(row["account"], row.get("cn_l1")) and bool(row.get("cn_l2"))
            and row.get("account_product") not in ("credit", CREDIT_CARD)
            and not any(row.get(key) for key in ("structural", "technical", "source_owned")))


def historical_counterparty_leaf(row):
    ""
    account = row["account"]
    return (ordinary_counter_leaf(row) and not row.get("counterparty_unified")
            and (account.startswith("Liabilities:") or _USER_PARTY_ASSET.fullmatch(account) is not None))


def counterparty_identities(rows):
    ""
    ordinary = {account: row for account, row in rows.items() if ordinary_counter_leaf(row)}
    links = {}
    for account, row in ordinary.items():
        primary = row.get("counterparty_primary")
        explicit = row.get("counterparty_link_explicit") is True
        if (isinstance(primary, str) and primary != account and primary.startswith("Assets:")
                and primary in ordinary and ordinary[primary].get("counterparty_unified") is True
                and (historical_counterparty_leaf(row) if explicit else account.startswith("Liabilities:"))):
            links.setdefault(primary, []).append(account)
    aliases = {}
    for primary, members in links.items():
        old_members = [account for account in members if ordinary[account].get("counterparty_link_explicit") is not True]

        if len(old_members) <= 1:
            aliases.update({account: primary for account in members})
    result = {}
    for account, row in ordinary.items():
        primary = aliases.get(account, account)
        owner = ordinary[primary]
        unified = owner.get("counterparty_unified") is True
        name = owner.get("counterparty_name") if unified else None
        name = name if isinstance(name, str) and name.strip() else owner["cn_l2"]
        origin = "unified" if unified else "receivable" if account.startswith("Assets:") else "payable"
        qualifier = {"receivable": "原应收", "payable": "原应付"}.get(origin)
        note = counter_note(owner.get("counterparty_detail"))
        result[account] = {
            "account": primary, "name": name, "counter_origin": origin,
            "counter_label": f"{name}（{note or qualifier}）" if note or qualifier else name,
            **({"counter_primary": primary} if account in aliases else {}),
        }
    owners = {account: identity for account, identity in result.items() if account == identity["account"]}
    homonyms = Counter(identity["name"] for identity in owners.values())
    labels = Counter(identity["counter_label"] for identity in owners.values())
    suffixes = Counter((identity["counter_label"], account.split(":")[-1])
                       for account, identity in owners.items())
    for account, identity in owners.items():
        base_label = label = identity["counter_label"]
        if labels[label] > 1:
            # No usable distinction in the declarations. This short reference is
            # display only; neither its value nor the name is a grouping key.
            leaf = account.split(":")[-1]
            reference = (leaf if suffixes[(label, leaf)] == 1 and not labels[f"{label}（{leaf}）"]
                         else blake2s(account.encode(), digest_size=4).hexdigest())
            label = f"{label}（{reference}）"
        identity["counter_label"] = label
        identity["counter_display"] = (label if counter_note(ordinary[account].get("counterparty_detail"))
                                       or homonyms[identity["name"]] > 1
                                       or (base_label != identity["name"] and labels[identity["name"]])
                                       else identity["name"])
    for alias, primary in aliases.items():
        side = "历史应付" if alias.startswith("Liabilities:") else "历史应收"
        result[alias]["counter_label"] = f'{owners[primary]["counter_label"]}（{side}）'
        result[alias]["counter_display"] = owners[primary]["counter_display"]
    return result


def counter_note(value):
    return value.strip() if isinstance(value, str) else ""


def counter_account_option(row):
    ""
    return {
        **{key: row[key] for key in ("account", "root", "name", "currencies", "cn_l1")},
        **{key: row[key] for key in ("counter_origin", "counter_label", "counter_primary") if key in row},
        "kind": "counter",
    }


def designated_counter_account(txn):
    """Return the recorded counter-account when it is also a posting account."""
    account = (txn.meta or {}).get("user_counter_account")
    if isinstance(account, str) and account.startswith(("Assets:", "Liabilities:")) and any(
            posting.account == account for posting in txn.postings):
        return account
    return None


# ── 一级科目词表（`docs/chart-of-accounts.md` 的机器可读正本）──────
#
# 分级规范把**一级科目定成固定词表**：一个 cn_l1 一一对应一条报表行次，
# 所以它不是自由文本，而是枚举。上面那三张 ORDER 表是**列报顺序**，不能
# 直接当词表用——`BS_ASSET_ORDER` 里的「货币资金」是两个一级科目合并后
# 的**组名**，「其他资产 / 其他负债」是分不出组时的兜底桶，都不是可以写
# 进 `accounts.bean` 的 cn_l1。故资产/负债/权益三段在这里逐条列出，收入
# 与费用两段的词表恰好等于列报序（组名 = 一级科目），直接复用。
#
# 谁在用：
#   · `core/booking.validate_account` 的枚举闸——词表外的 cn_l1 当场拒绝，
#     不让「交易性金融资产 」（尾随空格）「其它货币资金」这类近似值悄悄
#     进账本，事后只能靠报表里多出一个「其他资产」组才发现；
#   · `tests/test_report_meta.py` 的文档对拎——词表与规范文档任一侧改了
#     而另一侧没跟，测试红。规范是产品口径，代码是执行口径，两者分叉时
#     报表会按代码走而人按文档读。
CN_L1_ASSETS = ("银行存款", "其他货币资金", "库存现金", "交易性金融资产",
                RECEIVABLE_CN_L1, PREPAYMENT_CN_L1, "固定资产", "累计折旧", "无形资产")
CN_L1_LIABILITIES = (PAYABLE_CN_L1, "长期借款")
CN_L1_EQUITY = ("期初权益", "外币折算对冲")
CN_L1_INCOME = ("工资收入", "投资收益", "公允价值变动损益", "汇兑损益",
                "其他收入", "待分类收入")
CN_L1_EXPENSES = ("生活费用", "文教娱乐", "社交往来", "金融与投资费用",
                  "折旧费用", "待分类支出")

CN_L1_BY_ROOT = {
    "Assets": CN_L1_ASSETS,
    "Liabilities": CN_L1_LIABILITIES,
    "Equity": CN_L1_EQUITY,
    "Income": CN_L1_INCOME,
    "Expenses": CN_L1_EXPENSES,
}

# 一级科目的顺序沿资产→负债→权益→收入→费用。
# 报错提示直接按这个序印给用户，用户读到的次序与报表一致。
CN_L1_ORDER = (CN_L1_ASSETS + CN_L1_LIABILITIES + CN_L1_EQUITY
               + CN_L1_INCOME + CN_L1_EXPENSES)
CN_L1_VOCAB = frozenset(CN_L1_ORDER)




















CN_L1_USER_CREATABLE = {
    "exp": ("生活费用", "文教娱乐", "社交往来", "金融与投资费用"),
    "inc": ("工资收入", "投资收益", "其他收入"),
}

# 侧 → beancount 科目根。用户永远不接触科目名（契约 §1），这张表是
# 「产品语言 side」与「记账语言 root」之间**唯一**的一处翻译。
SIDE_ROOT = {"exp": "Expenses", "inc": "Income"}


BS_CASH_L1 = ("银行存款", "其他货币资金", "库存现金")   # 合并列示为 货币资金


def credit_card(row):
    """A declared card is distinct from a general credit, loan or payable account."""
    return (row.get("root") == "Liabilities" and row.get("cn_l1") == PAYABLE_CN_L1
            and row.get("account_product") == CREDIT_CARD
            and not any(row.get(key) for key in ("counterparty_primary", "counterparty_unified",
                                                "counterparty_name", "counterparty_link_explicit")))


def credit_product(row, *, source_owned=False):
    """Use recognized borrowing products, never an ordinary payable's root alone."""
    if row["root"] != "Liabilities" or row.get("counterparty_primary") or row.get("counterparty_unified"):
        return False
    if row.get("account_product") == CREDIT_CARD:
        return credit_card(row)
    if row.get("account_product") == "credit":
        return True
    if ordinary_counter_group(row["account"], row["cn_l1"]):
        return False
    return (source_owned or row["cn_l1"] == "长期借款"
            or row["account"] in (LEGACY_HUABEI_ACCOUNT, LEGACY_MONTHLY_PAYMENT_ACCOUNT))


def cn_map(entries):
    """open 指令 metadata → {账户: (cn_l1, cn_l2)}（中文一级/二级科目）"""
    out = {}
    for e in entries:
        if isinstance(e, Open):
            meta = e.meta or {}
            out[e.account] = (meta.get("cn_l1", ""), meta.get("cn_l2", ""))
    return out


# Product account type is derived separately from the financial statement vocabulary.
TYPES = ("cash", "bank", "broker", "crypto", "credit", "other")
FVADJ_SUFFIX = "-FVAdj"
_TYPE_BY_CN_L1 = {
    "银行存款": "bank",
    "其他货币资金": "cash",
    "交易性金融资产": "broker",
    "无形资产": "crypto",
}
_TYPE_BY_PREFIX = (
    ("Assets:Invest", "broker"),
    ("Assets:Intangible", "crypto"),
)


def is_fvadj(account):
    """Identify a fair-value adjustment sibling account."""
    return str(account or "").endswith(FVADJ_SUFFIX)


def type_floor(account):
    """Infer product type from account name alone, including frozen accounts."""
    account = str(account or "")
    root = account.split(":")[0]
    if root == "Liabilities":
        return "credit"
    if root in ("Income", "Expenses", "Equity") or is_fvadj(account):
        return "other"
    return None


def type_of(cn_l1, account):
    """Infer product type from account name and first-level reporting category."""
    account = str(account or "")
    floor = type_floor(account)
    if floor:
        return floor
    # A brokerage cash balance is still part of a brokerage account.
    for prefix, kind in _TYPE_BY_PREFIX:
        if account.startswith(prefix):
            return kind
    return _TYPE_BY_CN_L1.get(str(cn_l1 or "").strip(), "other")
