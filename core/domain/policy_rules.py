"""Policy interpretation and validation over already obtained accounting facts."""
from decimal import Decimal
import re

from core.domain.accounting_policy import (
    accum_through, capitalize_min, capitalize_sources, cost_account, cost_method,
    crypto_measurement, currencies, depreciation_schedule, digest_document, effective,
    functional_currency, initial_policy, invest_benchmark, ordered_changes as _ordered_changes,
    set_dotted as _set_dotted, setting, snapshot, treatment, unit_cost,
)











# 值 → 当前代码里真正实现了的取值集合
IMPLEMENTED = {
    "fixed_assets.treatment": {"capitalize", "expense"},
    "fixed_assets.method": {"straight_line", "double_declining"},
    "fixed_assets.start": {"next_month", "same_month"},
    "fixed_assets.rounding": {"ROUND_HALF_UP", "ROUND_HALF_EVEN", "ROUND_DOWN",
                              "ROUND_UP", "ROUND_CEILING", "ROUND_FLOOR"},
    "fx.method": {"full_revaluation"},
    "fair_value.cost_method": {"weighted_average", "fifo"},
    "crypto.measurement": {"fair_value", "cost"},
    "crypto.staking.recognize": {"on_receipt_fair_value"},
    # 跨源同笔合并：exact = 精确轮（两侧 serial 相符且金额一致）合并挂双来源，
    # off = 只诊断不改账。**退化轮（仅日期/币种/金额）没有实现分支**，写
    # fallback/all 之类的值会被这道闸拒绝——理由见 core/matching.merge_plan()
    "matching.merge": {"exact", "off"},
}








BOOL_ALIASES = {
    "matching.merge": {False: "off", True: "exact"},
}


def normalized(key, value):
    """把 YAML 解析出来的值归一成该键的字符串取值（见 BOOL_ALIASES）。"""
    alias = BOOL_ALIASES.get(key)
    if alias is not None and isinstance(value, bool):
        return alias[value]
    return value













CLASSIFICATION = {
    "functional_currency":                   ("immutable", "IAS 21.13/21.35"),
    "currencies":                            ("technical", "IAS 8.41-42"),

    # 资本化 vs 一律费用化：改的是确认口径，属会计政策变更（未来适用，
    # extract 按分录月取生效值，天然不重述前期）
    "fixed_assets.treatment":                ("policy",    "IAS 16.7-10；IAS 8.14"),
    "fixed_assets.capitalize_min":           ("policy",    "IAS 16.9；IAS 8.23-25"),
    "fixed_assets.capitalize_sources":       ("technical", "IAS 8.5"),
    "fixed_assets.cost_account":             ("technical", "IAS 1.41"),

    "fixed_assets.method":                   ("estimate",  "IAS 16.61"),
    "fixed_assets.life_months":              ("estimate",  "IAS 16.51；IAS 8.36"),
    "fixed_assets.residual_rate":            ("estimate",  "IAS 16.51/16.54"),
    "fixed_assets.start":                    ("policy",    "IAS 16.55"),
    "fixed_assets.rounding":                 ("estimate",  "IAS 8 32A/34A"),

    "fx.method":                             ("immutable", "IAS 8.14；IAS 21.39"),
    "fx.base_month":                         ("immutable", "fx_reval 在此月断言 S≡0"),
    "fx.first_month":                        ("immutable", "逐月铺 S(m)−S(m−1)"),
    "fx.pnl_account":                        ("technical", "IAS 1.41"),
    "fx.technical_equity":                   ("technical", "技术对冲科目，不列报"),

    "fair_value.first_month":                ("immutable", "IFRS 1.6、D5-D7 过渡日"),
    "fair_value.pnl_account":                ("technical", "IAS 1.41"),
    "fair_value.unit_cost":                  ("policy",    "IAS 8.34；IFRS 13.9"),
    "fair_value.snapshot":                   ("policy",    "IAS 8.16(a)；IFRS 13.24"),
    "fair_value.snapshot_window_days":       ("technical", "IFRS 13.9；IAS 10.8-10"),









    "fair_value.cost_method":                ("policy",    "IAS 2.25 类比；IFRS 9 计量列报"),



    "crypto.measurement":                    ("policy",    "IAS 8.14；IFRS 13"),
    "crypto.staking.recognize":              ("immutable", "IAS 8.10-12；IFRIC 2019-06"),
    "crypto.staking.gross_presentation":     ("immutable", "IAS 1.32-35"),
    "crypto.staking.income_account":         ("technical", "IAS 1.41"),
    "crypto.staking.fee_account":            ("technical", "IAS 1.41"),
    "crypto.staking.ledger_types":           ("technical", "IAS 8.41-42"),






    "matching.merge":                        ("technical", "IAS 8.41-42"),

    "audit.tolerance":                       ("technical", "IAS 1.7 重要性下沿"),
    "audit.allow_negative":                  ("technical", "内控降级"),
    "audit.coverage_window_days":            ("technical", "—"),

    # 投资视图（P5）：收益率对比的基准标的（如 "SPY"）。纯展示层参数——
    # 不构成任何确认/计量口径，改了不会让任何已出的数字失真，登记为
    # 技术参数（同 currencies 的分类理由）。
    "invest.benchmark":                      ("technical", "IAS 8.41-42"),
}

TIER_CN = {
    "immutable": "不可变",
    "policy": "会计政策变更",
    "estimate": "会计估计变更",
    "technical": "技术参数",
}


def classify(key, pol):
    """返回 (档位, 准则依据)。未登记的键按技术参数处理。

    locked 清单与本表是两个维度：locked 是「首次结账后冻结」的硬闸门，
    分类决定界面怎么问。不可变键必然在 locked 里，但反之不必然。
    """
    tier, basis = CLASSIFICATION.get(key, ("technical", "—"))
    p = pol
    if key in (p.get("locked") or []) and tier != "immutable":
        # 被冻结但分类不是不可变：仍按冻结处理，界面照实说明
        return "immutable", basis
    return tier, basis


class PolicyError(Exception):
    """政策文件本身有问题——加载即失败，不允许带病往下跑。"""


def require_supported_currency(pol):
    from datetime import date
    from core.domain.account_vocabulary import legal_tender

    base = functional_currency(pol)
    if not isinstance(base, str) or base not in legal_tender(date.today()):
        raise PolicyError("请选用有效法币作为记账本位币。")
    if base not in currencies(pol):
        raise PolicyError(f"账本政策 currencies 必须包含记账本位币 {base}。")


def validate(pol):
    """拒绝「写了但没实现」的取值。返回被检查的键数。"""
    p = pol
    require_supported_currency(p)
    for key, allowed in IMPLEMENTED.items():
        v = normalized(key, get(key, None, p))
        if v is None:
            continue
        if str(v) not in allowed:
            raise PolicyError(
                f"config/policy.yaml 的 {key} = {v!r} 当前没有实现。"
                f"可用取值：{sorted(allowed)}。"
                "改成未实现的值不会改变任何账务结果，只会让人以为口径变了。"
            )
    if get("crypto.staking.gross_presentation", True, p) is not True:
        raise PolicyError(
            "crypto.staking.gross_presentation = false 当前没有实现："
            "importers/kraken.py 固定按毛额三腿生成分录。"
            "轧差列报属会计政策变更，需先改引擎再改口径。"
        )
    return len(IMPLEMENTED) + 1


def _flat(d, prefix=""):
    out = {}
    for k, v in (d or {}).items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(_flat(v, key + "."))
        else:
            out[key] = v
    return out


def verify_frozen(pol, changes):
    """比对 locked 键与基线。返回被改动的键列表（空 = 通过）。

    没有基线时返回空——首次结账前政策本来就可以随便改。
    """
    g = changes["genesis"]
    if not g:
        return []
    p = pol
    base = _flat(g.get("body") or {})
    cur = _flat({k: v for k, v in p.items() if k not in ("locked", "profile", "version")})
    drift = []
    for key in p.get("locked") or []:
        b, c = base.get(key), cur.get(key)
        if b is None and c is None:
            continue
        if str(b) != str(c):
            drift.append({"key": key, "baseline": b, "current": c})
    return drift


class RetroactiveAmendment(PolicyError):
    """修订的生效月落在已结账月份，且**没有**声明追溯适用。

    带 `apply: retrospective` 的同一条修订走受控重述管道（P4b），不在此拦——
    见 `validate_amendments` 的语义表。
    """


def validate_amendments(closed_through, changes):
    ""































    for am in changes["amendments"]:
        eff = str(am.get("effective_from", ""))
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", eff):
            raise PolicyError(f"修订 {am.get('id')} 的 effective_from 应为 YYYY-MM：{eff}")
        retro = bool(closed_through and eff <= str(closed_through))
        retrospective = str(am.get("apply") or "prospective") == "retrospective"
        if (am.get("basis") == "change_in_estimate" and retrospective
                and not retro):
            raise PolicyError(
                f"修订 {am.get('id')}：会计估计变更不得追溯适用（IAS 8.36）")
        if retro and not retrospective:
            raise RetroactiveAmendment(
                f"修订 {am.get('id')} 的生效月 {eff} 落在已结账区间"
                f"（最后已结账月 {closed_through}）。这等于重述已经出过表的期间。"
                f"\n若本意是未来适用，把生效月改到 {_next_month(closed_through)} 或之后；"
                "\n若本意就是重述，把 apply 写成 retrospective——系统会先出一份"
                "全报表差异报告，确认后逐月重出，历次已结口径永久保留。"
            )
    return True


def _next_month(m):
    y, mo = int(m[:4]), int(m[5:7])
    return f"{y + mo // 12:04d}-{mo % 12 + 1:02d}"


def check(pol, changes, closed_through=None):
    """加载期总闸：未实现取值 + locked 漂移 + 修订未追溯。"""
    validate(pol)
    validate_amendments(closed_through, changes)
    drift = verify_frozen(pol, changes)
    if drift:
        lines = "\n".join(
            f"  {d['key']}：基线 {d['baseline']!r} → 现在 {d['current']!r}"
            for d in drift)
        raise PolicyError(
            "以下已锁定的会计政策与首次结账时的基线不一致：\n" + lines +
            "\n\n这些键一旦改动会让已结账月份的数字失真，且 bean-check 与 "
            "audit 查不出来。若确需变更，应走会计政策变更流程（记录变更理由、"
            "生效期间与影响），而不是直接改 config/policy.yaml。"
            "\n要放弃变更，把上述键改回基线值即可。"
        )
    return True



def get(dotted: str, default=None, pol=None):
    return setting(pol,dotted,default)


def audit_tolerance(pol):
    return Decimal(str(get("audit.tolerance","0.005",pol)))


def allow_negative(pol):
    return set(get("audit.allow_negative",[],pol) or [])


def effective_digest(month, pol, changes):
    return digest_document(effective(month,pol,changes))


def amendments_for(prefix, changes):
    return [am for am in changes["amendments"]
            if any(key.startswith(prefix) for key in (am.get("set") or {}))]


def matching_merge_mode(pol):
    ""
    value = str(normalized("matching.merge",get("matching.merge","exact",pol)) or "exact")
    return value if value in IMPLEMENTED["matching.merge"] else "exact"


def equity_account(pol):
    """Select the opening equity account from already acquired policy facts."""
    return get("opening.equity_account", "Equity:Opening-Balances", pol or {})
