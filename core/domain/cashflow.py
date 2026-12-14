"""Cash classifications and balances on an explicit sequence of entries."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from types import MappingProxyType

from core.journal.core.data import Open, Transaction
from core.domain.account_vocabulary import (
    BS_CASH_L1, CARD_AUTHORIZATIONS, MARKET_ASSET_GROUPS, cn_map, is_fvadj, legal_tender,
)


#: 现金及等价物的一级科目集合。**不是本模块的第二份定义**——它就是资产
#: 负债表合并列示为「货币资金」的那一组（`report_model.BS_CASH_L1`）。
CASH_CN_L1 = BS_CASH_L1
INVESTING_PREFIXES = (
    "Assets:Invest", "Assets:Intangible", "Assets:CN:Fund",
    "Assets:HK:ZA:Stock", "Assets:FixedAssets",
)
FINANCING_PREFIXES = ("Liabilities:CN:StudentLoan",)
LOAN_PRESENTATION = 1
DECLARATION_PRESENTATION = 2


def _cash_accounts(names):
    return frozenset(a for a, (l1, _l2) in names.items() if l1 in CASH_CN_L1)


def cash_accounts(entries):
    """账本条目 → 现金类科目集合（**唯一的「什么是现金」判据**）。

    只看 `open` 指令的 `cn_l1`：落在 `CASH_CN_L1` 里的就是现金。没有 open
    声明的科目（理论上不存在，beancount 会报错）自然不在集合里。

    返回 `frozenset`，可安全长期持有；同一份 entries 必产出同一个集合。
    """
    return _cash_accounts(cn_map(entries))


def is_cash(account, cash):
    """现金类科目判定。`cash` = `cash_accounts(entries)` 的结果。

    第二个形参不给默认值是**故意的**：给了缺省（空集或全集）就等于给了
    一条「忘了传也能跑」的静默错路——现金流量表会安静地少算或多算，
    勾稽照样成立。调用方拿不到 entries 就说明它本来也判不了现金。
    """
    return account in cash


@dataclass(frozen=True)
class OwnFunds:
    formal: frozenset
    additional_since: MappingProxyType

    def includes(self, posting, when):
        return (posting.account in self.formal or
                (posting.cost is None and (since := self.additional_since.get(posting.account)) is not None
                 and since <= when
                 and getattr(posting.units, "currency", None) in legal_tender(when)))


def own_funds(entries, identities=()):
    """Identify owner-held cash legs, including legal tender in mixed investment accounts."""
    declared = [e for e in entries if isinstance(e, Open) and e.account.startswith("Assets:")
                and e.account != CARD_AUTHORIZATIONS and not is_fvadj(e.account)]
    market = {e.account: e for e in declared if (e.meta or {}).get("cn_l1") in MARKET_ASSET_GROUPS}
    owners = defaultdict(list)
    for row in identities:
        if row["status"] in ("active", "closed"):
            for account in set(row["beancount_accounts"]) & market.keys():
                owners[account].append(row)
    registered = {account for account, rows in owners.items() if len(rows) == 1
                  and rows[0]["type"] in ("broker", "crypto")
                  and rows[0]["source"]["kind"] == "channel" and rows[0]["source"].get("channel")}
    additional = {e.account: e.date for e in declared if
                  (e.account in market and (e.account in registered
                   or (e.meta or {}).get("own_funds_role") == "settlement"))
                  or (e.meta or {}).get("own_funds_role") == "in_transit"}
    # Old manually declared mixed accounts can be proved by a booked holding.
    # Its date is the first available proof and cannot classify earlier entries.
    for entry in entries:
        if not isinstance(entry, Transaction):
            continue
        for p in entry.postings:
            declaration = market.get(p.account)
            if (declaration is not None and declaration.date <= entry.date < additional.get(p.account, date.max)
                    and len(owners.get(p.account, ())) <= 1 and getattr(p.units, "number", 0)
                    and p.cost is not None and p.cost.currency in legal_tender(entry.date)
                    and p.units.currency not in legal_tender(entry.date)):
                additional[p.account] = entry.date
    return OwnFunds(cash_accounts(entries), MappingProxyType(additional))


def _loan_principal(account, txn, level, *, declared=False):
    """A declared loan or the physical liability chosen in a borrowing decision."""
    meta = txn.meta if txn is not None and txn.meta else {}
    return account.startswith("Liabilities:") and (
        level == "长期借款" or (declared and level == "短期借款") or account == meta.get("borrowing_liability")
        or (meta.get("repayment_mode") in ("principal", "mixed")
            and account == meta.get("repayment_liability"))
        or ((not declared or not level)
            and any(account == name or account.startswith(name + ":") for name in FINANCING_PREFIXES))
    )


def repayment_interest(posting, txn):
    """Use the documented amount and currency of the unique booked expense."""
    meta = txn.meta or {}
    if meta.get("repayment_mode") not in ("interest", "mixed"):
        return False
    try:
        interest = Decimal(str(meta["repayment_interest"]))
    except (KeyError, InvalidOperation):
        return False
    currency = meta.get("repayment_currency")
    if not currency or not interest.is_finite() or interest <= 0:
        return False
    candidates = [p for p in txn.postings if p.account.startswith("Expenses:")
                  and getattr(p.units, "currency", None) == currency and p.units.number == interest]
    return len(candidates) == 1 and candidates[0] is posting


def _mixed_repayment(txn, cash_legs, noncash):
    """Split only a single evidenced debit with both confirmed native amounts."""
    meta = txn.meta or {}
    if (meta.get("repayment_mode") != "mixed" or len(cash_legs) != 1 or len(noncash) != 2
            or any(p.cost or p.price or getattr(p.units, "currency", None) != meta.get("repayment_currency")
                   for p in txn.postings)):
        return None
    loan, expense = noncash
    if loan.account != meta.get("repayment_liability"):
        loan, expense = expense, loan
    if (loan.account != meta.get("repayment_liability") or not _loan_principal(loan.account, txn, "")
            or not repayment_interest(expense, txn)):
        return None
    try:
        principal = Decimal(str(meta["repayment_principal"]))
    except (KeyError, InvalidOperation):
        return None
    amount, interest = cash_legs[0].units.number, expense.units.number
    if (principal.is_finite() and principal > 0 and principal == loan.units.number
            and Fraction(principal) + Fraction(interest) == -Fraction(amount)):
        return principal, interest
    return None


def _classification(account, txn, level, presentation):
    """Return the activity and the presentation marker needed to reproduce it."""
    from core.domain.prepayments import ACCOUNT as PREPAYMENT

    if account == PREPAYMENT:
        return "经营活动", 0




    if txn is not None:
        from core.domain.approved_purpose import posted_purpose
        if posted_purpose(txn):
            return "投资活动", 0
    if account.startswith("Assets:"):
        legacy = account.startswith(INVESTING_PREFIXES)
        investing = legacy
        if presentation >= DECLARATION_PRESENTATION:
            investing = (level in MARKET_ASSET_GROUPS or level == "固定资产") if level else any(
                account == path or account.startswith(path + ":") for path in INVESTING_PREFIXES)
        return ("投资活动" if investing else "其他（权益等）"), (DECLARATION_PRESENTATION if investing != legacy else 0)
    if account.startswith("Liabilities:"):

        legacy = account.startswith(FINANCING_PREFIXES)
        previous = _loan_principal(account, txn, level) if presentation else legacy
        principal = (_loan_principal(account, txn, level, declared=True)
                     if presentation >= DECLARATION_PRESENTATION else previous)
        marker = (DECLARATION_PRESENTATION if principal != previous
                  else LOAN_PRESENTATION if principal != legacy else 0)
        return ("筹资活动" if principal else "经营活动"), marker
    if account.startswith(("Income:", "Expenses:")):
        return "经营活动", 0
    return "其他（权益等）", 0


def classify(account, txn=None, *, level=""):
    return _classification(account, txn, level, DECLARATION_PRESENTATION)[0]


def compute_cashflow(entries, start, end):
    """返回 (flows[ccy][类别], opening[ccy], closing[ccy])"""
    return project_cashflow(entries, start, end)[0]


def project_cashflow(entries, start, end, *, presentation=DECLARATION_PRESENTATION):
    """Calculate native flows and identify the rule needed to replay this period."""
    flows = defaultdict(lambda: defaultdict(lambda: 0))
    opening = defaultdict(lambda: 0)
    closing = defaultdict(lambda: 0)
    names = cn_map(entries)
    cash = _cash_accounts(names)
    used = 0

    for e in entries:
        if not isinstance(e, Transaction):
            continue
        cash_legs = [p for p in e.postings if is_cash(p.account, cash) and p.units]
        if not cash_legs:
            continue
        # A declared balance at the beginning of the period is an opening
        # position. A later enrollment still changes the perimeter mid-period.
        initial = (e.date == start and e.flag == 'P' and
                   any(p.account == (e.meta or {}).get('managed_opening') for p in cash_legs))
        for p in cash_legs:
            if e.date < start or initial:
                opening[p.units.currency] += p.units.number
            if e.date < end:
                closing[p.units.currency] += p.units.number

        if initial or not (start <= e.date < end):
            continue
        noncash = [p for p in e.postings if not is_cash(p.account, cash)]
        if not noncash:
            cat = "现金内部划转与换汇"
        elif presentation and (parts := _mixed_repayment(e, cash_legs, noncash)):
            principal, interest = parts
            native = flows[cash_legs[0].units.currency]
            native["筹资活动"] -= principal
            native["经营活动"] -= interest
            used = max(used, LOAN_PRESENTATION)
            continue
        else:
            # 取权重最大的对手腿定类（混合类交易如"买股+佣金"归主导类）
            def weight(p):
                if p.units is None:
                    return 0
                n = p.units.number
                if p.price is not None:
                    n *= p.price.number
                elif p.cost is not None:
                    n *= p.cost.number
                return abs(n)

            main_leg = max(noncash, key=weight)
            account = main_leg.account
            cat, marker = _classification(account, e, names.get(account, ("", ""))[0], presentation)
            used = max(used, marker)
        for p in cash_legs:
            flows[p.units.currency][cat] += p.units.number

    return (flows, opening, closing), used
