"""月度报表的 **JSON 载荷**：`/api/statements` 与结账归档物化件的同一份实现。

为什么单独一个模块（P4a 双口径归档）：结账归档要在 `<root>/archives/<月>/v<N>/`
里存一份**当时口径**的 statements JSON，而这份 JSON 必须与实时接口
**逐字节同形**——否则「as-issued 与 live 对拎」比的是两套渲染器的差异，
不是口径的差异（坑 19/36/43 三次都是这个死法：两边都不报错，检验行照样归零）。

分工与 `core/report_model.py` 一致：
- 口径（分组/排序/行项目/检验行）只在 `core/report_model.py`；
- 本模块是 **JSON 渲染器**：截断、round 到 2 位、接口形状、期间与月份清单；
- `scripts/webapp.py` 只剩「取数据根 + 接缓存 + jsonify」，`core/close_archive.py`
  只剩「按归档时刻的知识水位现算一次并落盘」。

**缓存是调用方的事**：`cached(key, factory)` 钩子由 webapp 传
（`core/ledger_cache.derive`，签名变即重建）；归档侧传缺省的不缓存实现
——口径存档不是缓存，按请求现算。

**`today` 也是参数**：月份未过完时截止日是「今天+1」，`date.today()` 直接
写进函数体的话，归档件就无法重放验证（同一份 inputs 明天重算会得到不同的
截止日）。归档记录 created_at，重放时把当日回填进来。
"""
from core.domain.accounting_policy import base_of, currency_metadata

import re
from datetime import date, timedelta
from decimal import Decimal

from core.journal.core.data import Transaction

from core.contracts.period import month_window, month_last_day
from core.reporting_integrity import ensure as ensure_reporting
from core import report_model as rm
from core.statement_models import (
    _nocache, balances_at, bs_model, cf_model, is_model, journal_model, rates_at,
)

# 本系统的第一个会计期间：之前的月份不作为可查询期间列出。
FIRST_MONTH = "2026-07"


class NoMonth(ValueError):
    """该月没有可用报表（月份不存在或还没有任何交易）。路由据此回 404。"""


from core.number_codec import num


def ccy_dict(d):
    return {c: num(v) for c, v in d.items() if v}


def cny_of(amount, ccy, rates):
    if ccy == base_of(rates):
        return Decimal(amount)
    r = (rates or {}).get(ccy)
    if not r:
        return None
    return Decimal(amount) * Decimal(r)


# ---------- 期间 ----------

def months_available(entries, *, root=None, initial_month=None):
    if root is not None:
        initial = initial_month
        if initial:
            from pathlib import Path
            opening=(Path(root)/'opening.bean').resolve()
            months={e.date.isoformat()[:7] for e in entries if isinstance(e,Transaction)
                    and Path((e.meta or {}).get('filename') or '.').resolve()!=opening}
            return sorted(months|{initial})
    ms = sorted({f"{e.date:%Y-%m}" for e in entries
                 if isinstance(e, Transaction)})
    return [m for m in ms if m >= FIRST_MONTH]


def cutoff_of(month, today=None):
    """该月报表的截止日（不含当日）：月末次日与「今天+1」取小。

    未过完的月份看的是**到今天为止**的实时口径——所以 today 必须可注入，
    归档重放时用归档当日回填。
    """
    _, end = month_window(month)
    return min(end, (today or date.today()) + timedelta(days=1))









# ---------- JSON 渲染（截断与 round 是渲染决定，不是口径） ----------

def ser_section(groups):
    return [{"group": g.name,
             "rows": [{"label": r.label, "ccy": ccy_dict(r.ccy), "cny": num(r.cny)}
                      for r in g.rows],
             "sub_ccy": ccy_dict(g.ccy), "sub_cny": num(g.cny)}
            for g in groups]


def counterparty_presentation_of(payload):
    """Legacy issues without a presentation marker keep physical-side totals."""
    value = payload.get("counterparty_presentation", 0)
    if type(value) is not int or value not in rm.COUNTERPARTY_PRESENTATIONS:
        raise ValueError("不支持该报表的往来列报版本")
    return value


def issued_presentations(payload):
    """Frozen presentation choices shared by replay, export and corrections.

    A missing cashflow marker means the original dominant-leg classification.
    Fresh calculations use the current defaults, with no issued payload.
    """
    from core.domain.cashflow import DECLARATION_PRESENTATION, LOAN_PRESENTATION

    mode = payload.get("cashflow_presentation", 0)
    if type(mode) is not int or mode not in (0, LOAN_PRESENTATION, DECLARATION_PRESENTATION):
        raise ValueError("不支持该报表的现金流量列报版本")
    return dict(counterparty_presentation=counterparty_presentation_of(payload),
                cashflow_presentation=mode)


def ser_is(groups):
    return [{"group": g.name, "ccy": ccy_dict(g.ccy), "cny": num(g.cny),
             "detail": [{"label": r.label, "ccy": ccy_dict(r.ccy),
                         "cny": num(r.cny)} for r in g.detail]}
            for g in groups]


def _journal_side_raw(line, side):
    value=getattr(line,'units_number',None)
    if value is None or getattr(line,side) is None:
        return None
    return format(value.copy_abs(),'f')


def ser_journal(jn):
    ""












    return [{"voucher": ln.voucher, "line": ln.line, "date": ln.date.isoformat(),
             "channel": ln.channel, "payee": ln.payee[:16],
             "narration": ln.narration[:26], "cat": ln.root_cn,
             "payee_full": ln.payee, "narration_full": ln.narration,
             "l1": ln.l1, "l2": ln.l2, "acct": ln.account,
             "dr": num(ln.debit) if ln.debit is not None else None,
             "cr": num(ln.credit) if ln.credit is not None else None,
             "dr_raw": _journal_side_raw(ln,'debit'),
             "cr_raw": _journal_side_raw(ln,'credit'),
             "ccy": ln.ccy, "tags": ln.tags,
             "entry_id": ln.entry_id, "editable": ln.editable,"voucher_ref":ln.voucher_ref,
             "reversal_pair": ln.reversal_pair}
            for ln in jn.lines]


def statements_payload(entries, month=None, cached=_nocache, today=None,
                       ccys=None, eq_tech=None, notes_of=None, ids_of=None, accounting_version=1, allow_empty=False,root=None, *, require_reporting=False, initial_month=None, fixed_currencies=False, counterparty_presentation=None, cashflow_presentation=None, include_journal=True):
    ""





























    today = today or date.today()
    cn = rm.cn_map(entries)
    ms = months_available(entries, root=root, initial_month=initial_month)
    if month is None:
        month = ms[-1] if ms else FIRST_MONTH
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month) or (month not in ms and not allow_empty):
        raise NoMonth(f"{month} 没有可用的报表——该月还没有结账，或月份不存在")
    if month not in ms:ms=sorted(ms+[month])
    start, _ = month_window(month)
    cutoff = cutoff_of(month, today)
    if not fixed_currencies:
        from core.currency_coverage import reporting_currencies
        ccys = reporting_currencies(entries, ccys, cutoff)
    rates = rates_at(entries, cutoff, cached, ccys)
    rates_open = rates_at(entries, start, cached, ccys)
    bs = bs_model(entries, cn, cutoff, cached, ccys, eq_tech, accounting_version,
                  counterparty_presentation=counterparty_presentation)
    isd = is_model(entries, cn, start, cutoff, cached, ccys,accounting_version)
    cf = cf_model(entries, start, cutoff, cached, ccys, cashflow_presentation=cashflow_presentation)
    eq = bs.equity

    payload = {
        "month": month, "cutoff": cutoff.isoformat(), **currency_metadata(ccys),
        "closed": month_last_day(month) < today,
        "months": [{"m": m, "closed": month_last_day(m) < today} for m in ms],
        "bs": {"assets": ser_section(bs.assets),
               "a_ccy": ccy_dict(bs.assets_ccy), "a_cny": num(bs.assets_cny),
               "liabs": ser_section(bs.liabs),
               "l_ccy": ccy_dict(bs.liabs_ccy), "l_cny": num(bs.liabs_cny),
               "eq_ccy": ccy_dict(eq.by_ccy), "fixed": num(eq.fixed_cny),
               "pnl_ccy": ccy_dict(eq.pnl_ccy), "pnl_cny": num(eq.pnl_cny),
               "eq_total": num(eq.total_cny), "check": num(bs.check_cny)},
        "is": {"inc": ser_is(isd.income), "inc_total": num(isd.income_cny),
               "exp": ser_is(isd.expense), "exp_total": num(isd.expense_cny),
               "net": num(isd.net_cny)},
        "cf": [{"label": r.label, "ccy": ccy_dict(r.ccy), "cny": num(r.cny)}
               for r in cf.rows],
        **({"journal": ser_journal(journal_model(entries, cn, start, cutoff, cached,
                                                 ids_of(entries) if ids_of else None))} if include_journal else {}),
        "rates": {c: num(rates[c], 4) for c in ccys},
        "rates_open": {c: num(rates_open[c], 4) for c in ccys},
        "hist": {"month": eq.hist_month,
                 "rates": {c: num(eq.hist_rates[c], 4) for c in ccys}},
    }
    if bs.counterparty_presentation:
        payload["counterparty_presentation"] = bs.counterparty_presentation
    if cf.cashflow_presentation:
        payload["cashflow_presentation"] = cf.cashflow_presentation
    if notes_of is not None:
        doc = notes_of(month)
        if doc is not None:
            payload["notes"] = doc
    if require_reporting:
        ensure_reporting(entries, ccys, cutoff, rates)
    return payload


# ---------- 逐科目余额（`GET /api/balances`，F-42）----------

def balances_payload(entries, month=None, cached=_nocache, today=None,
                     ccys=None, *, require_reporting=False, issuance=None):
    """`GET /api/balances` 的完整载荷（dict，调用方自己 jsonify）。

    **它是科目层级树的金额层数据源**：`GET /api/accounts/tree` 只给结构
    （币种不占科目层级，见 `core/hierarchy.py`），金额按 `account`
    （物理科目名）从这里对上。

    `month`：`None` = **现行口径**（截止日 = 今天+1，与 `/api/summary`
        不带参那一支逐字同源）；给了合法月份 = `cutoff_of(month, today)`
        （月末次日与今天+1 取小，`/api/summary?month=` 的同一份实现）。
        始终按当前账簿取数。发行状态由调用方提供，不能从截止日推断。
        **月份的合法性由调用方（路由）先验**，本函数
        只按给定月份算，与 `statements_payload` 的分工不同（那个要按
        `months_available` 挑缺省月，这个的缺省是「现在」而不是「最后一个
        有交易的月」）。

    口径没有第三种：余额问 `balances_at`（→
    `core.report_model.account_balances`），汇率问 `rates_at`（→
    `build_rates`），逐笔折算问 `cny_of`。本函数一行数都不算——它只把
    这三份拼成载荷形状。

    **原样余额，不做报表侧翻正**：`ccy` 里的数就是 `account_balances` 给的
    beancount 符号（借正贷负），所以负债/权益/收入是负数。资产负债表列报
    时对负债取反（`core.report_model.balance_sheet`），那是**列报**决定，
    不在这一层；这一层要与报表对得上，就得给报表的输入，而不是报表的输出。
    """
    today = today or date.today()
    m = f"{today:%Y-%m}" if month is None else month
    cutoff = today + timedelta(days=1) if month is None \
        else cutoff_of(month, today)
    from core.currency_coverage import reporting_currencies
    ccys = reporting_currencies(entries, ccys, cutoff)
    rates = rates_at(entries, cutoff, cached, ccys)
    bals = balances_at(entries, cutoff, cached, ccys)

    accounts = {}
    for acct in sorted(bals):
        vals = {c: v for c, v in bals[acct].items() if v}
        if not vals:
            # 净额归零的科目**不发键**（契约：缺键 = 这个口径下没有余额）。
            # 载荷体积就是靠这一条压住的，且「零」与「不可算」因此分得开。
            continue
        by, total, missing = {}, Decimal("0"), []
        for c in sorted(vals):
            x = cny_of(vals[c], c, rates)
            by[c] = None if x is None else num(x)
            if x is None:
                missing.append(c)
            else:
                total += x
        row = {"ccy": ccy_dict(vals), "cny_by_ccy": by, "cny": num(total)}
        if missing:
            # 部分合计要**自报**。不自报就等于把「这个账户里还有一笔折不动
            # 的钱」藏进一个看着挺正常的总额里——同 amt_cny 的 null 纪律，
            # 只是这里没法把整个总额扔掉（扔掉前端就只能自己加，那是口算）。
            row["cny_missing"] = missing
        accounts[acct] = row

    if require_reporting:
        ensure_reporting(entries, ccys, cutoff, rates)
    return {
        "month": m,
        "requested_month": month,
        "closed": issuance.closed if issuance is not None else False,
        "issued_archive": issuance.formal if issuance is not None else None,
        "basis": "live",
        "as_of": (cutoff - timedelta(days=1)).isoformat(),
        "cutoff": cutoff.isoformat(),
        "currencies": ccys,
        **currency_metadata(ccys),
        "rates": {c: num(rates[c], 4) for c in ccys},
        "unconvertible": [c for c in ccys if c != base_of(ccys) and not rates[c]],
        "accounts": accounts,
    }
