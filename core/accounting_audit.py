"""Month-end cash evidence, audit verdicts and their existing report projection."""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from core.journal.core.data import Balance, Close, Transaction, Pad
from core.domain import policy_rules as policy
from core import accounts_registry
from core.domain.cashflow import cash_accounts, is_cash
from core.contracts.period import month_last_day

from core.application.channel_catalogue import read_channel_definitions

# Retired aggregate balances remain readable. New statement providers
# declare derived clearing accounts alongside their templates.
BALANCE_EXCLUDE = ("Assets:HK:ZA:Stock", *(a for c in read_channel_definitions()["channels"]
                                           for a in c.get("derived_balances", ())))

LEGACY_LIABILITIES = ("Liabilities:Payables", "Liabilities:CN:StudentLoan")
LEGACY_SNAPSHOTS = ("Assets:CN:Fund:Alipay", "Assets:HK:ZA:Stock")
# These names remain available to legacy command-line consumers.
COVER_EXTRA_PREFIXES = LEGACY_LIABILITIES + LEGACY_SNAPSHOTS


def snapshot_targets(pol):
    """Use the same projection as fair-value measurement, including an explicitly empty list."""
    return frozenset(LEGACY_SNAPSHOTS if pol is None else policy.snapshot(pol))


def covered(account, cash, exclude=(), *, level=None, snapshots=LEGACY_SNAPSHOTS):
    """该科目是否属于「月末应有 balance 断言」的覆盖对象。

    `exclude` = 余额为推导量、结单里没有余额段可抄的科目
    （`close_month.BALANCE_EXCLUDE`，两处必须同一份名单：待抄清单里没有的
    科目，体检点它的名只会变成每月一条永远消不掉的提示）。
    """
    if account in exclude:
        return False
    return (account in cash or (account.startswith("Assets:") and account in snapshots)
            or (account.startswith("Liabilities:") and level in ("长期借款", "短期借款"))
            or any(account == path or account.startswith(path + ":") for path in LEGACY_LIABILITIES))


class NegativeDays(dict):
    """Unresolved negatives plus independently explained opening evidence."""
    def __init__(self,*args,explained=None,**kwargs):
        super().__init__(*args,**kwargs);self.explained=explained or {}


def _opening_basis(entries,through,root,policy_files):
    ""
    if root is None:return {}
    from core.application import account_booking as booking
    from datetime import date
    month=booking.genesis_state(root,policy_files=policy_files).get('month')
    if not month:return {}
    effective=date.fromisoformat(month+'-01')
    if effective>through:return {}
    equity=booking.equity_account(policy_files.optional_projection(root))
    pads=[e for e in entries if isinstance(e,Pad) and e.date<effective
          and e.source_account==equity and e.account in BALANCE_EXCLUDE]
    balances=[e for e in entries if isinstance(e,Balance) and e.date==effective
              and e.amount.number==0 and e.diff_amount is None]
    def origin(meta):return (meta or {}).get('filename'),(meta or {}).get('lineno')
    result={}
    for balance in balances:
        key=(balance.account,balance.amount.currency)
        for pad in pads:
            if pad.account!=balance.account:continue
            matching=[];other_negative=False
            for txn in entries:
                if not isinstance(txn,Transaction) or txn.date>=effective:continue
                for p in txn.postings:
                    if not p.units or (p.account,p.units.currency)!=key:continue
                    proven=(txn.flag=='P' and txn.date==pad.date and origin(txn.meta)==origin(pad.meta)
                        and origin(p.meta)==origin(balance.meta) and len(txn.postings)==2
                        and any(q.account==equity and q.units and q.units.currency==key[1]
                                and q.units.number==-p.units.number for q in txn.postings))
                    if proven and p.units.number<0:matching.append(txn)
                    elif p.units.number<0:other_negative=True
            if len(matching)==1 and not other_negative:
                result[key]=dict(effective_from=effective,evidence=[
                    f'建账基线自 {effective.isoformat()} 起生效；该清算余额采用期初归零约定。',
                    f'{pad.date.isoformat()} 的期初自动回推由原 pad 与 {effective.isoformat()} 的零余额断言共同证明；不是当日真实现金观测。'])
    return result


def negative_days(entries, through, *, pol=None,root=None,policy_files=None):
    """现金类科目日终负余额。

    返回 {(账户, 币种): {"first": 首次为负日, "min": 最低余额, "min_date": 日期}}
    """
    # HTTP callers pass the requested ledger's policy. Module defaults are
    # retained only for the existing process-bound/standalone API.
    tol = policy.audit_tolerance(pol)
    allow = policy.allow_negative(pol)
    cash = cash_accounts(entries)
    daily = defaultdict(list)
    for e in entries:
        if isinstance(e, Transaction) and e.date <= through:
            for p in e.postings:
                if p.units is not None and is_cash(p.account, cash):
                    daily[e.date].append(p)
    basis=_opening_basis(entries,through,root,policy_files)
    bal = defaultdict(Decimal)
    viol = {};explained={}
    for day in sorted(daily):
        touched = set()
        for p in daily[day]:
            k = (p.account, p.units.currency)
            bal[k] += p.units.number
            touched.add(k)
        for k in touched:
            v = bal[k]
            if v < -tol and k[0] not in allow:
                info=basis.get(k)
                before=info is not None and day<info['effective_from']
                destination=explained if before else viol
                derived=k[0] in BALANCE_EXCLUDE
                rec = destination.setdefault(k, {"first": day, "min": v, "min_date": day,
                    'basis_kind':'opening_reconstruction' if before else 'derived_clearing' if derived else 'observed_or_booked',
                    'effective_from':info['effective_from'].isoformat() if info else None,
                    'evidence':list(info['evidence']) if info else []})
                if v < rec["min"]:
                    rec["min"], rec["min_date"] = v, day
    return NegativeDays(viol,explained=explained)


def classify_negative_days(viol):
    """One CLI/API classification of existing negative-day evidence.

    Derived clearing balances remain visible warnings under the existing
    BALANCE_EXCLUDE rule; ordinary deposit balances remain blocking errors.
    This does not discard a record or introduce another exception list.
    """

    derived = {k: v for k, v in viol.items()
               if k[0] in BALANCE_EXCLUDE}
    blocking = {k: v for k, v in viol.items() if k not in derived}
    return blocking, derived


def negative_diagnostics(entries,through,*,root,pol,cn=None,policy_files):
    """One calculation and DTO for Overview, date view and other read callers."""
    cn=cn or {}
    viol=negative_days(entries,through,pol=pol,root=root,policy_files=policy_files)
    blocking,derived=classify_negative_days(viol)
    def detail(account,ccy,rec,*,explained=False):
        row=dict(account=account,label=cn.get(account,('',''))[1] or account,currency=ccy,
            first_date=rec['first'].isoformat(),min_date=rec['min_date'].isoformat(),
            min_balance_raw=format(rec['min'],'f'),basis_kind=rec['basis_kind'],
            effective_from=rec['effective_from'],evidence=rec['evidence'])
        if not explained:row.update(min_balance=float(rec['min']),severity='warning' if (account,ccy) in derived else 'error')
        return row
    return dict(neg=len(viol),neg_blocking=len(blocking),neg_derived=len(derived),
        checked_through=through.isoformat(),scope='through',
        neg_details=[detail(account,ccy,rec) for (account,ccy),rec in sorted(viol.items())],
        explained_opening=[detail(account,ccy,rec,explained=True) for (account,ccy),rec in sorted(viol.explained.items())])


def coverage_gaps(entries, month, *, pol=None, changes=None):
    """缺月末断言的覆盖对象科目列表"""
    me = month_last_day(month)
    from core.domain.accounting_policy import coverage_window_at
    window = (coverage_window_at(month, pol, changes) if changes is not None
              else policy.get("audit.coverage_window_days", 7, pol))
    tol = policy.audit_tolerance(pol)
    lo, hi = me, me + timedelta(days=window)
    snapshots = snapshot_targets(pol)
    valuation_end = me + timedelta(days=policy.get("fair_value.snapshot_window_days", 5, pol))
    asserted = {
        e.account for e in entries if isinstance(e, Balance)
        and (me < e.date <= valuation_end if e.account in snapshots else lo <= e.date <= hi)
    }
    closed = {
        e.account for e in entries if isinstance(e, Close) and e.date <= hi
    }
    from core.domain.account_vocabulary import cn_map
    names = cn_map(entries)
    cash = cash_accounts(entries)
    active = set()
    bal = defaultdict(Decimal)
    for e in entries:
        if isinstance(e, Transaction) and e.date <= me:
            for p in e.postings:
                if p.units is not None and covered(p.account, cash,
                                                   BALANCE_EXCLUDE, level=names.get(p.account, ("",))[0],
                                                   snapshots=snapshots):
                    bal[(p.account, p.units.currency)] += p.units.number
                    if e.date >= me.replace(day=1):
                        active.add(p.account)
    for (acct, _ccy), v in bal.items():
        if abs(v) > tol:
            active.add(acct)
    return sorted(a for a in active if a not in asserted and a not in closed)


def audit_month(root, month, *, read_ledger, policy_files, strict=False):
    root = Path(root)
    me = month_last_day(month)
    pol, changes = policy_files.pair(root)




    try:
        policy.check(pol,changes)
        print("✓ 会计政策与首次结账时的基线一致")
    except policy.PolicyError as e:
        print(f"✗ {e}")
        return 1

    entries, _ = read_ledger(root, tolerate_balance=True)


    ok = True
    all_viol = negative_days(entries, me, pol=pol,root=root,policy_files=policy_files)
    # 余额是推导量的科目单独归一堆：**照报不硬失败**。判据与待抄清单同一
    # 份名单——一个科目既然连期末余额都没得抄、没得断言（渠道结单不提供），
    # 就没有资格拿「存款物理上不可能透支」去卡它；它的负数由附注
    # 「货币资金」一节自动说明成因（`core/notes.py`）。
    viol, derived = classify_negative_days(all_viol)

    def _lines(d):
        for (acct, ccy), rec in sorted(d.items()):
            print(f"  {acct} [{ccy}]  首次 {rec['first']}，"
                  f"最低 {rec['min']} （{rec['min_date']}）")

    if viol:
        ok = False
        print(f"✗ 存款类科目出现负余额（截至 {me}）：")
        _lines(viol)
        print("  → 排查：期初 pad 日期 / 漏账 / 组合支付 / 转账对缺一腿")
    else:
        print(f"✓ 存款类科目日终余额非负（截至 {me}）")
    if derived:
        print(f"! 推导量科目出现负余额（截至 {me}，不作硬失败，"
              "成因见当期附注「货币资金」一节）：")
        _lines(derived)
    if all_viol.explained:
        print('· 已核明的期初清算回推（不视作实际历史透支）：')
        _lines(all_viol.explained)

    # 账户注册表三方对拎（波次 3 切片一）。**只报告，永不失败**：注册表是
    # 身份层，一条对不上的账户身份不该拦下整个月的结账；拿退出码说话的是
    # 金额类校验（负余额）。自动修的入口在读端点（accounts_registry.ensure），
    # 体检若顺手修掉就等于把「文件被手改坏了」的证据一起抹掉。
    for line in accounts_registry.audit_lines(root):
        print(line)

    gaps = coverage_gaps(entries, month, pol=pol, changes=changes)
    if gaps:
        print(f"! {month} 月末待对账（{len(gaps)} 户，"
              f"请在 review/{month}.yaml balances 节抄录余额）：")
        for a in gaps:
            print(f"  {a}")
        if strict:
            ok = False
    else:
        print(f"✓ 月末对账全覆盖（{month}）")

    return 0 if ok else 1
