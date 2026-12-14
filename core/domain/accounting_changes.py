"""IFRS treatment guidance and field labels for the ledger's generated notes."""

# A standard's treatment is distinct from which changes the ledger can execute.
_TREATMENTS = (
    ("policy_change", "自愿变更会计政策", "retrospective", "IAS 8.14、19、22–27、29",
     "只有新政策提供可靠且更相关的信息才可变更。原则上追溯调整比较数字及最早列报期间受影响的期初权益。",
     ("nature", "reason", "comparatives", "opening_equity", "impracticability")),
    ("standard_transition", "首次采用新订或修订准则", "transition_provisions", "IAS 8.19、22–28",
     "先遵循该准则的专门过渡条款。没有适用的专门条款时，原则上追溯适用。",
     ("standard", "nature", "transition", "comparatives", "opening_equity", "impracticability")),
    ("initial_revaluation", "首次采用固定资产或无形资产重估政策", "asset_standard_revaluation", "IAS 8.17–18；IAS 16／IAS 38",
     "首次采用重估政策依相应资产准则处理重估。账本当前没有通用重估操作。",
     ("standard", "nature", "effective_from")),
    ("prospective_estimate", "因新信息变更会计估计", "prospective", "IAS 8.34–40",
     "影响在变更当期及受影响的以后期间确认。例如重新估计设备的剩余寿命或残值。",
     ("nature", "reason", "current_effect", "future_effect", "unquantified_reason")),
    ("prior_period_error", "重大前期差错", "retrospective_restatement", "IAS 8.41–49",
     "当时已可取得的可靠资料遭遗漏或误用，造成重大错报，在发现后首份获准报出的报表中重述比较数字；必要时调整最早列报期初余额。",
     ("nature", "comparatives", "opening_equity", "impracticability")),
    ("impracticability", "无法切实可行地追溯", "earliest_practicable", "IAS 8.23–27、43–48、50–53",
     "经一切合理努力仍不可行时，从最早切实可行的日期起处理，披露原因、起点和处理方式。无法计算的金额保持缺失。",
     ("reason", "effective_from", "transition", "impracticability")),
    ("new_transactions", "新的或实质不同的交易", "initial_application", "IAS 8.16",
     "对实质不同的交易，或以往未发生或不重大的交易首次采用适当政策，通常从相关交易开始核算。",
     ("nature", "effective_from")),
    ("supplemental_cost_basis", "投资辅助台账成本口径", "register_presentation", "本账投资台账；持仓按公允价值计量",
     "本账的加权平均和先进先出改变投资批次成本。可按原始成交重列表内批次成本，并对照原发行版。",
     ("nature", "reason", "comparatives", "portfolio_costs", "before_archive")),
    ("technical_configuration", "技术控制参数", "operational", "账本控制规则",
     "在适用期间按新参数执行核对，变更另列备查。",
     ("nature", "effective_from", "reason")),
    ("fixed_rule", "固定或只读口径", "read_only", "账本能力目录",
     "可在政策目录查看当前口径及其依据。具体建账与调整权限由每个设置的能力字段给出。",
     ()),
)

_FIELD_LABELS = {
    "nature": "变更性质及前后口径", "reason": "理由和依据", "comparatives": "各期比较数字及受影响项目",
    "opening_equity": "最早列报期初的受影响权益或余额", "impracticability": "无法追溯的原因及最早可行期间",
    "standard": "准则名称", "transition": "过渡条款及适用方式", "current_effect": "本期影响",
    "future_effect": "以后期间影响", "unquantified_reason": "无法可靠估计的说明",
    "effective_from": "生效期间", "portfolio_costs": "逐项原币批次成本", "before_archive": "原发行版本",
}


def treatment_catalog():
    return [dict(code=code, label=label, application=application, reference=reference, explanation=explanation,
                 disclosure_fields=[{"key": key, "label": _FIELD_LABELS[key]} for key in fields])
            for code, label, application, reference, explanation, fields in _TREATMENTS]


def treatment_code(key, tier, application_basis=None):
    if tier == "immutable":
        return "fixed_rule"
    if key == "fair_value.cost_method":
        return "supplemental_cost_basis"
    if tier == "policy" and application_basis and key in CAPITALIZATION_KEYS:
        return {"required_transition": "standard_transition", "earliest_practicable": "impracticability"}.get(
            application_basis["code"], "policy_change")
    return {"policy": "policy_change", "estimate": "prospective_estimate",
            "technical": "technical_configuration"}[tier]


def decision_treatment(items, application_basis=None):
    codes = {treatment_code(item["key"], item["tier"], application_basis) for item in items}
    return next(iter(codes)) if len(codes) == 1 else "mixed"


CAPITALIZATION_KEYS = {"fixed_assets.treatment", "fixed_assets.capitalize_min"}
_BASIS_OPTIONS = {
    "no_prior_period_effect": ("前期比较数字无影响", ()),
    "required_transition": ("准则的专门过渡条款规定未来适用", ("standard_reference",)),
    "earliest_practicable": ("自最早切实可行的期间起适用", ("earliest_practicable_from",)),
}


def application_basis_options(required):
    return {"required": required, "options": [
        {"code": code, "label": label, "required_fields": ["reason", "confirmed", *extra]}
        for code, (label, extra) in _BASIS_OPTIONS.items()
    ]}


def application_basis_problem(value, effective_month):
    if not isinstance(value, dict):
        return "请说明前期比较数字的影响，或未来适用的准则依据。"
    choice = _BASIS_OPTIONS.get(value.get("code")) if isinstance(value.get("code"), str) else None
    if not choice:
        return "请选择前期无影响、专门过渡条款或最早切实可行期间。需要调整历史资产凭证时应单独重演。"
    _, extra = choice
    if value.keys() != {"code", "reason", "confirmed", *extra} or value.get("confirmed") is not True:
        return "请提供并确认所选适用依据的必填项目。"
    if not all(isinstance(value[k], str) and value[k].strip() for k in ("reason", *extra)):
        return "请说明相关事实、适用条款或经合理努力仍无法追溯的原因。"
    if "earliest_practicable_from" in extra and value["earliest_practicable_from"] != effective_month:
        return "最早切实可行的期间须与此次开始适用的期间一致。"
    return None


def application_basis_text(value):
    label, _ = _BASIS_OPTIONS[value["code"]]
    qualifier = value.get("standard_reference") or value.get("earliest_practicable_from")
    return f"{label}（{qualifier}）。{value['reason']}" if qualifier else f"{label}。{value['reason']}"




_CHANGE_ROWS = (
    ("change_treatment", "变更类别", "code"),
    ("decided_on", "决议日", "date"), ("effective_from", "生效月", "month"),
    ("reason", "变更理由", "text"), ("application_basis", "适用依据", "application_basis"), ("standard", "依据", "text"), ("apply_cn", "适用方式", "text"),
    ("decision_items", "逐项调整", "policy_items"), ("changes", "前后对照", "changes"),
    ("before_archive", "原发行版本", "edition"), ("decision_effect", "确认时的影响", "decision_effect"),
    ("restatement", "逐月重述影响", "period_comparison"), ("effect_lines", "影响说明", "text_list"),
)
_NOTE_ROWS = {
    "policy_change": _CHANGE_ROWS, "control_param": _CHANGE_ROWS, "supplemental_cost_basis": _CHANGE_ROWS,
    "estimate_change": _CHANGE_ROWS + (("direct_effect", "本期与以后期间折旧影响", "asset_schedule"),),
    "basis": (("genesis_month", "建账月", "month"), ("functional_currency", "本位币", "currency")),
    "material_prior_error": (("nature", "错报性质", "text"), ("evidence", "当时可取得的资料", "text"),
                             ("before_archive", "原发行版本", "edition"), ("after_archive", "更正版本", "edition"),
                             ("statements", "当期各报表项目调整", "statement_differences"),
                             ("comparatives", "前期比较金额", "period_comparison"),
                             ("opening", "最早比较期间期初余额", "opening_balances")),
    "reclassification": (("decided_on", "决议日", "date"), ("moves", "重分类前后项目", "moves"),
                         ("reason", "理由", "text"), ("restated", "是否重述比较数字", "boolean")),
    "cash_negative": (("display", "账户", "text"), ("ccy", "原币", "currency"),
                      ("amount", "期末余额", "amount"), ("asserted", "有余额核对记录", "boolean")),
    "account_close": (("display", "停用账户", "text"), ("opened", "启用日期", "date"),
                      ("closed_date", "停用日期", "date")),
    "account_delete": (("accounts", "删除账户", "accounts"), ("months", "涉及月份", "months"),
                       ("entries", "涉及分录数", "integer")),
}


def note_formats(kinds=None):
    return {kind: [dict(key=k, label=label, type=value_type) for k, label, value_type in rows]
            for kind, rows in _NOTE_ROWS.items() if kinds is None or kind in kinds}
