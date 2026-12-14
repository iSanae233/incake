"""会计政策/估计变更的影响预览与写入。

预览必须**实算**：把候选政策注入内存，用真的折旧引擎逐件逐期算一遍再 diff。
估算出来的数字会让用户在错误的信息上做不可逆的决定——这页存在的全部意义
就是让人在按下确认前真的知道会发生什么。

纯计算，无副作用，不写任何文件。写入是另一个函数，且**不自动跑结账脚本**
——预览与执行分离，是这套系统一贯的做法。
"""
from core.contracts import request_memo
from core.contracts.errors import CorrectionError

import copy
import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import yaml

from core.contracts.period import MONTH
from core.domain.accounting_policy import increased_threshold, scheduled_setting
from core.domain import accounting_changes, policy_catalog, policy_decisions, policy_rules as policy
from core import notes as note_view, restate
from core.application import month_status as month_state

PolicyError = policy.PolicyError


class ChangeError(Exception):
    """变更请求本身不合法。"""


class Conflict(Exception):
    """政策文件在编辑期间被改过。"""


def _flat(d, prefix=""):
    out = {}
    for k, v in (d or {}).items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and k not in ("unit_cost", "snapshot",
                                             "capitalize_min"):
            out.update(_flat(v, key + "."))
        else:
            out[key] = v
    return out


def rev_of(root, *, publication):
    """两个政策文件的联合指纹，作乐观锁。"""
    with publication.reading(root):
        return publication.revision(publication.documents(root))


USER_FACING = policy_catalog.USER_FACING























_CCY_CN = {"CNY": "人民币", "HKD": "港币", "USD": "美元", "EUR": "欧元"}
_DEP_METHOD_CN = {"straight_line": "年限平均法", "double_declining": "双倍余额递减法"}
_DEP_START_CN = {"next_month": "购置次月", "same_month": "购置当月"}
_TREATMENT_CN = {"capitalize": "按固定资产入账并分期折旧",
                 "expense": "一次性计入当期费用"}
_CRYPTO_CN = {"fair_value": "公允价值", "cost": "成本"}
_COST_METHOD_CN = {"weighted_average": "加权平均", "fifo": "先进先出"}
_FX_METHOD_CN = {"full_revaluation": "全额重估法"}
_RECOGNIZE_CN = {"on_receipt_fair_value": "到账日公允价值"}


def _num(v):
    """数值 → 不带尾零的定点字符串。**禁浮点**：一律 `Decimal(str(v))`。"""
    try:
        return format(Decimal(str(v)).normalize(), "f")
    except (InvalidOperation, ValueError, TypeError):
        return str(v)


def _pct_cn(v):
    try:
        return format((Decimal(str(v)) * 100).normalize(), "f") + "%"
    except (InvalidOperation, ValueError, TypeError):
        return str(v)


def _count(v):
    return len(v) if isinstance(v, (dict, list, tuple)) else (0 if v is None else 1)


def _ccy_amounts_cn(v):
    """{"CNY": 800, "HKD": 550} → 「人民币 800、港币 550」。"""
    if not isinstance(v, dict):
        return _num(v)
    return "、".join(f"{_CCY_CN.get(str(k), str(k))} {_num(x)}"
                     for k, x in v.items()) or "—"


def _ccys_cn(v):
    if isinstance(v, (list, tuple)):
        return "、".join(_CCY_CN.get(str(x), str(x)) for x in v) or "—"
    return _CCY_CN.get(str(v), str(v))


def _pick(table, v, fallback=None):
    """取值词表查表。查不到时退回 `fallback`（缺省是「调整」型措辞），
    **绝不把取值字面量原样摆进句子**——那是实现词。"""
    hit = table.get(str(v))
    return hit if hit is not None else fallback


#: 键 → (键族, 一句模板)。模板签名 `(old, new) -> str`，返回不带句号的短句。
#:
#: 定义域是 `config/policy-template.yaml` 的全部键加 `invest.benchmark`
#: （模板里注释掉、`config/policy.py:CLASSIFICATION` 有登记）。**加新政策键
#: 时这里要同时加一行**——不加不会红，但摘要会退回兜底句，等于新键在变更
#: 记录里永远说不出自己是谁（`tests/test_policy_summary.py` 用
#: CLASSIFICATION 对拎，漏登记即红）。
SUMMARY_TEMPLATES = {
    # ── 币种域 ────────────────────────────────────────────────
    "functional_currency": ("币种域", lambda o, n: f"记账本位币改为{_ccys_cn(n)}"),
    "currencies": ("币种域", lambda o, n: f"报表纳入的币种改为{_ccys_cn(n)}"),

    # ── 大件资本化 ────────────────────────────────────────────
    "fixed_assets.treatment": ("大件资本化", lambda o, n: (
        "大件购置改为" + _pick(_TREATMENT_CN, n, "按新口径处理"))),
    "fixed_assets.capitalize_min": ("大件资本化", lambda o, n: (
        f"大件入账门槛改为{_ccy_amounts_cn(n)}")),
    "fixed_assets.capitalize_sources": ("大件资本化", lambda o, n: (
        f"参与大件识别的支出范围调整（现 {_count(n)} 项）")),
    "fixed_assets.cost_account": ("大件资本化",
                                  lambda o, n: "固定资产的入账去向调整"),

    # ── 折旧口径 ──────────────────────────────────────────────
    "fixed_assets.method": ("折旧口径", lambda o, n: (
        "折旧方法改为" + _pick(_DEP_METHOD_CN, n, "另一种计提方法"))),
    "fixed_assets.life_months": ("折旧口径",
                                 lambda o, n: f"默认折旧年限改为 {_num(n)} 个月"),
    "fixed_assets.residual_rate": ("折旧口径",
                                   lambda o, n: f"预计净残值率改为 {_pct_cn(n)}"),
    "fixed_assets.start": ("折旧口径", lambda o, n: (
        "折旧改为自" + _pick(_DEP_START_CN, n, "新的起点") + "起计提")),
    "fixed_assets.rounding": ("折旧口径", lambda o, n: "折旧金额的取整方式调整"),

    # ── 公允价值计量范围（值域是科目清单）──────────────────────
    "fair_value.unit_cost": ("公允价值计量范围", lambda o, n: (
        f"按行情价逐一重估的持仓范围调整（现 {_count(n)} 项）")),
    "fair_value.snapshot": ("公允价值计量范围", lambda o, n: (
        f"按整体净值登记的持仓范围调整（现 {_count(n)} 项）")),

    # ── 公允价值其他 ──────────────────────────────────────────
    "fair_value.first_month": ("公允价值其他",
                               lambda o, n: f"公允价值计量的起始月份改为 {n}"),
    "fair_value.pnl_account": ("公允价值其他",
                               lambda o, n: "公允价值变动的记账去向调整"),
    "fair_value.snapshot_window_days": ("公允价值其他", lambda o, n: (
        f"净值取数的有效天数改为 {_num(n)} 天")),

    # ── 投资成本结转 ──────────────────────────────────────────
    "fair_value.cost_method": ("投资成本结转", lambda o, n: (
        "投资成本结转改按" + _pick(_COST_METHOD_CN, n, "新的批次口径"))),

    # ── 加密资产计量 ──────────────────────────────────────────
    "crypto.measurement": ("加密资产计量", lambda o, n: (
        "加密资产改按" + _pick(_CRYPTO_CN, n, "新的口径") + "计量")),

    # ── 质押收益 ──────────────────────────────────────────────
    "crypto.staking.recognize": ("质押收益", lambda o, n: (
        "质押收益改按" + _pick(_RECOGNIZE_CN, n, "新的时点") + "确认")),
    "crypto.staking.gross_presentation": ("质押收益", lambda o, n: (
        "质押收益与抽成改为" + ("分别列示" if n else "轧差列示"))),
    "crypto.staking.income_account": ("质押收益",
                                      lambda o, n: "质押收益的入账去向调整"),
    "crypto.staking.fee_account": ("质押收益",
                                   lambda o, n: "质押抽成的入账去向调整"),
    "crypto.staking.ledger_types": ("质押收益", lambda o, n: (
        f"计入质押收益的流水类型调整（现 {_count(n)} 项）")),

    # ── 外币折算 ──────────────────────────────────────────────
    "fx.method": ("外币折算", lambda o, n: (
        "外币折算改按" + _pick(_FX_METHOD_CN, n, "新的折算方法"))),
    "fx.base_month": ("外币折算", lambda o, n: f"外币折算的开账月改为 {n}"),
    "fx.first_month": ("外币折算", lambda o, n: f"外币折算的首个入账月改为 {n}"),
    "fx.pnl_account": ("外币折算", lambda o, n: "汇兑损益的记账去向调整"),
    "fx.technical_equity": ("外币折算",
                            lambda o, n: "外币折算的技术对冲去向调整"),

    # ── 跨源同笔 ──────────────────────────────────────────────
    "matching.merge": ("跨源同笔", lambda o, n: (
        "两份账单里出现的同一笔钱"
        + ("自动合并为一笔"
           if str(policy.normalized("matching.merge", n)) == "exact"
           else "只提示、不合并"))),

    # ── 校验层 ────────────────────────────────────────────────
    "audit.tolerance": ("校验层", lambda o, n: f"对账允许的尾差改为 {_num(n)}"),
    "audit.allow_negative": ("校验层", lambda o, n: (
        f"允许出现负余额的账户范围调整（现 {_count(n)} 项）")),
    "audit.coverage_window_days": ("校验层", lambda o, n: (
        f"账单覆盖检查的天数改为 {_num(n)} 天")),

    # ── 投资视图 ──────────────────────────────────────────────
    "invest.benchmark": ("投资视图", lambda o, n: (
        f"收益率对比的基准标的改为 {n}" if n
        else "不再设置收益率对比的基准标的")),
}

#: 值域是**科目清单**的键——只有这些键的 `changes[]` 带 `affected_accounts`。
#: 判据是「值本身是一组科目」，不是「值里提到了某个科目」：`fx.pnl_account`
#: 之类的单科目键，科目名就摆在 `from`/`to` 上，再抄一遍只是噪音。
ACCOUNT_LIST_KEYS = {
    "fixed_assets.capitalize_sources",   # 科目名列表
    "fair_value.unit_cost",              # 以科目名为键的表
    "fair_value.snapshot",               # 以科目名为键的表
    "audit.allow_negative",              # 科目名列表
}

#: 多键变更的摘要最多摆这么多句，其余收进「等 N 项」。
SUMMARY_MAX_CLAUSES = 3

GENESIS_SUMMARY_FAMILY = "建账基线冻结"


def _account_names(val):
    if isinstance(val, dict):
        return set(map(str, val.keys()))
    if isinstance(val, (list, tuple, set)):
        return set(map(str, val))
    if val is None:
        return set()
    return {str(val)}


def _affected_accounts(old, new):
    """这次改动真正动到的科目：进出清单的，加上清单内取值变了的。

    给「现在有哪些」而不是「动了哪些」的话，往 14 只标的里加一只会列出
    14 行，读的人分不出新来的是哪只。
    """
    o, n = _account_names(old), _account_names(new)
    touched = o ^ n
    if isinstance(old, dict) and isinstance(new, dict):
        touched |= {k for k in o & n if old.get(k) != new.get(k)}
    return sorted(touched)


def clause(key, old, new):
    """单个键的产品语言短句；未登记的键返回 None（由兜底句统计）。"""
    row = SUMMARY_TEMPLATES.get(key)
    if row is None:
        return None
    try:
        return row[1](old, new)
    except Exception:                      # noqa: BLE001
        # 模板算不出句子不该让整个政策页 500——退回兜底计数，
        # 摘要少一句话，变更记录本身（set/changes）一个字节不受影响。
        return None


def summarize(sets, base=None):
    """一条修订的产品语言摘要（一句话）。

    `base` 是这条修订**生效前**的政策全貌（从 genesis 基线按生效顺序重放
    得到），只给模板当上下文；派生出的句子不进任何文件。
    """
    sets = sets or {}
    clauses, unknown = [], 0
    for key, new in sets.items():
        c = clause(key, policy.get(key, None, base if base is not None else {}), new)
        if c:
            clauses.append(c)
        else:
            unknown += 1
    if unknown:
        clauses.append(f"调整了 {unknown} 项技术参数")
    if not clauses:
        return "本次修订未列明被改动的口径项"
    total = len(clauses)
    if total > SUMMARY_MAX_CLAUSES:
        return "；".join(clauses[:SUMMARY_MAX_CLAUSES]) + f"等 {total} 项"
    return "；".join(clauses)


def change_rows(sets, base=None):
    """结构化 diff：`[{key, from, to, affected_accounts?}]`，顺序同登记文件。

    注意与 `disclosures()` 记录里的 `changes` 不是同一个形状：那边是披露
    口径（`before`/`after` + 档位 + 准则条文，给附注模板用），这边是展示
    口径（`from`/`to` + 科目清单，给政策页用）。两边各有消费方，形状不通用。
    """
    base = base if base is not None else {}
    return [_history_row(key, policy.get(key, None, base), new) for key, new in (sets or {}).items()]


def _history_row(key, old, new):
    row = {"key": key, "from": old, "to": new}
    if key in ACCOUNT_LIST_KEYS:
        row["affected_accounts"] = _affected_accounts(old, new)
    return row


def genesis_summary(month=None):
    """建账基线条目的一句话。"""
    return (f"自 {month} 起首次执行本套会计政策，政策基线已冻结"
            if month else "政策基线已冻结")


def derive_history(changes, pol=None):
    """给 `load_changes()` 的每条修订挂上 `summary` / `changes`。

    **不改入参**：`policy.load_changes()` 按 mtime 缓存，就地挂字段会把派生
    量焊进进程级缓存（坑 47 家族的同款事故面）。这里逐条新建字典，原记录的
    键与取值（含 `set`）原样透传，逐字节不动。
    """
    base = copy.deepcopy((changes.get("genesis") or {}).get("body") or {})
    out = []
    for am in changes.get("amendments") or []:
        sets = am.get("set") or {}
        rec = dict(am)
        rec["summary"] = summarize(sets, base)
        items = policy_decisions.decision_items(am, base, pol)
        rec["changes"] = [_history_row(item["key"], item["before"], item["after"]) for item in items]
        out.append(rec)
        for dotted, v in sets.items():     # 重放，供下一条取「变更前」
            policy._set_dotted(base, dotted, v)
    return out


_POLICY_FILE = "config/policy.yaml"
_TIMELINE_FILE = "config/policy-changes.yaml"
_RESTATEMENT_PATH = "/api/corrections"


@dataclass(frozen=True)
class Issuance:
    closed: str | None
    issued: tuple[str, ...]
    archived: dict[str, str]
    formal: dict[str, str]

    @property
    def through(self):
        return self.issued[-1] if self.issued else None

    def affected(self, effective_from):
        return tuple(month for month in self.issued if month >= effective_from)

    def requires_correction(self, effective_from):
        return any(month in self.archived or not self.closed or month > self.closed
                   for month in self.affected(effective_from))

    def available_months(self):
        # An unarchived issue blocks any earlier change that would also
        # require reissuing that month.
        missing = max(set(self.issued) - self.formal.keys(), default="")
        return [month for month in self.issued if month > missing]


def _issuance(root, *, queries):
    closed = month_state.last_closed_month(root, queries=queries)
    archived = {row["month"]: row["archive"] for row in queries.report_files.archives(root)}
    issued = archived.keys() | {month for month in queries.month_reads.known_months(root)
                         if queries.month_reads.has_issued(root, month)}
    formal = {month: version for month, version in archived.items()
              if queries.month_reads.formal_archive(root, month) == version}
    return Issuance(closed, tuple(sorted(issued)), archived, formal)


def _observed_settings(observed):
    pol = yaml.safe_load(_yaml_text(observed[_POLICY_FILE])) or {}
    changes = yaml.safe_load(_yaml_text(observed[_TIMELINE_FILE] or b"")) or {}
    return pol, policy._ordered_changes(changes)


def snapshot(root, month=None, *, queries, publication):
    with publication.reading(root):
        return _snapshot(root, month, queries=queries, publication=publication)


def _snapshot(root, month, *, queries, publication):
    """政策全貌：每个键的当前值、档位、准则依据、是否可改。"""
    root = Path(root)
    observed = publication.revision_documents(root)
    pol, ch = _observed_settings(observed)
    issuance = _issuance(root, queries=queries)
    if month is not None and not MONTH.fullmatch(month):
        raise ChangeError("请选择有效的政策月份（YYYY-MM）")
    opening = (ch["genesis"] or {}).get("month")
    issued = issuance.through
    available = issuance.available_months() if ch["genesis"] else []
    keys = policy_catalog.policy_keys(pol, closed=issued, has_genesis=bool(ch["genesis"]))
    view_month = month or (policy._next_month(issued) if issued else opening) or date.today().isoformat()[:7]
    effective = policy.effective(view_month, pol, ch)
    for row in keys:
        row["treatment_code"] = accounting_changes.treatment_code(row["key"], row["tier"])
        if row["key"] == "fixed_assets.capitalize_min":
            row["availability"]["restatement_condition"] = "verified_unchanged_capitalization"
        if row["key"] in accounting_changes.CAPITALIZATION_KEYS:
            row["availability"]["application_basis"] = accounting_changes.application_basis_options(bool(issued))
        row["effective_value"] = policy_catalog.value_at(row["key"], effective)
        if row["key"] in ("invest.benchmark", "audit.coverage_window_days"):
            row["effective_value"] = scheduled_setting(row["key"], view_month, pol, ch,
                                                       policy_catalog.value_at(row["key"], {}))
        if "retrospective" in row["availability"]["apply_modes"] and available:
            row["availability"]["restatement_through"] = available[-1]
        if row["mode"] == "opening_basis":
            row["availability"]["effective_from"] = opening
    return {
        "rev": publication.revision(observed),
        "profile": pol.get("profile", "recommended"),
        "value_month": view_month,
        "locked": list(pol.get("locked") or []),
        "last_closed_month": issuance.closed,
        "last_issued_month": issued,
        "archived_through": max(issuance.archived, default=None),
        "policy_restatement": {"method": "POST", "path": _RESTATEMENT_PATH,
                               "operation_type": "policy_restatement", "available_months": available,
                               "eligible_keys": [row["key"] for row in keys if available and
                                                 "retrospective" in row["availability"]["apply_modes"]]},
        "earliest_effective": policy._next_month(issued) if issued else opening,
        "keys": keys,
        "fixed_reporting_rules": policy_catalog.FIXED_REPORTING_RULES,
        "change_treatments": accounting_changes.treatment_catalog(),
        "note_formats": accounting_changes.note_formats(),
        # genesis 同样给一句摘要（「建账基线冻结」族）——时间线的第一格
        # 也是一条变更记录，只有它没有摘要的话那一格只能显示个月份。
        "genesis": {"month": (ch["genesis"] or {}).get("month"),
                    "summary": genesis_summary((ch["genesis"] or {}).get("month")),
                    } if ch["genesis"] else None,



        "amendments": derive_history(ch, pol),
    }









NON_STATEMENT_KEYS = {
    "fair_value.cost_method":
        "本键影响辅助账与分析列报（投资持仓明细的成本/浮盈/累计已实现、"
        "《台账与附注》投资台账的「批次法成本」勾稽列），不影响三大表："
        "账簿的已实现/未实现拆分以数据源成交记录为准，且 FVTPL 下总损益"
        "不受该拆分影响。因此重述差异报告全零是预期结果，不是没算出来。",
}


def _notes(sets):
    """本次修订涉及的「不影响三大表」键的说明；不涉及则为空列表。"""
    return [{"key": k, "text": NON_STATEMENT_KEYS[k]}
            for k in sorted(sets) if k in NON_STATEMENT_KEYS]


def _proposal(amendment, pol, changes, issuance):
    """Validate the candidate shared by future application and both restatement paths."""
    if not isinstance(amendment, dict) or not isinstance(amendment.get("set"), dict) or not amendment["set"]:
        raise ChangeError("请提交要调整的政策及其新值")
    eff = amendment.get("effective_from")
    if not isinstance(eff, str) or not MONTH.fullmatch(eff):
        raise ChangeError("生效月应为有效的 YYYY-MM")
    apply = amendment.get("apply", "prospective")
    if apply not in ("prospective", "retrospective"):
        raise ChangeError("请选择未来适用或追溯适用")
    for field in ("reason", "id", "basis", "decided_on"):
        if amendment.get(field) is not None and not isinstance(amendment[field], str):
            raise ChangeError(f"{field} 应为文本")
    decided = amendment.get("decided_on")
    if decided is not None:
        try:
            if date.fromisoformat(decided).isoformat() != decided:
                raise ValueError
        except ValueError:
            raise ChangeError("决议日应为有效的 YYYY-MM-DD") from None
        if decided > date.today().isoformat():
            raise ChangeError("决议日期不能晚于登记日")

    sets = amendment["set"]
    aid = amendment.get("id") or _next_id(changes["amendments"], eff)
    candidate = {"effective_from": eff, "apply": apply, "set": sets, "id": aid}
    opening = (changes["genesis"] or {}).get("month")
    issued = issuance.through
    blocking = []
    tiers = {}
    for key, value in sets.items():
        tier, basis = policy.classify(key, pol)
        tiers[key] = {"tier": tier, "tier_cn": policy.TIER_CN[tier], "basis": basis}
        blocking.extend(policy_catalog.key_blocking(key, value, pol=pol, closed=issued, apply=apply))
    if opening and eff < str(opening):
        blocking.append(dict(code="before_genesis", msg=f"生效月不能早于本账建账月 {opening}"))
    if "crypto.measurement" in sets and not issued and opening and eff != str(opening):
        blocking.append(dict(code="opening_basis", key="crypto.measurement",
                             msg=f"加密资产计量基础从建账月 {opening} 起统一应用"))
    if apply == "retrospective" and not issuance.affected(eff):
        blocking.append(dict(code="no_issued_period", msg="追溯适用需要已有发行月份"))
    if apply != "retrospective" and issuance.affected(eff):
        blocking.append(dict(code="retroactive", month=eff,
                             msg=f"生效月 {eff} 会涉及已发行期间，请选择追溯适用或调整生效月。"))
    if (not blocking and apply == "prospective" and changes["genesis"]
            and any(row["tier"] == "estimate" for row in tiers.values())
            and (decided or amendment.get("reason"))
            and eff < (decided or date.today().isoformat())[:7]):
        blocking.append(dict(code="estimate_decision_month", field="decided_on",
                             msg="新估计从变更当期起适用。补录此前已作出的估计时，请填写当时的决议日。"))
    capitalization = bool(sets.keys() & accounting_changes.CAPITALIZATION_KEYS)
    if capitalization and apply == "prospective" and (issued or "application_basis" in amendment):
        problem = accounting_changes.application_basis_problem(amendment.get("application_basis"), eff)
        if problem:
            blocking.append(dict(code="application_basis_required", field="application_basis", msg=problem))
    elif "application_basis" in amendment:
        blocking.append(dict(code="unexpected_application_basis", field="application_basis",
                             msg="该项调整有独立的适用规则。"))
    if any(row.get("id") == aid for row in changes["amendments"]):
        blocking.append(dict(code="duplicate_id", msg=f"修订编号已存在：{aid}"))
    proposed = [] if blocking else policy_decisions.proposed_items(candidate, pol, changes)
    if apply == "retrospective" and "fixed_assets.capitalize_min" in sets and not blocking:
        key = "fixed_assets.capitalize_min"
        row, = [item for item in proposed if item["key"] == key]
        old, new = row["before"], row["after"]
        if len(sets) != 1 or not issuance.archived:
            blocking.append(dict(code="capitalization_replay_required", key=key,
                                 msg="资本化门槛须单独用正式归档逐件复核，选择有完整原版的期间。"))
        elif increased_threshold(old, new) is None:
            blocking.append(dict(code="capitalization_replay_required", key=key,
                                 msg="此流程须单独提高一种既有原币的门槛；降低门槛或改变适用币种须重作历史购置确认。"))
    for item in proposed:
        if policy_catalog.same_value(item["key"], item["before"], item["after"]):
            blocking.append(dict(key=item["key"], code="unchanged",
                                 msg=f'{policy_catalog.SETTINGS[item["key"]].label}与该期间原值相同'))
    return candidate, tiers, proposed, blocking


def _decision_basis(amendment, tiers):
    tiers = {key: row["tier"] for key, row in tiers.items()}
    basis = _basis_of(tiers)
    if amendment.get("basis") and amendment["basis"] != basis:
        raise ChangeError("提交的变更类别与所选政策不一致，请重新读取政策目录")
    reason = (amendment.get("reason") or "").strip()
    if "estimate" in tiers.values() and not reason:
        raise ChangeError("请填写会计估计调整的理由，供报表附注引用")
    if "policy" in tiers.values():
        if len(reason) < 20:
            raise ChangeError("会计政策变更必须写明理由（不少于 20 字），这段将列入会计政策变更附注。")
        if not amendment.get("apply"):
            raise ChangeError("会计政策变更必须声明适用方式（追溯 / 未来适用）")
    return basis, reason


def _formal_blocking(amendment, candidate, tiers, changes, issuance):
    if not changes["genesis"]:
        return dict(code="policy_baseline_required", msg="请先确认本账本的初始政策基线。")
    missing = [month for month in issuance.affected(candidate["effective_from"]) if month not in issuance.formal]
    if missing:
        return dict(code="policy_restatement_missing_archive",
                    msg="以下发行月份缺少可比较的原版归档：" + "、".join(missing), months=missing)
    try:
        _decision_basis(amendment, tiers)
    except ChangeError as error:
        return dict(code="invalid_policy_decision", msg=str(error))
    return None


def preview(root, amendment, *, queries, publication, restatement):
    with publication.reading(root):
        observed = publication.revision_documents(root)
        return _preview(Path(root), amendment, observed=observed, publication=publication,
                        queries=queries, restatement=restatement)


def _preview(root, amendment, *, observed, publication, queries, restatement):
    pol, changes = _observed_settings(observed)
    issuance = _issuance(root, queries=queries)
    candidate, tiers, proposed, blocking = _proposal(amendment, pol, changes, issuance)
    eff = candidate["effective_from"]
    sets = candidate["set"]
    formal = issuance.requires_correction(eff)
    rev = publication.revision(observed)

    restate_report = None
    correction = None
    if formal and not blocking:
        problem = _formal_blocking(amendment, candidate, tiers, changes, issuance)
        if problem is not None:
            blocking.append(problem)
        else:
            blocking.append(dict(code="issued_policy_restatement",
                                 msg="请通过更正流程逐月核对已发行报表的差异，确认后发行新版。"))
            correction = {
                "method": "POST", "path": _RESTATEMENT_PATH,
                "operation": {"type": "policy_restatement", "rev": rev,
                              "amendment": {key: amendment[key] for key in ("set", "effective_from", "apply",
                                                                            "reason", "id", "basis", "decided_on")
                                            if key in amendment}},
                "affected_months": list(issuance.affected(eff)),
            }
    elif candidate["apply"] == "retrospective" and not blocking:

        restate_report = restate.diff_preview(root, {"amendment": candidate},
                                             queries=queries, runtime=restatement)

    touches_dep = any(key.startswith("fixed_assets.") for key in sets)
    items = queries.report_files.ledger_assets(root) if touches_dep and not blocking else []
    dep = _depreciation_impact(items, candidate, issuance.closed, pol, changes)
    disclosure_notes = []
    comparable = restate_report is None or restate_report.get("ok") and not restate_report.get("unavailable")
    if changes["genesis"] and not blocking and not formal and comparable:
        try:
            record = _decision_record(amendment, candidate["id"], proposed, tiers,
                                      _decision_effect(dep["deltas"], dep["entries"], restate_report))
        except ChangeError:
            # A user can inspect the numbers before writing their reason.
            pass
        else:
            disclosure_notes = note_view.preview_decision(record)
    return {
        "rev": rev,
        "effective_from": eff,
        "tiers": tiers,
        "items": proposed,
        "periods": _periods(root, eff, issuance.closed, dep, queries=queries),
        "entries": dep["entries"],
        "deltas": dep["deltas"],
        "deliverables": _deliverables(root, issuance.closed, queries=queries),
        "restate": restate_report,
        "correction": correction,
        "notes": _notes(sets),
        "disclosure_notes": disclosure_notes,
        "blocking": blocking,
        "digest": _policy_fingerprint(amendment)[:16],
    }


def _depreciation_impact(items, amendment, closed, pol, before):
    """Compare schedules for an in-memory amendment and its observed baseline."""
    if not items:
        return {"entries": {"rewritten": 0, "unchanged": 0, "samples": []},
                "deltas": {}, "by_month": {}}

    candidate = policy._ordered_changes({
        **before, "amendments": [*before["amendments"], amendment],
    })
    rewritten, unchanged, restated = 0, 0, 0
    samples = []
    # Assets in older books may still carry their original cost currency.
    by_month = {}
    total_change = {}
    last_before = last_after = None
    effective = amendment["effective_from"]
    for it in items:
        a = policy.depreciation_schedule(
            it, pol=pol, changes=before)
        b = policy.depreciation_schedule(
            it, pol=pol, changes=candidate)
        pa = {d.isoformat()[:7]: amt for _, d, amt in a["periods"]}
        pb = {d.isoformat()[:7]: amt for _, d, amt in b["periods"]}
        currency = a["ccy"]
        for m in sorted(set(pa) | set(pb)):
            x, y = pa.get(m), pb.get(m)
            period = by_month.setdefault(m, {})
            pair = period.setdefault(currency, [Decimal(0), Decimal(0)])
            pair[0] += x or 0
            pair[1] += y or 0
            total_change[currency] = total_change.get(currency, 0) + (y or 0) - (x or 0)
            if x == y:
                unchanged += 1
                continue
            # 只有落在已结账月份的改写才是「重述」，要单独强调
            rewritten += 1
            if closed and m <= closed:
                restated += 1
            if len(samples) < 12:
                samples.append({
                    "month": m, "name": it.get("name", ""), "currency": currency,
                    "before": float(x) if x is not None else None,
                    "after": float(y) if y is not None else None,
                    "closed": bool(closed and m <= closed),
                })
        if pa:
            last_before = max(last_before or "", max(pa))
        if pb:
            last_after = max(last_after or "", max(pb))
    monthly = by_month.get(effective, {})
    by_currency = [{"currency": ccy, "before": format(pair[0], ".2f"), "after": format(pair[1], ".2f")}
                   for ccy, pair in sorted(monthly.items())]
    base = policy.functional_currency(pol)
    single = monthly.get(base, (0, 0)) if set(total_change) <= {base} else None
    return {
        "entries": {"rewritten": rewritten, "unchanged": unchanged,
                    "restated_closed": restated, "samples": samples},
        "deltas": {
            "monthly_before": float(single[0]) if single else None,
            "monthly_after": float(single[1]) if single else None,
            "monthly_by_currency": by_currency,
            "last_period_before": last_before, "last_period_after": last_after,
            "total_changed": any(total_change.values()),
        },
        "by_month": by_month,
    }


def _periods(root, eff, closed, dep, *, queries):
    """受影响期间三列表：期间 / 状态 / 本次会发生什么。"""
    rows = []
    for m in queries.month_reads.known_months(root):
        st = month_state.month_state(root, m, queries=queries)["state"]
        amounts = [f"{ccy} {a:.2f} → {b:.2f}" for ccy, (a, b) in sorted(dep["by_month"].get(m, {}).items())
                   if a != b]
        if amounts:
            effect = "折旧 " + "、".join(amounts)
        elif m < eff:
            effect = "不变"
        else:
            effect = "采用修订后的口径"
        rows.append({"month": m, "state": st, "closed": st == "closed",
                     "effect": effect})
    if not any(r["month"] >= eff for r in rows):
        rows.append({"month": f"{eff} 起", "state": "future", "closed": False,
                     "effect": "采用修订后的口径"})
    return rows


def _deliverables(root, closed, *, queries):
    out = []
    d = Path(root) / "reports"
    if not d.is_dir():
        return out
    for md in sorted(p for p in d.iterdir() if p.is_dir()):
        st = month_state.month_state(root, md.name, queries=queries)
        out.append({"month": md.name,
                    "stale": st["flags"]["stale_reports"],
                    "reason": st["flags"].get("stale_reason")})
    return out


# ── 写入 ────────────────────────────────────────────────────────

def _policy_fingerprint(value):
    encoded = json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',', ':'),default=str).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def append_amendment(root, rev, amendment, confirm_restate=False, *, queries, publication, restatement, require_write):
    """Publish both authorized files or acknowledge this exact prior request."""
    if type(confirm_restate) is not bool:
        raise ChangeError("请使用明确的重述确认值")
    intent = _policy_fingerprint(dict(rev=rev,amendment=amendment,confirm_restate=confirm_restate))
    with publication.locked(root) as physical, request_memo.fresh():
        require_write(physical)
        receipt = publication.resume(physical,intent)
        if receipt is None:
            receipt = _append_locked(physical,rev,amendment,confirm_restate,intent,queries=queries,publication=publication,restatement=restatement)
        return _response(physical,receipt,policy_files=publication.policy_files)


def recovery_status(root, *, publication, require_status):
    require_status(root)
    return dict(pending=publication.recovery_status(root))


def recover_amendment(root, token, *, publication, require_write):
    if not isinstance(token,str) or not re.fullmatch(r'[a-f0-9]{32}',token):
        raise ChangeError('请重新读取待完成的政策修订。')
    with publication.locked(root) as physical, request_memo.fresh():
        require_write(physical)
        return _response(physical,publication.recover(physical,token),policy_files=publication.policy_files)


@dataclass(frozen=True)
class PreparedRestatement:
    before: dict[str, bytes | None]
    record: dict
    affected_months: tuple[str, ...]


def _block_amendment(problem):
    code = problem["code"]
    status = 409 if code in {"policy_baseline_required", "policy_restatement_missing_archive"} else 400
    raise CorrectionError(problem["msg"], field="amendment", code=code, status=status,
                          **{key: problem[key] for key in ("months",) if key in problem})


def prepare_policy_restatement(root, rev, amendment, *, queries, publication, recorded_at=None, correction_id=None):
    """Bind a proposed policy decision to this ledger and its issued periods."""
    if not isinstance(rev, str) or not rev:
        raise CorrectionError("请先读取本账本的政策版本。", field="rev", code="invalid_policy_revision")
    if not isinstance(amendment, dict) or amendment.get("apply") != "retrospective":
        raise CorrectionError("请声明追溯适用。", field="amendment.apply", code="invalid_policy_decision")

    with publication.reading(root):
        observed = publication.revision_documents(root)
        current_rev = publication.revision(observed)
        if rev != current_rev:
            raise CorrectionError("会计政策已有变化，请重新读取后再建立更正。", field="rev",
                                  code="policy_revision_conflict", status=409, rev=current_rev)
        pol, changes = _observed_settings(observed)
        issuance = _issuance(root, queries=queries)
        try:
            candidate, tiers, items, blocking = _proposal(amendment, pol, changes, issuance)
        except ChangeError as error:
            raise CorrectionError(str(error), field="amendment", code="invalid_policy_decision") from None
        if blocking:
            _block_amendment(blocking[0])
        problem = _formal_blocking(amendment, candidate, tiers, changes, issuance)
        if problem is not None:
            _block_amendment(problem)

        affected = issuance.affected(candidate["effective_from"])
        record = _decision_record(amendment, candidate["id"], items, tiers, {}, recorded_at=recorded_at)
        record["issued_restatement"] = {"months": list(affected),
                                          "before_archives": {month: issuance.archived[month] for month in affected}}
        if correction_id is not None:
            record["issued_restatement"]["correction_id"] = correction_id
        return PreparedRestatement(observed, record, affected)


_REPORT_DELTAS = ("net_delta", "assets_delta", "liabs_delta", "equity_delta")


def _freeze_portfolio_costs(rows):
    positions = []
    for row in rows:
        identifiers = {key: row[key] for key in ("account", "name", "symbol", "currency")}
        if not all(isinstance(value, str) and value for value in identifiers.values()):
            raise ValueError
        numbers = {key: Decimal(str(row[key])) for key in ("quantity", "before", "after", "delta")}
        if not all(value.is_finite() for value in numbers.values()):
            raise ValueError
        if numbers["after"] - numbers["before"] != numbers["delta"]:
            raise ValueError
        methods = {key: row[key] for key in ("method_before", "method_after") if key in row}
        if methods and (len(methods) != 2 or any(
                value not in policy.IMPLEMENTED["fair_value.cost_method"] for value in methods.values())):
            raise ValueError
        positions.append({**identifiers, **methods, **{key: format(value, "f") for key, value in numbers.items()}})
    return positions


def _freeze_restatement_impact(decision, impact):
    """Seal the complete month-by-month comparison made by candidate issuance."""
    expected = decision.affected_months
    try:
        rows = impact["months"]
        if (tuple(impact["affected_months"]) != expected or tuple(row["month"] for row in rows) != expected
                or any(row["available"] is not True for row in rows)):
            raise ValueError
        before_archives = decision.record["issued_restatement"]["before_archives"]
        months = []
        for row in rows:
            month = row["month"]
            before_archive = before_archives[month]
            if row.get("before_archive", before_archive) != before_archive:
                raise ValueError
            amounts = {key: Decimal(str(row[key])) for key in _REPORT_DELTAS}
            if not all(value.is_finite() for value in amounts.values()):
                raise ValueError
            result = {"month": month, "before_archive": before_archive, "available": True,
                      **{key: format(value, "f") for key, value in amounts.items()}}
            if "portfolio_costs" in row:
                result["portfolio_costs"] = _freeze_portfolio_costs(row["portfolio_costs"])
            if "capitalization_review" in row:
                result["capitalization_review"] = copy.deepcopy(row["capitalization_review"])
            if "portfolio_cost_status" in row:
                result["portfolio_cost_status"] = row["portfolio_cost_status"]
            if row.get("statements_unchanged") is True:
                if any(amounts.values()):
                    raise ValueError
                result["statements_unchanged"] = True
            months.append(result)
        cumulative = {key: months[-1][key] for key in _REPORT_DELTAS}
        cumulative["net_delta"] = format(sum(Decimal(row["net_delta"]) for row in months), "f")
    except (IndexError, KeyError, TypeError, ValueError, InvalidOperation):
        raise CorrectionError("候选报表缺少完整的逐月重述比较。", code="candidate_incomplete", status=409) from None
    return {"affected_months": list(expected), "months": months, "cumulative": cumulative}


def restatement_documents(decision, *, impact=None):
    """Return candidate policy bytes, first for calculation and then for issuance."""
    record = copy.deepcopy(decision.record)
    if impact is not None:
        record["effect"]["restatement"] = _freeze_restatement_impact(decision, impact)
    return _decision_documents(decision.before, record)


def _decision_effect(deltas, entries, restatement):
    effect = {
        "monthly_before": deltas.get("monthly_before"),
        "monthly_after": deltas.get("monthly_after"),
        "monthly_by_currency": deltas.get("monthly_by_currency", []),
        "last_period_before": deltas.get("last_period_before"),
        "last_period_after": deltas.get("last_period_after"),
        "entries_rewritten": entries["rewritten"],
        "restated_closed_months": entries.get("restated_closed", 0),
    }
    if restatement is not None:
        effect["restatement"] = {key: restatement[key] for key in ("affected_months", "months", "cumulative")}
    return effect


def _decision_record(amendment, aid, items, tiers, effect, *, recorded_at=None):
    basis, reason = _decision_basis(amendment, tiers)
    now = (recorded_at or datetime.now()).astimezone()
    return {
        "id": aid,
        "recorded_at": now.isoformat(timespec="seconds"),
        "items": copy.deepcopy(items),
        "effective_from": amendment["effective_from"],
        "basis": basis,
        "change_treatment": accounting_changes.decision_treatment(items, amendment.get("application_basis")),
        "apply": amendment.get("apply") or "prospective",
        "standard": "；".join(sorted({row["basis"] for row in tiers.values()})),
        "decided_on": amendment.get("decided_on") or now.date().isoformat(),
        "reason": reason,
        "set": copy.deepcopy(amendment["set"]),
        **({"application_basis": copy.deepcopy(amendment["application_basis"])}
           if "application_basis" in amendment else {}),
        "effect": effect,
    }


def _decision_documents(before, record):
    history = yaml.safe_load(_yaml_text(before[_TIMELINE_FILE] or b"")) or {}
    history["amendments"] = [*(history.get("amendments") or []), record]
    timeline = _yaml_bytes(yaml.safe_dump(history, allow_unicode=True, sort_keys=False, width=100))

    # Inserting an earlier decision leaves already scheduled later values in force.
    current_policy = _yaml_text(before[_POLICY_FILE])
    raw = yaml.safe_load(current_policy) or {}
    policy_decisions.updated_projection(raw, history, record["set"])
    projection = _yaml_bytes(_dump_policy(current_policy, raw))
    return {_TIMELINE_FILE: timeline, _POLICY_FILE: projection}


def _append_locked(root, rev, amendment, confirm_restate, intent, *, queries, publication, restatement):
    """Publish future decisions and the old no-archive registration path."""
    before = publication.documents(root)
    current_rev = publication.revision(before)
    if rev is not None and rev != current_rev:
        raise Conflict(current_rev)

    doc = yaml.safe_load(_yaml_text(before[_TIMELINE_FILE] or b"")) or {}
    if not doc.get("genesis"):
        raise ChangeError('这本账尚未建立初始政策。空账请完成首次建账；已有账务请到专业建账登记确认初始政策基线，再修改会计政策。')

    pv = _preview(root, amendment, observed=before, queries=queries, publication=publication, restatement=restatement)
    if pv["blocking"]:
        raise ChangeError("；".join(b["msg"] for b in pv["blocking"]))

    rs = pv.get("restate")
    if rs is not None:
        if not rs.get("ok"):
            raise ChangeError(
                "这条修订涉及已结账期间，但差异报告算不出来，因此不能写入："
                f"{rs.get('error')}")
        if rs.get("unavailable"):
            raise ChangeError("以下月份缺少可比较的报表：" + "、".join(rs["unavailable"]))
        if not confirm_restate:
            raise ChangeError(
                "这条修订的生效月落在已结账区间（"
                + "、".join(rs.get("affected_months") or []) +
                "）。请先看完重述差异报告并确认。")

    aid = amendment.get("id") or _next_id(doc.get("amendments") or [], amendment["effective_from"])
    effect = _decision_effect(pv["deltas"], pv["entries"], rs)
    record = _decision_record(amendment, aid, pv["items"], pv["tiers"], effect)
    after = _decision_documents(before, record)
    receipt = dict(id=aid, rev=publication.revision(after), record_hash=_policy_fingerprint(record),
                   affected_months=list((rs or {}).get('affected_months') or []), restated=rs is not None)
    description = dict(effective_from=record['effective_from'], summary=summarize(record['set']))
    return publication.publish(root, before=before, after=after, intent=intent,
                               receipt=receipt, description=description)


def _response(root, receipt, *, policy_files):
    # The audit record is the source of the amendment. A receipt only
    # acknowledges the prior request and its original success revision.
    history = policy_files.amendments(root)
    identity = receipt['id']
    original = next((row for row in history['amendments'] if row.get('id')==identity),None)
    if original is None or _policy_fingerprint(original)!=receipt['record_hash']:
        raise CorrectionError('已发布的政策修订记录已有变化，请先核对。',code='policy_receipt_changed',status=409)
    written = next(row for row in derive_history(history) if row.get('id')==identity)
    return dict(rev=receipt['rev'],id=identity,amendment=written,
                affected_months=receipt['affected_months'],restated=receipt['restated'])


def _yaml_text(data):
    return data.decode('utf-8').replace('\r\n','\n').replace('\r','\n')


def _yaml_bytes(text):
    return text.replace('\n',os.linesep).encode('utf-8')


def _dump_policy(text, data):
    """保留原文件头部注释块，只重写数据段。"""
    head = []
    for line in text.splitlines(keepends=True):
        if line.startswith("#") or not line.strip():
            head.append(line)
        else:
            break
    return "".join(head) + yaml.safe_dump(
        data, allow_unicode=True, sort_keys=False, width=100)



def _basis_of(tiers):
    vals = set(tiers.values())
    if "policy" in vals:
        return "change_in_policy"
    if "estimate" in vals:
        return "change_in_estimate"
    return "control_param"


def _next_id(ams, eff):
    n = sum(1 for a in ams if str(a.get("id", "")).startswith(f"AM-{eff}")) + 1
    return f"AM-{eff}-{n:03d}"
