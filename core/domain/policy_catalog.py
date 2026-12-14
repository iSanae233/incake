"""Policy controls and their supported changes over explicit ledger facts."""

from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal
import re

from core.domain import policy_rules as policy


@dataclass(frozen=True)
class PolicySetting:
    label: str
    group: str
    default: object
    effect: str
    mode: str = "professional"
    editor: str | None = None
    retrospective: bool = False
    user_facing: bool = False
    initialization_field: str | None = None


CURRENCY = "记账与列报币种"
DURABLE = "固定资产购置"
DEPRECIATION = "固定资产折旧"
FX = "外币折算"
FAIR_VALUE = "公允价值计量"
CRYPTO = "加密资产"
STAKING = "质押收益"
AUDIT = "对账控制"
INVEST = "投资分析"


SETTINGS = {
    "functional_currency": PolicySetting(
        "记账本位币", CURRENCY, "CNY", "作为本位币金额及折算的基础。首次建账支持人民币。",
        "fixed", user_facing=True),
    "currencies": PolicySetting(
        "列报币种范围", CURRENCY, ["CNY", "HKD", "USD", "EUR"], "作为报表及月末计量的法币范围。"),
    "fixed_assets.treatment": PolicySetting(
        "固定资产购置处理", DURABLE, "capitalize", "影响生效月起的购置识别与固定资产确认。",
        "effective_month", "choice", user_facing=True, initialization_field="fixed_assets_treatment"),
    "fixed_assets.capitalize_min": PolicySetting(
        "固定资产确认门槛", DURABLE, {}, "影响生效月起购置识别与手工资本化确认。采用费用化时门槛不参与判断。",
        "effective_month", "currency_amounts", retrospective=True, user_facing=True, initialization_field="capitalize_min"),
    "fixed_assets.capitalize_sources": PolicySetting(
        "购置自动识别的支出科目", DURABLE, [], "账户来源识别按当前配置判断哪些支出可建议登记为固定资产。"),
    "fixed_assets.cost_account": PolicySetting(
        "固定资产原值科目", DURABLE, "Assets:FixedAssets:Cost", "指定固定资产成本分录的目标科目。"),
    "fixed_assets.method": PolicySetting(
        "默认折旧方法", DEPRECIATION, "straight_line", "按月应用于使用这项默认估计的资产。逐件独立估计依其登记。",
        "effective_month", "choice"),
    "fixed_assets.life_months": PolicySetting(
        "默认使用年限", DEPRECIATION, 36, "按月调整使用默认年限资产的剩余折旧，单位为月。",
        "effective_month", "integer"),
    "fixed_assets.residual_rate": PolicySetting(
        "默认净残值率", DEPRECIATION, "0.10", "按月调整使用默认残值率资产的可折旧金额。",
        "effective_month", "decimal"),
    "fixed_assets.start": PolicySetting(
        "折旧开始月份", DEPRECIATION, "next_month", "折旧引擎按当前设置计算各资产首期。修改会重排已有折旧计划。"),
    "fixed_assets.rounding": PolicySetting(
        "折旧金额舍入规则", DEPRECIATION, "ROUND_HALF_UP", "折旧引擎按当前规则计算各期金额。修改会影响历史折旧试算。"),
    "fx.method": PolicySetting(
        "外币折算方法", FX, "full_revaluation", "汇兑引擎采用月末全额重估。", "fixed"),
    "fx.base_month": PolicySetting(
        "汇兑开账月", FX, "2026-06", "作为汇兑重估的基准月，由首次建账开始月的前一月确定。", "initialization"),
    "fx.first_month": PolicySetting(
        "首个汇兑入账月", FX, "2026-07", "汇兑损益从首次建账选定的开始月生成。", "initialization"),
    "fx.pnl_account": PolicySetting(
        "汇兑损益科目", FX, "Income:FXGainLoss", "指定月末汇兑重估分录的损益科目。"),
    "fx.technical_equity": PolicySetting(
        "汇兑重估对冲科目", FX, "Equity:FXTranslation", "用于重估分录对冲及报表排除同一对冲科目。"),
    "fair_value.first_month": PolicySetting(
        "首个公允价值计量月", FAIR_VALUE, "2026-07", "月末公允价值计量从首次建账选定的开始月执行。", "initialization"),
    "fair_value.pnl_account": PolicySetting(
        "公允价值变动损益科目", FAIR_VALUE, "Income:FairValueChange", "指定公允价值调整分录的损益科目。"),
    "fair_value.unit_cost": PolicySetting(
        "按行情逐项重估的持仓", FAIR_VALUE, {}, "登记持仓的计价币与调整科目，供行情、计量和持仓读取使用。"),
    "fair_value.snapshot": PolicySetting(
        "按净值登记的持仓", FAIR_VALUE, {}, "登记使用净值快照作为计量依据的持仓账户，供月度核对和计量使用。"),
    "fair_value.snapshot_window_days": PolicySetting(
        "净值取证窗口天数", FAIR_VALUE, 5, "计量与行情缺口检查使用当前配置选择可用的月末净值证据。"),
    "fair_value.cost_method": PolicySetting(
        "投资成本法", INVEST, "weighted_average", "影响投资分析及投资台账的持仓成本和损益拆分。三大报表金额维持原口径。",
        "effective_month", "choice", retrospective=True, user_facing=True),
    "crypto.measurement": PolicySetting(
        "加密资产计量方式", CRYPTO, "fair_value", "从建账首月统一确定加密资产是否按月末公允价值重计量。",
        "opening_basis", "choice", user_facing=True, initialization_field="crypto_measurement"),
    "crypto.staking.recognize": PolicySetting(
        "质押收益确认时点", STAKING, "on_receipt_fair_value", "质押入账按到账日公允价值确认收入。", "fixed"),
    "crypto.staking.gross_presentation": PolicySetting(
        "质押收益列示方式", STAKING, True, "质押收入与抽成按毛额分别登记。", "fixed"),
    "crypto.staking.income_account": PolicySetting(
        "质押收益科目", STAKING, "Income:Invest:Staking", "Kraken 识别入账采用当前配置登记质押收入。"),
    "crypto.staking.fee_account": PolicySetting(
        "质押抽成科目", STAKING, "Expenses:Invest:Fees", "Kraken 识别入账采用当前配置登记质押抽成。"),
    "crypto.staking.ledger_types": PolicySetting(
        "纳入质押的流水类型", STAKING, ["staking", "reward", "earn"], "Kraken 识别使用当前配置判断哪些流水属于质押收益。"),
    "matching.merge": PolicySetting(
        "跨来源同笔匹配方式", "来源识别", "exact", "控制尚未入账月份的重复记录合并，保留原件与既有发行。"),
    "audit.tolerance": PolicySetting(
        "核对容许尾差", AUDIT, "0.005", "账本体检使用当前配置判定负余额和缺少月末断言的账户。"),
    "audit.allow_negative": PolicySetting(
        "允许负余额的科目", AUDIT, [], "账本体检使用此配置豁免指定科目的日终负余额检查。"),
    "audit.coverage_window_days": PolicySetting(
        "账单覆盖窗口天数", AUDIT, 7, "自生效月起，月末核对与附注按所选天数查找余额依据。",
        "effective_month", "integer"),
    "invest.benchmark": PolicySetting(
        "投资收益对比基准", INVEST, None, "适用期间的投资分析在账本有该标的报价时计算基准收益。",
        "effective_month", "symbol"),
}

# These report-wide rules have no per-ledger selector.
FIXED_REPORTING_RULES = (
    {"id": "accrual_basis", "label": "正式报表确认基础", "description": "收入与费用按权责发生制确认。"},
    {"id": "daily_receipts_payments", "label": "日常收付", "description": "按实际收付日统计，自有账户调拨和投资买卖本金另行列示。"},
    {"id": "historical_profit_currency", "label": "历史损益折算", "description": "当前报表引擎保留各确认月的本位币损益，以后月份汇率变化计入当期。"},
    {"id": "counterparty_presentation", "label": "普通往来列报", "description": "普通往来按科目原侧列示，负余额保留负数。已明确关联的历史明细归入主科目。"},
)


USER_FACING = {key for key, spec in SETTINGS.items() if spec.user_facing}


OPTIONS = {
    "capitalize": "符合条件的购置登记为资产",
    "expense": "购置计入当期费用",
    "straight_line": "直线法",
    "double_declining": "双倍余额递减法",
    "weighted_average": "加权平均",
    "fifo": "先进先出",
    "fair_value": "按月末公允价值计量",
    "cost": "按成本计量",
}

_METADATA = {"locked", "profile", "version"}
_MISSING = object()
_AMOUNT = re.compile(r"-?(?:0|[1-9][0-9]{0,14})(?:\.[0-9]{1,8})?")
_RATIO = re.compile(r"-?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")
# Coverage searches through the end of this inclusive window. The next
# month-end can be only 28 days away, and is evidence for a different period.
_MAX_COVERAGE_DAYS = 27


def value_at(key, policy_body):
    """Read an explicit setting or its engine default from a supplied body."""
    spec = SETTINGS.get(key)
    value = policy.get(key, spec.default if spec else None, policy_body)
    if key == "fixed_assets.capitalize_min" and value is not None and not isinstance(value, dict):
        return {ccy: format(amount, "f") for ccy, amount in policy.capitalize_min(policy_body).items()}
    return deepcopy(policy.normalized(key, value))


def _availability(key, spec, *, pol, closed, has_genesis):
    if spec is None:
        return "unknown_policy_key", "此键没有登记为可修订设置。"
    if spec.mode == "initialization":
        return "initialization_only", "首次建账时按开始月份确定。"
    if policy.classify(key, pol)[0] == "immutable":
        return "locked", "此设置已固定，不能通过政策修订修改。"
    if spec.editor is None:
        return "professional_configuration", "此项由专业账本配置管理。改动前须核对其适用范围。"
    if spec.mode == "opening_basis" and closed:
        return "measurement_basis", "已有结账月份。要采用不同的加密资产计量基础，请以变更日为界另建账本。"
    if not has_genesis:
        return "baseline_required", "请先完成首次建账，或在专业建账登记确认初始政策基线。"
    return None, None


def _editor(key, spec, pol):
    if spec.editor is None:
        return None
    editor = {"type": spec.editor}
    if spec.editor == "choice":
        editor["options"] = [{"value": value, "label": OPTIONS[value]}
                             for value in sorted(policy.IMPLEMENTED[key])]
    elif spec.editor == "currency_amounts":
        editor.update(currencies=policy.currencies(pol),
                      required_currency=policy.functional_currency(pol),
                      min=0, integer_digits=15, fraction_digits=8)
    elif key == "fixed_assets.life_months":
        editor.update(min=1, max=1200, unit="月")
    elif key == "fixed_assets.residual_rate":
        editor.update(min=0, max=1, unit="比率")
    elif key == "audit.coverage_window_days":
        editor.update(min=0, max=_MAX_COVERAGE_DAYS, unit="天")
    elif spec.editor == "symbol":
        editor["nullable"] = True
    return editor


INITIALIZATION_FIELDS = {
    spec.initialization_field: key
    for key, spec in SETTINGS.items()
    if spec.initialization_field is not None
}


def initialization_controls(pol):
    """Describe the choices supported by the ordinary initialization draft."""
    controls = []
    for field, key in INITIALIZATION_FIELDS.items():
        spec = SETTINGS[key]
        row = {"field": field, "label": spec.label}
        if spec.editor == "choice":
            row["options"] = _editor(key, spec, pol)["options"]
        controls.append(row)
    return controls


def _unregistered_keys(document, prefix=""):
    for name, value in document.items():
        if not prefix and name in _METADATA:
            continue
        key = f"{prefix}{name}"
        if key in SETTINGS:
            continue
        if isinstance(value, dict) and value:
            yield from _unregistered_keys(value, key + ".")
        else:
            yield key


def policy_keys(pol, *, closed, has_genesis):
    """Describe all supported keys, including defaults absent from older files."""
    keys = []
    for key in sorted(set(SETTINGS) | set(_unregistered_keys(pol))):
        spec = SETTINGS.get(key)
        tier, basis = policy.classify(key, pol)
        code, message = _availability(key, spec, pol=pol, closed=closed, has_genesis=has_genesis)
        apply_modes = []
        if code is None:
            apply_modes.append("prospective")
            if spec.retrospective and closed:
                apply_modes.append("retrospective")
        keys.append({
            "key": key,
            "value": value_at(key, pol),
            "configured": policy.get(key, _MISSING, pol) is not _MISSING,
            "tier": tier,
            "tier_cn": policy.TIER_CN[tier],
            "basis": basis,
            "editable": code is None,
            "implemented": sorted(policy.IMPLEMENTED.get(key, ())) or None,
            "user_facing": key in USER_FACING,
            "label": spec.label if spec else key,
            "group": spec.group if spec else "旧账配置",
            "effect": spec.effect if spec else None,
            "mode": spec.mode if spec else "professional",
            "editor": _editor(key, spec, pol) if spec else None,
            "availability": {"code": code, "message": message, "apply_modes": apply_modes},
            "initialization_field": spec.initialization_field if spec else None,
        })
    return keys


def _decimal_text(value):
    if isinstance(value, str):
        return value
    if type(value) in (int, float):
        return format(Decimal(str(value)), "f")
    return ""


def valid_threshold_amount(value):
    text = _decimal_text(value)
    return bool(_AMOUNT.fullmatch(text)) and Decimal(text) >= 0


def _threshold_error(value, editor):
    if not isinstance(value, dict) or editor["required_currency"] not in value:
        return "请保留本位币门槛，并按币种提交门槛表。"
    if set(value) - set(editor["currencies"]):
        return "门槛币种必须属于本账本列报币种。"
    if not all(valid_threshold_amount(amount) for amount in value.values()):
        return "门槛必须为非负十进制金额，最多 15 位整数和 8 位小数。"
    return None


def _value_error(key, value, editor):
    kind = editor["type"]
    if kind == "choice":
        if not isinstance(value, str) or value not in policy.IMPLEMENTED[key]:
            choices = "、".join(option["label"] for option in editor["options"])
            return "unimplemented", f"{key} 的取值尚未实现。请选择：{choices}。"
    elif kind == "currency_amounts":
        error = _threshold_error(value, editor)
        if error is not None:
            return "invalid_value", error
    elif kind == "integer":
        if type(value) is not int or not editor["min"] <= value <= editor["max"]:
            return "invalid_value", f"请填写 {editor['min']} 到 {editor['max']} 之间的整数，单位为{editor['unit']}。"
    elif kind == "decimal":
        text = _decimal_text(value)
        if not _RATIO.fullmatch(text) or not editor["min"] <= Decimal(text) <= editor["max"]:
            return "invalid_value", "请填写 0 到 1 之间的净残值率。"
    elif kind == "symbol" and value is not None:
        if not isinstance(value, str) or any(char.isspace() or not char.isprintable() for char in value):
            return "invalid_value", "请输入账本行情使用的标的代码，或清空对比基准。"
    return None


def key_blocking(key, value, *, pol, closed, apply):
    """Validate a changed key before preview or publication, with no reads or writes."""
    spec = SETTINGS.get(key)
    code, message = _availability(key, spec, pol=pol, closed=closed, has_genesis=True)
    if code is not None:
        return [{"code": code, "key": key, "msg": message}]

    error = _value_error(key, value, _editor(key, spec, pol))
    if error is not None:
        code, message = error
        return [{"code": code, "key": key, "msg": message}]

    if apply == "retrospective" and policy.classify(key, pol)[0] == "estimate":
        return [{"code": "estimate_prospective", "key": key,
                 "msg": f"{spec.label}属于会计估计，请选择未来适用。"}]
    if apply == "retrospective" and (not spec.retrospective or not closed):
        return [{"code": "retrospective_unavailable", "key": key,
                 "msg": f"{spec.label}当前没有可用的追溯适用方式。"}]
    return []


def _same_number(before, after):
    try:
        return Decimal(str(before)) == Decimal(str(after))
    except ArithmeticError:
        return False


def same_value(key, before, after):
    if key == "fixed_assets.capitalize_min" and isinstance(before, dict):
        return before.keys() == after.keys() and all(_same_number(before[c], after[c]) for c in before)
    if key == "fixed_assets.residual_rate":
        return _same_number(before, after)
    if key == "invest.benchmark":
        return (before or None) == (after or None)
    return before == after
