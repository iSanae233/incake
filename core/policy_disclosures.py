"""Read policy and asset-estimate disclosures at the requested accounting month."""
import copy
from decimal import Decimal

from core.presentation_amounts import currency_amount
from core.domain.accounting_policy import make_id
from core.domain.policy_catalog import OPTIONS, SETTINGS
from core.domain.policy_decisions import decision_items
from core.domain import accounting_changes, policy_rules as policy


DISCLOSURE_BASIS = {
    "change_in_policy":   ("IAS 8.29", "会计政策变更"),
    "change_in_estimate": ("IAS 8.39-40", "会计估计变更"),
    "control_param":      (None, "技术参数调整"),
}

APPLY_CN = {
    "prospective": "未来适用，前期不重述",
    "retrospective": "追溯适用，重述前期",
}

_BASIS_BY_TIER = {
    "policy": "change_in_policy",
    "estimate": "change_in_estimate",
    "technical": "control_param",
}

_REPORT_DELTAS = {
    "net_delta": "净利润",
    "assets_delta": "资产",
    "liabs_delta": "负债",
    "equity_delta": "权益",
}




UNQUANTIFIED = {
    "change_in_estimate":
        "本次变更未改变既有折旧计划；对以后期间的影响取决于生效后发生的交易，"
        "在变更时点无法可靠估计（IAS 8.40）",
    "change_in_policy":
        "本次变更不产生对以前期间的调整额；对以后期间的影响取决于生效后发生的"
        "交易，在变更时点无法可靠量化（IAS 8.29(c)-(e)：于可行范围内披露）",
    "control_param":
        "技术参数调整，不构成会计政策或会计估计变更，无须按 IAS 8 披露调整额",
}


def _effect_lines(am, *, recorded=False):
    """把 effect 字典还原成披露口径的文字。

    没有量化影响时不能留白——空白会被读成「影响为零」，而「无法估计」本身
    就是准则要求披露的事实。
    """
    e = am.get("effect") or {}
    out = []
    mb, ma = e.get("monthly_before"), e.get("monthly_after")
    if recorded and e.get("monthly_by_currency"):
        for row in e["monthly_by_currency"]:
            before, after = Decimal(row["before"]), Decimal(row["after"])
            out.append(f"生效月折旧（{row['currency']}）{before:,.2f} → {after:,.2f}（差额 {after-before:+,.2f}）")
    elif mb is not None and ma is not None:
        if recorded:
            before, after = Decimal(str(mb)), Decimal(str(ma))
            out.append(f"月折旧比较 {before:,.2f} → {after:,.2f}"
                       f"（差额 {after - before:+,.2f}）")
        elif abs(float(mb) - float(ma)) > 0.005:
            out.append(f"自生效月起月折旧 {float(mb):,.2f} → {float(ma):,.2f}"
                       f"（每月 {float(ma) - float(mb):+,.2f}）")
    lb, la = e.get("last_period_before"), e.get("last_period_after")
    if lb and la and str(lb) != str(la):
        out.append(f"折旧计提期末 {lb} → {la}")
    n = int(e.get("entries_rewritten") or 0)
    r = int(e.get("restated_closed_months") or 0)
    if n:
        prefix = "预览预计重算" if recorded else "重算"
        out.append(f"{prefix}折旧分录 {n} 条，其中落在已结账期间 {r} 条" if r
                   else f"{prefix}折旧分录 {n} 条，未触及已结账期间")
    if not recorded and not out:
        basis = am.get("basis") or "control_param"
        out.append(UNQUANTIFIED.get(basis, UNQUANTIFIED["control_param"]))
    return out


def _restatement_impact(restatement, *, before_archives):
    """Project the decision-time comparison without treating missing rows as zero."""
    def deltas(values):
        return {key: format(Decimal(str(values[key])), "+.2f")
                for key in _REPORT_DELTAS if values.get(key) is not None}

    affected = restatement["affected_months"]
    rows = {row["month"]: row for row in restatement["months"]}
    periods = []
    for month in affected:
        row = rows.get(month, {})
        available = row.get("available") is True
        before_archive = before_archives.get(month)
        period = {"month": month, "available": available, **(deltas(row) if available else {})}
        if before_archive:
            period["before_archive"] = before_archive
            for key in ("portfolio_costs", "portfolio_cost_status", "capitalization_review", "statements_unchanged"):
                if key in row:
                    period[key] = copy.deepcopy(row[key])
        periods.append(period)
    return {
        "affected_months": affected,
        "months": periods,
        "cumulative": (deltas(restatement["cumulative"])
                       if periods and all(row["available"] for row in periods) else None),
    }


def displayed_currency(value, unit, *, grouped=False):
    amount = Decimal(str(value))
    shown = currency_amount(amount, unit, grouped=grouped)
    if amount and Decimal(shown.replace(",", "")) == 0:
        return "不足 0.01" if amount > 0 else "负值，绝对额不足 0.01"
    return shown


def threshold_text(values):
    return "；".join(f"{unit} {displayed_currency(amount, unit)}" for unit, amount in values.items()) or "未设置"


def _subcent_change(before, after, unit):
    delta = Decimal(str(after)) - Decimal(str(before))
    if delta and abs(delta) < Decimal("0.01"):
        verb = "提高" if delta > 0 else "降低"
        return f"{unit} 门槛{verb}不足 0.01，按登记的精确门槛判断。"
    return ""


def _restatement_lines(impact, *, report_month):
    base = impact.get("currency", "CNY")
    def amounts(row):
        return "、".join(f"{label} {row[key]}" for key, label in _REPORT_DELTAS.items()
                        if key in row)

    lines = []
    for row in impact["months"]:
        month = row["month"]
        rendered = amounts(row)
        if rendered and row.get("before_archive"):
            lines.append(f"{month} 重述差额（对照原发行版 {row['before_archive']}，{base}）：{rendered}")
        elif rendered:
            lines.append(f"{month} 重出预览差额（{base}）：{rendered}")
        else:
            lines.append(f"{month} 缺少可比数据，金额影响无法量化")
        if report_month is None or month == str(report_month):
            portfolio = row.get("portfolio_costs") or []
            for position in portfolio:
                before, after = Decimal(position["before"]), Decimal(position["after"])
                delta = Decimal(position["delta"])
                lines.append(f"{month} {position['name']}（{position['symbol']}）投资台账批次成本 "
                             f"{before:,.2f} → {after:,.2f} {position['currency']}（差额 {delta:+,.2f}）")
            if "capitalization_review" in row:
                review = row["capitalization_review"]
                unit = review["currency"]
                before = displayed_currency(review["before"], unit)
                after = displayed_currency(review["after"], unit)
                lines.append(f"{month} 的{unit}资本化门槛由 {before} 调至 {after}。"
                             + _subcent_change(review["before"], review["after"], unit))
                for group, label in (("opening", "期初"), ("purchases", "当期购置")):
                    for asset in review.get(group, []):
                        lines.append(f"{label}「{asset['name']}」原始购置金额 {displayed_currency(asset['original_amount'], asset['original_currency'])} "
                                     f"{asset['original_currency']}，在两种门槛下均确认为固定资产。")
            if row.get("statements_unchanged"):
                lines.append(f"{month} 四张财务报表金额与原发行版一致。"
                             + ("上述差额反映投资台账的批次成本。" if portfolio else ""))
            elif portfolio and all(Decimal(row[key]) == 0 for key in _REPORT_DELTAS):
                lines.append(f"{month} 所列各项报表摘要差额均为零，投资台账按上列批次成本列示")
    cumulative = impact["cumulative"]
    if cumulative:
        net = cumulative.get("net_delta")
        ending = "、".join(f"{label} {cumulative[key]}" for key, label in _REPORT_DELTAS.items()
                           if key != "net_delta" and key in cumulative)
        if net is not None:
            lines.append(f"净利润累计差额（{base}）：{net}")
        if ending:
            lines.append(f"最后一个受影响月的期末差额（{base}）：{ending}")
    return lines


def policy_value_text(key, value):
    """Format a policy value as used in the policy disclosures."""
    if value is None:
        return "未设置"
    if key == "fixed_assets.life_months":
        return f"{value} 个月"
    if key == "fixed_assets.residual_rate":
        return f"{(Decimal(str(value)) * 100).normalize():f}%"
    if key == "audit.coverage_window_days":
        return f"{value} 天"
    if isinstance(value, dict):
        return "；".join(f"{currency} {amount}" for currency, amount in value.items()) or "未设置"
    if isinstance(value, str):
        return OPTIONS.get(value, value)
    return str(value)


def _item_text(item, *, formatted):
    key = item["key"]
    setting = SETTINGS.get(key)
    def show(value):
        if formatted and key == "fixed_assets.capitalize_min" and isinstance(value, dict):
            return threshold_text(value)
        return policy_value_text(key, value)

    return {
        "label": setting.label if setting else "会计设置",
        "before_text": show(item["before"]),
        "after_text": show(item["after"]),
    }


def _amendment_records(am, items, *, legacy, report_month, base):
    """Project policy items into disclosure categories, preserving legacy records."""
    recorded = not legacy and "items" in am
    categorized = recorded and am.get("change_treatment") is not None
    groups = {}
    if not recorded:
        groups[(am.get("basis") or "control_param", None)] = []
    for item in items:
        basis = (_BASIS_BY_TIER.get(item["tier"], "control_param") if recorded
                 else am.get("basis") or "control_param")
        treatment = accounting_changes.treatment_code(item["key"], item["tier"], am.get("application_basis")) if categorized else None
        groups.setdefault((basis, treatment), []).append({
            **item, "tier_cn": policy.TIER_CN[item["tier"]], **(_item_text(item, formatted=categorized) if recorded else {}),
        })

    apply = am.get("apply") or "prospective"
    effect = am.get("effect") or {}
    decision_impact = effect.get("restatement")
    before_archives = (am.get("issued_restatement") or {}).get("before_archives", {}) if recorded else {}
    impact = (_restatement_impact(decision_impact, before_archives=before_archives)
              if recorded and decision_impact is not None else None)
    lines = _effect_lines(am, recorded=recorded or (not legacy and apply == "retrospective"))
    if categorized:
        for item in items:
            if item["key"] == "fixed_assets.capitalize_min" and isinstance(item["before"], dict):
                for unit in sorted(item["before"].keys() & item["after"].keys()):
                    message = _subcent_change(item["before"][unit], item["after"][unit], unit)
                    if message:
                        lines.append(message)
    if impact is not None:
        if base != "CNY":
            impact["currency"] = base
        lines += _restatement_lines(impact, report_month=report_month)
    if not lines:
        lines = ["本次决议未记录可可靠量化的金额影响"]

    for (basis, treatment), changes in groups.items():
        ref, label = DISCLOSURE_BASIS.get(basis, (None, basis))
        supplemental = treatment == "supplemental_cost_basis"
        if supplemental:
            ref, label = "投资辅助台账的成本口径说明", "投资辅助台账口径调整"
        standard = "；".join(sorted({c["standard"] for c in changes}))
        yield {
            "id": am.get("id"),
            "effective_from": str(am.get("effective_from") or ""),
            "basis": basis,
            "basis_cn": label,
            "disclosure_ref": ref,
            "standard": standard if recorded else am.get("standard") or standard,
            "apply": apply,
            "apply_cn": ("自选定月份起调整投资辅助台账口径"
                         if supplemental else APPLY_CN.get(apply, apply)),
            "decided_on": am.get("decided_on"),
            **({"change_treatment": treatment,
                "decision_effect": {key: copy.deepcopy(value) for key, value in effect.items()
                                    if key != "restatement"}} if treatment else {}),
            "reason": (am.get("reason") or "").strip(),
            **({"application_basis": am["application_basis"],
                "application_basis_text": accounting_changes.application_basis_text(am["application_basis"])}
               if categorized and basis == "change_in_policy" and not supplemental and "application_basis" in am else {}),
            "changes": changes,
            "effect_lines": lines,
            **({"effect_scope": "decision", "restatement": impact} if recorded else {}),
            **({"before_archives": before_archives} if before_archives and impact is not None else {}),
        }


def _asset_records(asset_rows, *, legacy):
    labels = (("life_months", "折旧年限"), ("residual_rate", "残值率"),
              ("method", "折旧方法"))
    standard = "IAS 16.51；IAS 8.36"
    basis = "change_in_estimate"
    ref, label_cn = DISCLOSURE_BASIS[basis]
    for item in asset_rows:
        name = item.get("name", "")
        asset_id = item.get("id", "")
        if not legacy and not asset_id:
            asset_id = make_id(name, str(item.get("date", "")), item.get("cost", 0))
        state = {key: item.get(key) for key, _ in labels}
        sequence = {}
        for index, estimate in enumerate(ordered_estimates(item)):
            eff = str(estimate.get("from") or "")
            changes = []
            for key, label in labels:
                value = estimate.get(key)
                if value is None:
                    continue
                changes.append({
                    "key": f"固定资产「{name}」{label}",
                    "before": state[key],
                    "after": value,
                    "tier": "estimate",
                    "tier_cn": policy.TIER_CN["estimate"],
                    "standard": standard,
                })
                state[key] = value
            if not changes:
                continue
            seq = sequence[eff] = sequence.get(eff, 0) + 1
            identity = f"{asset_id}@{eff}"
            if not legacy and seq > 1:
                identity += f"#{seq}"
            yield {
                "id": identity,
                "effective_from": eff,
                "basis": basis,
                "basis_cn": label_cn,
                "disclosure_ref": ref,
                "standard": standard,
                "apply": "prospective",
                "apply_cn": APPLY_CN["prospective"],
                "decided_on": estimate.get("decided_on"),
                "reason": (estimate.get("reason") or "").strip(),
                "changes": changes,
                "effect_lines": _effect_lines({"basis": basis, "effect": estimate.get("effect") or {}}),
                **({"asset_id": asset_id, "estimate_index": index} if not legacy else {}),
            }


def ordered_estimates(item):
    """The depreciation engine applies same-month estimates in registration order."""
    return sorted(item.get("estimates") or [], key=lambda estimate: str(estimate.get("from", "")))


def _record_order(rec):
    month = rec["effective_from"]
    asset = rec.get("asset_id")
    return month, f"{asset}@{month}" if asset else str(rec["id"]), rec.get("estimate_index", 0)


def _project(month, *, changes_document, asset_rows, pol, legacy=False):
    ""



















    ch = changes_document
    base = copy.deepcopy((ch["genesis"] or {}).get("body") or {})
    effective_recs, future = [], []
    for am in ch["amendments"]:
        settings = am.get("set") or {}
        if legacy:
            # V1 observed keys in insertion order within a single amendment.
            items = []
            for dotted, new in settings.items():
                items.extend(decision_items({"set": {dotted: new}}, base, pol))
                policy._set_dotted(base, dotted, new)
        else:
            items = decision_items(am, base, pol)
            for dotted, new in settings.items():
                policy._set_dotted(base, dotted, copy.deepcopy(new))
        for rec in _amendment_records(am, items, legacy=legacy, report_month=month, base=policy.functional_currency(pol)):
            if month and rec["effective_from"] > str(month):
                if not legacy and "items" in am and str(rec["decided_on"] or "")[:7] > str(month):
                    continue
                future.append(rec)
            else:
                effective_recs.append(rec)

    amendments = [*effective_recs, *future]
    if asset_rows is not None:
        for rec in _asset_records(asset_rows, legacy=legacy):
            bucket = future if (month and rec["effective_from"] > str(month)) else effective_recs
            bucket.append(rec)
        for lst in (effective_recs, future):
            lst.sort(key=_record_order)

    return {
        "genesis_month": (ch["genesis"] or {}).get("month"),
        "effective": effective_recs,
        "future": future,
        **({"legacy": True} if legacy else {}),
    }, amendments


def disclosures(month, *, changes_document, asset_rows, pol, legacy=False):
    document, _ = _project(month, changes_document=changes_document, asset_rows=asset_rows,
                           pol=pol, legacy=legacy)
    return document


def records_for_notes(month, *, changes_document, asset_rows, pol, legacy=False):
    document, amendments = _project(month, changes_document=changes_document, asset_rows=asset_rows,
                                    pol=pol, legacy=legacy)
    return amendments, [*document["effective"], *document["future"]]
