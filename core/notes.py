""







































































import re
from collections import OrderedDict
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from core.journal.core.data import Balance

from core.domain.accounting_policy import coverage_window_at
from core.domain.accounting_changes import note_formats
from core.domain import policy_rules as policy

LEGACY_NOTES_VERSION = 1
NOTES_VERSION = 3

MONTH_RE = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")


class NotesError(ValueError):
    """生成请求本身不合法（月份格式等）。"""


# ── 章节表 ──────────────────────────────────────────────────────
#
# 顺序即附注的列示顺序。`always=True` 的章节**没有事件时也出**，并写一条
# 显式的「本期无」——那是可审计的否定陈述，不是留白。

SECTIONS = (
    {"key": "basis", "title": "编制基础与重要会计政策",
     "standard": "IAS 1.112(a)；IAS 8.28", "always": False, "empty_note": None},
    {"key": "policy_change", "title": "会计政策变更",
     "standard": "IAS 8.29", "always": True,
     "empty_note": "本期无会计政策变更。"},
    {"key": "estimate_change", "title": "会计估计变更",
     "standard": "IAS 8.39-40", "always": True,
     "empty_note": "本期无会计估计变更。"},
    {"key": "material_prior_error", "title": "重大前期差错更正",
     "standard": "IAS 8.42–49", "always": False, "empty_note": None},
    {"key": "reclassification", "title": "列报项目重分类",
     "standard": "IAS 1.41", "always": True,
     "empty_note": "本期无列报项目重分类，比较数字未作调整。"},
    # 报表项目附注的第一条。`always=False`：这一节只在**有话要说**的时候
    # 出现（当前的唯一规则是「货币资金某成员期末为负」）。它与上面那几节
    # 的「本期无」不是一回事——上面几节回答的是「本期有没有发生某件事」，
    # 沉默会被读成「没查」；这一节回答的是「期末数里有没有需要解释的
    # 异常」，而余额本身就明明白白印在资产负债表上，没有异常时再写一句
    # 「本期货币资金无异常」只是噪音。
    {"key": "cash", "title": "货币资金",
     "standard": "IAS 7.45；IAS 1.112(c)", "always": False,
     "empty_note": None},
    {"key": "account_close", "title": "账户停用",
     "standard": "本账本列报事项", "always": True,
     "empty_note": "本期无账户停用。"},
    {"key": "account_delete", "title": "账户删除",
     "standard": "本账本列报事项", "always": True,
     "empty_note": "本期无账户删除。"},
    {"key": "supplemental_cost_basis", "title": "投资辅助台账口径调整",
     "standard": "本账投资辅助台账", "always": False, "empty_note": None},
    {"key": "control_param", "title": "技术参数调整（不构成会计变更）",
     "standard": "IAS 8.41-42（不适用）", "always": False, "empty_note": None},
)






















KIND_SECTION = {
    "basis": "basis",
    "policy_change": "policy_change",
    "estimate_change": "estimate_change",
    "reclassification": "reclassification",
    "material_prior_error": "material_prior_error",
    "cash_negative": "cash",
    "account_close": "account_close",
    "account_delete": "account_delete",
    "control_param": "control_param",
    "supplemental_cost_basis": "supplemental_cost_basis",
}

_ORD = "一二三四五六七八九十十一十二"


def _ordinal(n):
    """1 → 「一」。超过十二的（现实里不会有）退回阿拉伯数字。"""
    if 1 <= n <= 10:
        return _ORD[n - 1]
    if n in (11, 12):
        return "十一" if n == 11 else "十二"
    return str(n)


# ── 中文口径词表（只用于**措辞**，不参与任何计算）────────────────

CCY_CN = {"CNY": "人民币", "HKD": "港币", "USD": "美元", "EUR": "欧元"}
METHOD_CN = {"straight_line": "年限平均法（直线法）",
             "double_declining": "双倍余额递减法"}
START_CN = {"next_month": "购置次月起计提", "same_month": "购置当月起计提"}
TREATMENT_CN = {
    "capitalize": "达到资本化门槛的购置支出予以资本化并按期计提折旧",
    "expense": "购置支出一律于发生时计入当期费用，不建台账、不计提折旧",
}
CRYPTO_CN = {
    "fair_value": "以公允价值计量且其变动计入当期损益（FVTPL），月末按行情价重计量",
    "cost": "按成本计量，期末不重计量",
}
COST_METHOD_CN = {"weighted_average": "加权平均法", "fifo": "先进先出法"}
DELETE_MODE_CN = {"forward": "向后删除", "drop": "摘除声明"}


# ── 格式化原语（金额一律走 Decimal → 字符串，禁浮点）──────────────

def _dec(v):
    if isinstance(v, Decimal):
        return v
    return Decimal(str(v if v is not None else 0))


def _amt(v):
    """金额 → 两位定点字符串。**不经过 float**。"""
    return format(_dec(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                  ",.2f")


def _delta(v):
    return format(_dec(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                  "+,.2f")


def _pct(v):
    if v is None:
        return "—"
    return f"{format((_dec(v) * 100).normalize(), 'f')}%"


def _fmt_val(v):
    """政策值渲染。None 用「—」而不是留空——附注里的空白会被读成「无」。"""
    if v is None:
        return "—"
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, dict):
        return "；".join(f"{k} {_fmt_val(x)}" for k, x in v.items())
    if isinstance(v, (list, tuple)):
        return "、".join(_fmt_val(x) for x in v)
    return str(v)


def _quote(reason):
    """引用理由原文。没写理由不能留白——「未附理由」本身是要披露的事实。

    **一个字都不改写**：理由是用户按下确认时写的那句话，附注里出现的
    必须是原文（这也是政策变更闸门要求「不少于 20 字」的意义所在）。
    """
    r = str(reason or "").strip()
    return f"变更理由（原文引述）：「{r}」" if r else "记录中未附变更理由。"


def _month_range(a, b):
    """[a, b] 闭区间的月份清单；a > b 时为空。"""
    out = []
    cur = str(a)
    while cur <= str(b):
        out.append(cur)
        cur = policy._next_month(cur)
    return out


# ── 事件源 ──────────────────────────────────────────────────────

def _genesis_events(month, pol, changes):
    ""
    g = changes["genesis"]
    if not g or str(g.get("month") or "") != str(month):
        return []
    return [{"kind": "basis", "month": month, "genesis": g,
             "effective": policy.effective(month, pol, changes)}]


def _amendment_in_month(rec, month):
    """Select decision, effective and formally restated periods."""
    if str(month) in rec.get("before_archives", {}):
        return "restated"
    decided = str(rec.get("decided_on") or "")[:7] == str(month)
    effective = str(rec.get("effective_from") or "") == str(month)
    if decided and effective:
        return "decided_and_effective"
    if decided:
        return "decided"
    if effective:
        return "effective"
    return None


#: 政策修订记录的 `basis` → 附注事件 `kind`。
#:
#: **这不是第二张 kind→section 表**（别照着它推章节）：定义域是
#: policy-changes.yaml 的 `basis` 值域，值域是 `KIND_SECTION` 的**键**集。
#: 这三类恰好 kind 与 section 同名，看起来像在映射章节，其实不是——真正
#: 的「哪一节」只有 `KIND_SECTION` 一份真相。改名成 `_BASIS_KIND` 就是为了
#: 让这件事写在名字上，两张表不会互相漂移成两个说法。
_BASIS_KIND = {
    "change_in_policy": "policy_change",
    "change_in_estimate": "estimate_change",
    "control_param": "control_param",
}


def _decision_events(records, month, *, legacy=False):
    out = []
    for rec in records:
        how = _amendment_in_month(rec, month)
        if how is None:
            continue
        kind = ("supplemental_cost_basis" if rec.get("change_treatment") == "supplemental_cost_basis"
                else _BASIS_KIND.get(rec["basis"], "control_param"))
        out.append({"kind": kind,
                    "source": "amendment", "month": month,
                    "attribution": how, "rec": rec, "legacy": legacy})

    return out


def preview_decision(record):
    """Render the proposed decision with exactly the same rules as the report."""
    from core.policy_disclosures import records_for_notes

    history = {"genesis": None, "amendments": [record]}
    periods = {record["effective_from"], record["decided_on"][:7]}
    result = []
    for month in sorted(periods):
        records, _ = records_for_notes(month, changes_document=history, asset_rows=[], pol={})
        result.append({"month": month, "items": render(_decision_events(records, month))})
    return result


def _change_events(root, month, pol, changes, *, files, legacy=False):
    """按月份选择政策修订及逐件折旧估计的披露记录。"""
    from core.policy_disclosures import records_for_notes

    items = files.ledger_assets(root)
    amend, both = records_for_notes(
        month, changes_document=changes, asset_rows=files.register_assets(root) if legacy else items,
        pol=pol, legacy=legacy)
    amend_ids = {r["id"] for r in amend} if legacy else set()

    out = _decision_events(amend, month, legacy=legacy)

    by_id = {it["id"]: it for it in items}
    for rec in both:
        if legacy:
            if rec["id"] in amend_ids:
                continue
            asset_id = str(rec["id"]).rsplit("@", 1)[0]
        else:
            if "asset_id" not in rec:
                continue
            asset_id = rec["asset_id"]
        # 逐件折旧估计变更只认生效月（见模块文档串的取舍说明）
        if str(rec.get("effective_from") or "") != str(month):
            continue
        item = by_id.get(asset_id)
        out.append({"kind": "estimate_change", "source": "durable",
                    "month": month, "attribution": "effective", "rec": rec,
                    "item_name": (item or {}).get("name", ""),
                    "ccy": (item or {}).get("currency", policy.functional_currency(pol)),
                    "effect": _durable_effect(root, item, str(month), files=files,
                                              estimate_index=rec.get("estimate_index"))})
    return out


def _durable_effect(root, item, eff_month, *, files, estimate_index):
    ""








    if not item:
        return None
    if estimate_index is None:
        changed = item
        prior = {**item, "estimates": [e for e in item.get("estimates") or []
                                       if str(e.get("from") or "") < eff_month]}
    else:
        from core.policy_disclosures import ordered_estimates

        timeline = ordered_estimates(item)
        prior = {**item, "estimates": timeline[:estimate_index]}
        changed = {**item, "estimates": timeline[:estimate_index + 1]}
    after = files.asset_schedule(root, changed)
    before = files.asset_schedule(root, prior)

    bm = {d.isoformat()[:7]: a for _, d, a in before["periods"]}
    am = {d.isoformat()[:7]: a for _, d, a in after["periods"]}
    cur_b, cur_a = _dec(bm.get(eff_month, 0)), _dec(am.get(eff_month, 0))
    fut_b = sum((_dec(v) for m, v in bm.items() if m > eff_month), Decimal("0"))
    fut_a = sum((_dec(v) for m, v in am.items() if m > eff_month), Decimal("0"))
    changed = sorted(m for m in set(bm) | set(am)
                     if m > eff_month and _dec(bm.get(m, 0)) != _dec(am.get(m, 0)))
    return {
        "current_before": _amt(cur_b), "current_after": _amt(cur_a),
        "current_delta": _delta(cur_a - cur_b),
        "future_before": _amt(fut_b), "future_after": _amt(fut_a),
        "future_delta": _delta(fut_a - fut_b),
        "months_changed": len(changed),
        "last_period_before": before["periods"][-1][1].isoformat()[:7]
        if before["periods"] else None,
        "last_period_after": after["periods"][-1][1].isoformat()[:7]
        if after["periods"] else None,
    }


def _reclassification_events(root, month):
    ""















    return []


# V1 issued notes used a fixed window for end-of-month balance assertions.
_LEGACY_ASSERT_WINDOW_DAYS = 7


def cash_events(month, entries, *, ccys, window_days=_LEGACY_ASSERT_WINDOW_DAYS):
    ""













    from core.contracts.period import month_window
    from core.contracts.period import month_last_day
    from core import report_model as rm

    # 月份 → 日期一律借既有原语算（本模块**不导入时钟**，见
    # tests/test_notes.py::test_build_reads_no_clock 那道机械闸）：
    # `month_window()` 的右端就是「月末次日」= 余额截止日；断言窗口用序数
    # 加天数，同样不需要 timedelta。
    _, cutoff = month_window(str(month))
    me = month_last_day(str(month))
    lo, hi = me.toordinal(), me.toordinal() + window_days
    bals = rm.account_balances(entries, cutoff, ccys)
    cn = rm.cn_map(entries)

    asserted = {(e.account, e.amount.currency) for e in entries
                if isinstance(e, Balance) and lo <= e.date.toordinal() <= hi}

    out = []
    for acct in sorted(bals):
        l1, l2 = cn.get(acct, ("", ""))
        if l1 not in rm.BS_CASH_L1:
            continue
        for ccy in sorted(bals[acct]):
            v = bals[acct][ccy]
            if v >= 0:
                continue
            out.append({"kind": "cash_negative", "month": str(month),
                        "account": acct, "display": l2 or l1 or acct,
                        "cn_l1": l1, "cn_l2": l2,
                        "ccy": ccy, "amount": v,
                        "asserted": (acct, ccy) in asserted})
    return out


_cash_events = cash_events  # Legacy callers use this name.


def _account_events(root, month):
    """账户停用与删除。

    停用与删除在账本文件上落的是同一条 `close`——分得开它们的**只有**
    已删除登记（`config/deleted-accounts.yaml`，见 `core/account_delete.py`
    的文档串）。所以这里先把删除的那些捞出来，剩下的 close 才是停用；
    次序反了会把删除又当停用披露一遍。
    """
    from core.application import account_booking as booking
    from core.application.account_availability import retired_account_records

    deleted_rows = retired_account_records(root)
    gone = {r["account"] for r in deleted_rows}

    out = []
    for row in booking.list_accounts(root):
        cd = str(row.get("closed_date") or "")
        if not cd or cd[:7] != str(month) or row["account"] in gone:
            continue
        out.append({"kind": "account_close", "month": month, "row": row})

    groups = OrderedDict()
    for r in sorted(deleted_rows, key=lambda x: str(x.get("account"))):
        d, at = str(r.get("date") or ""), str(r.get("deleted_at") or "")
        if d[:7] != str(month) and at[:7] != str(month):
            continue
        inst = r.get("instance") or None
        key = ((inst or {}).get("channel", ""), (inst or {}).get("slot", ""),
               (inst or {}).get("label", "") or r["account"])
        g = groups.setdefault(key, {"kind": "account_delete", "month": month,
                                    "label": key[2], "instance": inst,
                                    "rows": []})
        g["rows"].append(r)
    out.extend(groups.values())
    return out


def events(root, month, entries=None, *, files, legacy=False):
    ""







    root = Path(root)
    month = str(month)
    pol, changes = files.policy_files.pair(root, missing_projection=True)
    out = (_genesis_events(month, pol, changes)
           + _change_events(root, month, pol, changes, files=files, legacy=legacy)
           + _reclassification_events(root, month)
           + _account_events(root, month))
    if entries is not None:
        window_days = _LEGACY_ASSERT_WINDOW_DAYS if legacy else coverage_window_at(month, pol, changes)
        out += cash_events(month, entries, ccys=files.policy_files.currencies(root), window_days=window_days)
    return out


# ── 固定模板（每类一款，CPA 披露口吻，引理由原文）────────────────

def _r_basis(ev):
    ""







    eff = ev["effective"] or {}
    fa = eff.get("fixed_assets") or {}
    cy = policy.functional_currency(eff)
    crypto = policy.crypto_measurement(eff)
    cm = policy.cost_method(eff)
    treat = policy.treatment(eff)
    method = policy.get("fixed_assets.method", "straight_line", eff)
    life = policy.get("fixed_assets.life_months", 36, eff)
    residual = policy.get("fixed_assets.residual_rate", 0.10, eff)
    start = policy.get("fixed_assets.start", "next_month", eff)
    sha = str((ev["genesis"] or {}).get("sha256") or "")
    threshold = fa.get("capitalize_min")
    threshold_display = _fmt_val(threshold)
    if ev.get("formatted_currency") and isinstance(threshold, dict):
        from core.policy_disclosures import threshold_text
        threshold_display = threshold_text(threshold)

    paras = [
        f"本账本自 {ev['month']} 起首次执行本套会计政策，该期间为首个会计"
        f"期间。会计政策基线已于首次结账时冻结"
        + (f"（基线指纹 {sha}）" if sha else "") +
        "，此后任何改动都必须以会计政策变更的形式留下生效期与理由。",
        f"记账本位币：{CCY_CN.get(cy, cy)}（{cy}）。外币业务按原币记录，"
        "月末按期末汇率折算，汇兑差额按全额重估法计入当期损益。",
        f"固定资产：{TREATMENT_CN.get(treat, treat)}；"
        f"折旧采用{METHOD_CN.get(method, method)}，"
        f"默认预计使用寿命 {life} 个月、预计净残值率 {_pct(residual)}，"
        f"{START_CN.get(start, start)}；"
        f"资本化门槛 {threshold_display}（IAS 16）。",
        f"加密资产：{CRYPTO_CN.get(crypto, crypto)}。",
        f"投资批次成本法：{COST_METHOD_CN.get(cm, cm)}"
        "（仅影响辅助账与分析列报，不影响三大表）。",
        "首次执行本套会计政策不构成会计政策变更，无须按 IAS 8.29 披露前期"
        "调整额；本期亦无前期比较数字需要重述。",
    ]
    return {"section": "basis", "kind": "basis",
            "id": f"genesis@{ev['month']}",
            "heading": f"首次执行本套会计政策（{ev['month']}）",
            "fields": {"genesis_month": ev["month"], "sha256": sha,
                       "functional_currency": cy},
            "paragraphs": paras}


def _before_cn(v):
    """「变更前」的措辞。None 不是「没有值」，是**未单独设定、沿用政策默认**
    （见 `policy_change.disclosures` 的键级重放）——写成「—」会被读成
    「原来是空的」，那是两回事。"""
    return "（原未单独设定，沿用政策默认）" if v is None else _fmt_val(v)


def _change_list_cn(rec):
    return "；".join(
        (f"{c['label']} 由 {c['before_text']} 变更为 {c['after_text']}" if "label" in c
         else f"{c['key']} 由 {_before_cn(c['before'])} 变更为 {_fmt_val(c['after'])}")
        for c in rec["changes"]) or "（记录未列明被改动的口径项）"


def _apply_paragraph(rec, month, *, legacy):
    """适用方式段：追溯要写清重述区间，未来适用要写明前期不重述。"""
    eff = str(rec.get("effective_from") or "")
    if str(rec.get("apply") or "prospective") != "retrospective":
        if rec.get("change_treatment") == "policy_change":
            return f"本账自 {eff} 起在相关交易中采用所列政策。", []
        return ("本次变更采用未来适用法，自生效期间起适用，"
                "前期比较数字不予重述（IAS 8.29(c)）。"), []
    if not legacy:
        impact = rec.get("restatement") or {}
        affected = impact.get("affected_months") or []
        paragraph = f"整项决议采用追溯适用法，自 {eff} 起适用。"
        if rec.get("before_archives"):
            description = (f"投资批次成本法自 {eff} 起用于投资辅助台账。" if
                           rec.get("change_treatment") == "supplemental_cost_basis" else
                           f"固定资产确认门槛自 {eff} 起追溯适用，已核对原始购置凭证与期初依据。")
            return (description +
                    f"本次重述覆盖 {'、'.join(affected)}，并保留对应的原发行版。"), affected
        if affected:
            paragraph += ("确认时的重出报表比较覆盖 "
                          f"{'、'.join(affected)}。历次已发行版本保留原口径。")
        elif "restatement" not in rec:
            paragraph += "决议记录中未列明重出报表的期间。"
        if rec.get("change_treatment") == "supplemental_cost_basis":
            paragraph = f"投资辅助台账自 {eff} 起采用调整后的批次成本口径。"
            if affected:
                paragraph += f"留存的旧式比较覆盖 {'、'.join(affected)}。"
        return paragraph, []
    months = _month_range(eff, month) if eff <= str(month) else []
    if not months:
        return ("本次变更声明为追溯适用，但生效期间晚于本期，"
                "本期尚无需要重述的比较数字。"), []
    return (f"本次变更采用追溯适用法：自 {eff} 起至本期 {month} 的各期"
            f"比较数字已按新政策重述，受影响期间为 "
            f"{'、'.join(months)}。上述各期当初已出具的报表按当时口径"
            "永久保留，可按结账口径调阅（archives/<期间>/v1…），"
            "重述不覆盖任何一版历史口径（IAS 8.29(c)）。"), months


def _r_change(ev):
    """会计政策变更 / 会计估计变更 / 技术参数调整——同一款骨架三种措辞。

    骨架相同不是偷懒：三者披露的要素本来就是同一组（性质、理由、适用
    方式、金额影响、依据），差别在**准则条款与措辞**，而那正是模板要
    固定下来的东西。
    """
    rec, month = ev["rec"], str(ev["month"])
    section = ev["kind"]
    supplemental = rec.get("change_treatment") == "supplemental_cost_basis"
    eff = str(rec.get("effective_from") or "")
    pending = eff > month
    when = (f"本期（{rec['decided_on']}）决议"
            if ev["attribution"].startswith("decided") else "本期")
    if ev["attribution"] == "restated":
        when = "本次重述"

    if supplemental:
        lead = (f"{when}调整投资辅助台账的批次成本口径，自 {eff} 起采用："
                f"{_change_list_cn(rec)}。")
    elif section == "control_param":
        lead = (f"{when}调整下列技术参数，自 {eff} 起生效："
                f"{_change_list_cn(rec)}。")
    else:
        lead = (f"{when}对下列会计{'政策' if section == 'policy_change' else '估计'}"
                f"作出变更，自 {eff} 起生效"
                + ("（本期尚未生效）" if pending else "")
                + f"：{_change_list_cn(rec)}。")

    paras = [lead, _quote(rec.get("reason"))]
    before_archive = rec.get("before_archives", {}).get(month)
    if before_archive:
        paras.append(f"本期报表按此决议重述，对照本期原发行版 {before_archive}。")

    recorded = rec.get("effect_scope") == "decision"
    legacy = ev.get("legacy", False)
    retrospective = rec["apply"] == "retrospective"
    if rec.get("application_basis"):
        restated = []
        paras.append(rec["application_basis_text"])
    elif supplemental:
        restated = []
        if retrospective:
            para, restated = _apply_paragraph(rec, month, legacy=legacy)
            paras.append(para)
        else:
            paras.append(f"投资辅助台账自 {eff} 起按调整后的批次成本口径列示。")
    elif section == "control_param":
        paras.append("技术参数调整不构成会计政策变更或会计估计变更，"
                     "不适用 IAS 8 的调整额披露要求，此处列示备查。")
        restated = []
        if not legacy and retrospective:
            para, _ = _apply_paragraph(rec, month, legacy=legacy)
            paras.append(para)
    elif section == "estimate_change" and (legacy or not retrospective):
        paras.append("会计估计变更按 IAS 8.36 未来适用："
                     "以前期间已确认的金额不作调整，前期比较数字不予重述。")
        restated = []
    else:
        p, restated = _apply_paragraph(rec, month, legacy=legacy)
        paras.append(p)

    lines = list(rec.get("effect_lines") or [])
    effect_heading = ("整项决议的影响（确认时）：" if recorded or (not legacy and retrospective)
                      else "对本期及以后期间的影响：")
    paras.append((effect_heading + "；".join(lines) + "。")
                 if lines else "本次变更无可量化的金额影响。")
    if pending and supplemental:
        paras.append("投资辅助台账将在所选月份起采用新口径。")
    elif pending:
        paras.append("本次调整于本期尚未生效，未影响本期三大表数字。"
                     if section == "control_param" else
                     "本次变更于本期尚未生效，未影响本期三大表数字；"
                     "已决议而尚未生效这一事实本身按 IAS 8.30 的精神在此披露。")
    paras.append(
        f"披露依据：{rec.get('disclosure_ref') or '不适用（非会计变更）'}；"
        f"准则依据：{rec.get('standard') or '—'}。")

    return {"section": section, "kind": section, "id": rec["id"],
            "heading": f"{rec['id']}：{rec['basis_cn']}（自 {eff} 起生效）",
            "fields": {
                "effective_from": eff,
                "decided_on": rec.get("decided_on"),
                "attribution": ev["attribution"],
                "apply": rec.get("apply"), "apply_cn": rec.get("apply_cn"),
                "basis": rec.get("basis"), "basis_cn": rec.get("basis_cn"),
                "disclosure_ref": rec.get("disclosure_ref"),
                "standard": rec.get("standard"),
                "reason": (rec.get("reason") or "").strip(),
                "pending": pending,
                "restated_months": restated,
                **({"before_archive": before_archive} if before_archive else {}),
                **({"application_basis": rec["application_basis"]} if "application_basis" in rec else {}),
                **({"change_treatment": rec["change_treatment"]} if "change_treatment" in rec else {}),
                **({"decision_effect": rec["decision_effect"]} if "decision_effect" in rec else {}),
                **({
                    "effect_scope": rec["effect_scope"],
                    "restatement": rec["restatement"],
                    "decision_items": [{k: c[k] for k in ("key", "before", "after", "tier", "standard")}
                                       for c in rec["changes"]],
                } if recorded else {}),
                "changes": [{"key": c["key"], "before": _fmt_val(c["before"]),
                             "after": _fmt_val(c["after"]),
                             "tier_cn": c["tier_cn"], "standard": c["standard"]}
                            for c in rec["changes"]],
                "effect_lines": lines,
            },
            "paragraphs": paras}


def _r_estimate_change(ev):
    """会计估计变更。逐件折旧的那些额外给出**直算的**当期与未来影响。"""
    item = _r_change(ev)
    e = ev.get("effect")
    if ev.get("source") != "durable" or not e:
        return item
    name, ccy = ev.get("item_name", ""), ev.get("ccy", "CNY")
    eff = str(ev["rec"].get("effective_from") or "")
    extra = [
        f"对当期的影响：固定资产「{name}」本期计提折旧 "
        f"{e['current_after']} {ccy}，变更前口径下应为 "
        f"{e['current_before']} {ccy}，当期折旧费用变动 "
        f"{e['current_delta']} {ccy}。",
        f"对以后期间的影响：自 {eff} 之后共 {e['months_changed']} 个期间的"
        f"计提额发生变化，以后期间折旧合计由 {e['future_before']} {ccy} "
        f"变为 {e['future_after']} {ccy}（{e['future_delta']} {ccy}）；"
        f"折旧计提期末由 {e['last_period_before'] or '—'} 变为 "
        f"{e['last_period_after'] or '—'}。",
        "上述金额按本次结账时点的台账与生效政策，用折旧引擎逐期实算前后"
        "两套计划相减取得，随本期附注一并归档。",
    ]
    if "estimate_index" in ev["rec"]:
        extra[0] = (f"对当期的影响：按本条估计计算，固定资产「{name}」的本期折旧"
                    f"由 {e['current_before']} {ccy} 变为 {e['current_after']} {ccy}"
                    f"（{e['current_delta']} {ccy}）。")
        extra[2] = ("上述金额按本次结账时点的台账与生效政策比较纳入本条估计前后的折旧计划。"
                    "后续估计的影响在相应条目列示。")
    # 直算影响**替换**掉骨架里那段冻结影响，不是补在它后面：登记时冻结的
    # 「月折旧 A → B」比的是决议当天的政策基线，而直算比的是本期实际生效的
    # 基线（例如同月还改过默认年限，两个反事实就不是一回事）。两句都摆进
    # 同一份附注，读者会看到两组对不上的数字，而两组各自都没错——一份文档
    # 里只许有一个口径。冻结值仍由《台账与附注》工作簿按 IAS 8 量化披露列示。
    #
    # 骨架末两段固定是「影响」+「披露依据」：逐件估计变更的生效月恒等于
    # 报告月（归属规则如此），不会出现 pending 那一段。
    paras = item["paragraphs"]
    item["paragraphs"] = paras[:-2] + extra + paras[-1:]
    fields = dict(item["fields"], item_name=name, ccy=ccy, direct_effect=e)
    # 冻结值改名保存：机读消费方要么用 direct_effect（附注口径），要么显式
    # 去取 frozen_effect_lines（登记口径），不会不小心把两者混着用
    fields["frozen_effect_lines"] = fields.pop("effect_lines", [])
    item["fields"] = fields
    item["heading"] = (f"{ev['rec']['id']}：固定资产「{name}」折旧估计变更"
                       f"（自 {eff} 起适用）")
    return item


def _material_error_notes(record, month):
    """Show this month's original comparison, and disclose all comparatives at the next issue."""
    disclosure = month == record.get("disclosure_month")
    periods = record["months"] if disclosure else [p for p in record["months"] if p["month"] == month]
    if not periods:
        return []
    opening = record["opening"]
    paragraphs = ["错报性质：" + record["reason"], "原发行时可取得的资料：" + record["evidence"]]
    for period in periods:
        paragraphs.append(f"{period['month']} 的原发行版为 {period['before_archive']}，更正版为 {period['after_archive']}。")
        for table in period["statements"]:
            for row in table["rows"]:
                paragraphs.append(f"{table['title']} · {row['label']}：{row['before']} → {row['after']} "
                                  f"{row['unit']}（调整 {row['delta']}）。")
        if not any(table["rows"] for table in period["statements"]):
            paragraphs.append("该月列报项目金额经核对无差额。")
    if opening["available"]:
        if not opening["rows"]:
            paragraphs.append(f"{opening['month']} 期初各列报余额经核对无调整。")
        for row in opening["rows"]:
            paragraphs.append(f"{opening['month']} 期初{row['label']}：{row['before']} → {row['after']} "
                              f"{row['unit']}（调整 {row['delta']}）。")
    else:
        paragraphs.append("期初影响未能量化：" + opening["reason"])
    fields = dict(change_treatment="prior_period_error", nature=record["reason"], evidence=record["evidence"],
                  attribution="comparatives" if disclosure else "restated_month", opening=opening)
    if disclosure:
        fields["comparatives"] = periods
    else:
        fields.update({k: periods[0][k] for k in ("before_archive", "after_archive", "statements")})
    return [dict(section="material_prior_error", kind="material_prior_error", id=record["id"],
                 heading=f"{month} 重大前期差错更正", paragraphs=paragraphs, fields=fields)]


def _r_reclassification(ev):
    """列报项目重分类（机制预留：事件源见 `_reclassification_events`）。"""
    moves = list(ev.get("moves") or [])
    lead = "；".join(
        f"「{m.get('item', '')}」由「{m.get('from', '')}」重分类至"
        f"「{m.get('to', '')}」"
        + (f"，金额 {m.get('amount')} {m.get('ccy', '')}"
           if m.get("amount") is not None else "")
        for m in moves) or "（记录未列明重分类项目）"
    paras = [
        f"本期对下列列报项目作出重分类：{lead}。",
        _quote(ev.get("reason")),
        ("比较数字已按新的列报口径重述，重分类不改变任何一期的净利润与"
         "净资产（IAS 1.41）。" if ev.get("restated") else
         "重分类仅影响列报归属，不改变任何一期的净利润与净资产；"
         "前期比较数字未作调整（IAS 1.41）。"),
        "披露依据：IAS 1.41；准则依据：IAS 1.41-42。",
    ]
    return {"section": "reclassification", "kind": "reclassification",
            "id": str(ev.get("id") or f"reclass@{ev.get('month')}"),
            "heading": f"列报项目重分类（{ev.get('month')}）",
            "fields": {"decided_on": ev.get("decided_on"),
                       "restated": bool(ev.get("restated")),
                       "moves": moves,
                       "reason": str(ev.get("reason") or "").strip()},
            "paragraphs": paras}


def _r_cash_negative(ev):
    ""




    name, acc, ccy = ev["display"], ev["account"], ev["ccy"]
    ccy_cn = CCY_CN.get(ccy, ccy)
    amt = _amt(ev["amount"])
    paras = [
        f"期末「{name}」（科目 {acc}）余额为 {amt} {ccy_cn}，为负数；"
        f"该科目在资产负债表列于「货币资金」项下，并计入现金流量表的"
        f"现金及等价物。",
    ]
    if ev.get("asserted"):
        paras.append(
            "该期末余额在系统中有余额核对记录。是否构成实际欠款，仍须结合"
            "核对来源、交收安排及开户机构说明确认，不能仅凭负号认定其负债性质。")
    else:
        paras.append(
            "该余额由本期及以前各期已入账收付推导，当前没有独立的期末余额"
            "核对依据。需进一步核实期初余额、资金转入及交收记录；不能据此"
            "认定为实际透支，也不能直接归因为跨期结算。")
    paras.append(
        "该余额不作单独列报，与货币资金项下其余成员合并列示；"
        "期末汇率折算与其余货币资金成员同口径。")
    return {"section": "cash", "kind": "cash_negative",
            "id": f"cash-negative:{acc}:{ccy}",
            "heading": f"货币资金期末负余额：「{name}」",
            "fields": {"account": acc, "display": name,
                       "cn_l1": ev.get("cn_l1"), "cn_l2": ev.get("cn_l2"),
                       "ccy": ccy, "amount": amt,
                       "asserted": bool(ev.get("asserted"))},
            "paragraphs": paras}


def _display(row):
    return row.get("cn_l2") or row.get("cn_l1") or row["account"]


def _r_account_close(ev):
    row = ev["row"]
    name, acc = _display(row), row["account"]
    cd = row.get("closed_date")
    from core import account_dates
    opened=account_dates.display(row.get('date'),row)
    opening_text=f'该科目开户日为 {opened}。' if opened else '未提供实际启用日期。'
    paras = [
        f"本期停用账户「{name}」（科目 {acc}），停用日 {cd}；"
        +opening_text,
        "停用后，该账户的历史交易与已出具的报表保持不变；"
        "自停用日起不再记账。",
        "停用可以再次启用，该账户仍在账户列表中列示——这是它与账户删除"
        "的分界。",
    ]
    return {"section": "account_close", "kind": "account_close", "id": acc,
            "heading": f"停用账户「{name}」（{acc}）",
            "fields": {"account": acc, "display": name, "closed_date": cd,
                       "opened": opened,
                       "cn_l1": row.get("cn_l1"), "cn_l2": row.get("cn_l2")},
            "paragraphs": paras}


def _r_account_delete(ev):
    rows = list(ev["rows"])
    accs = [r["account"] for r in rows]
    months = sorted({m for r in rows for m in (r.get("months") or [])})
    entries = sum(int(r.get("entries") or 0) for r in rows)
    at = sorted({str(r.get("deleted_at") or "") for r in rows if r.get("deleted_at")})
    dates = sorted({str(r.get("date") or "") for r in rows if r.get("date")})
    dropped = [r["account"] for r in rows if r.get("mode") == "drop"]

    paras = [
        f"本期删除账户「{ev['label']}」"
        + (f"（账本中展开为 {len(accs)} 个科目：{'、'.join(accs)}）"
           if len(accs) > 1 else f"（科目 {accs[0]}）")
        + f"，删除登记日 {'、'.join(at) or '—'}，账本停用日 "
        f"{'、'.join(dates) or '—'}。",
        "删除为向后删除：该账户的历史交易与已出具的报表保持不变"
        + (f"（涉及 {len(months)} 个会计期间、共 {entries} 笔交易）"
           if months or entries else "")
        + "；自删除日起不再记该账户的账，账户列表中不再列示。",
    ]
    if dropped:
        paras.append(
            f"其中 {'、'.join(dropped)} 从未被任何分录引用，科目声明已一并"
            "摘除，无历史需要保留。")
    paras.append("删除不可撤销，也不能重新启用；如需再次使用同一家机构，"
                 "应新建账户。")
    return {"section": "account_delete", "kind": "account_delete",
            "id": "|".join(accs),
            "heading": f"删除账户「{ev['label']}」",
            "fields": {"label": ev["label"], "instance": ev.get("instance"),
                       "accounts": [
                           {"account": r["account"],
                            "mode": r.get("mode"),
                            "mode_cn": DELETE_MODE_CN.get(r.get("mode"),
                                                          r.get("mode")),
                            "date": r.get("date"),
                            "deleted_at": r.get("deleted_at"),
                            "entries": int(r.get("entries") or 0),
                            "months": list(r.get("months") or [])}
                           for r in rows],
                       "months": months, "entries": entries},
            "paragraphs": paras}


#: 事件类型 → 模板。**表里没有的类型安全跳过**——将来新增事件源时，
#: 生成器不会因为撞上一个还没写模板的 kind 就让整次结账失败。
RENDERERS = {
    "basis": _r_basis,
    "policy_change": _r_change,
    "estimate_change": _r_estimate_change,
    "control_param": _r_change,
    "supplemental_cost_basis": _r_change,
    "reclassification": _r_reclassification,
    "cash_negative": _r_cash_negative,
    "account_close": _r_account_close,
    "account_delete": _r_account_delete,
}


def render(evs):
    """事件流 → 已套模板的条目列表。未知事件类型安全跳过（不报错）。"""
    out = []
    for ev in evs:
        fn = RENDERERS.get(str((ev or {}).get("kind") or ""))
        if fn is None:
            continue
        item = fn(ev)
        if item is not None:
            out.append(item)
    return out


# ── 组装 ────────────────────────────────────────────────────────

def build(root, month, entries, *, files, version=NOTES_VERSION):
    ""





















    root = Path(root)
    month = str(month)
    if not MONTH_RE.fullmatch(month):
        raise NotesError(f"月份格式应为 YYYY-MM：{month}")

    month_events = events(root, month, entries, files=files, legacy=version == LEGACY_NOTES_VERSION)
    if version >= 3:
        for event in month_events:
            if event["kind"] == "basis":
                event["formatted_currency"] = True
    items = render(month_events)
    if version >= 3:
        for record in files.material_prior_errors(root):
            items.extend(_material_error_notes(record, month))
    by_section = {}
    kinds = {}
    kind_sections = {}
    for it in items:
        by_section.setdefault(it["section"], []).append(it)
        kinds[it["kind"]] = kinds.get(it["kind"], 0) + 1
        # 章节归属取自 `KIND_SECTION`（声明的那一份真相），不取条目自己的
        # `section`——两者本该一致，但前者是可被测试对拎的声明，后者是模板里
        # 的一句字面量。兜底回落到条目的 `section`，理由同 `render()` 跳过
        # 未知 kind：一类还没登记完的新事件不该让整次结账失败；「忘了登记」
        # 由测试在开发期拦（源码扫 `"kind":` 字面量），不由用户在结账时撞上。
        kind_sections.setdefault(
            it["kind"], KIND_SECTION.get(it["kind"], it["section"]))

    sections, n = [], 0
    for spec in SECTIONS:
        rows = by_section.get(spec["key"], [])
        if not rows and not spec["always"]:
            continue
        n += 1
        sections.append({
            "key": spec["key"], "no": _ordinal(n), "title": spec["title"],
            "standard": spec["standard"],
            "empty": not rows,

            "note": spec["empty_note"] if not rows else None,
            "items": rows,
        })
    return {"version": version, "month": month, "sections": sections,
            **({"formats": note_formats(kinds)} if version >= 3 else {}),
            "summary": {
                "events": len(items),
                "kinds": {k: kinds[k] for k in sorted(kinds)},










                "kind_sections": {k: kind_sections[k] for k in sorted(kinds)},
            }}
