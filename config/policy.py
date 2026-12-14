"""Accounting policy and amendment file adapter with legacy path entry points."""

import os
from decimal import Decimal
from functools import cache
from pathlib import Path

from core.domain import accounting_policy as _accounting_policy, policy_rules as rules
from core.domain.policy_rules import (
    BOOL_ALIASES, CLASSIFICATION, IMPLEMENTED, TIER_CN, PolicyError, RetroactiveAmendment,
    _flat, _next_month, normalized,
)

# 数据根感知：结账脚本链以子进程运行、由 runs.py/演示生成器注入
# LEDGER_ROOT——此时政策要读**该工作区**的 config/。长驻 Flask 进程
# 不设该变量，走代码侧缺省（见 `_code_root_default()`）；带 root 的调用方
# （core/booking 等）一律显式传 path，不受此缺省影响。
def _code_root_default():
    ""














    p = Path(__file__).with_name("policy.yaml")
    return p if p.exists() else Path(__file__).with_name("policy-template.yaml")


_PATH = (Path(os.environ["LEDGER_ROOT"]) / "config" / "policy.yaml"
         if os.environ.get("LEDGER_ROOT")
         else _code_root_default())

from core.adapters import policy_documents as _files

_cache = _files._compatibility


_root_inputs = _files.FilePolicyInputs()


def load(path=None, *, fresh=False) -> dict:
    """Read a legacy policy location, reusing decoded data for identical bytes."""
    return _files.read_policy(Path(path) if path else _PATH,fresh=fresh)


CHANGES_PATH = (Path(os.environ["LEDGER_ROOT"]) / "config" / "policy-changes.yaml"
                if os.environ.get("LEDGER_ROOT")
                else Path(__file__).with_name("policy-changes.yaml"))

def classify(key, pol=None):
    return rules.classify(key,load() if pol is None else pol)


def validate(pol=None):
    return rules.validate(load() if pol is None else pol)


_ordered_changes = _accounting_policy.ordered_changes


def read_facts(root):
    """Read one physical ledger's policy and amendments as owned values."""
    return _root_inputs.pair(root)


def load_changes(path=None, *, fresh=False):
    """Read the verified amendment bytes in their established order."""
    return _files.read_changes(Path(path) if path else CHANGES_PATH,_ordered_changes,fresh=fresh)


def genesis(path=None):
    """首次结账时冻结的政策基线；没有则返回 None。"""
    return load_changes(path)["genesis"]


_set_dotted = _accounting_policy.set_dotted
initial_policy = _accounting_policy.initial_policy


def effective(month, pol=None, path=None, *, changes=None):
    """Resolve legacy file arguments and apply the month-specific policy."""
    ch = load_changes(path) if changes is None else changes
    # A frozen baseline supplies all policy facts. Preserve the legacy
    # behavior of not opening policy.yaml when the caller only has that basis.
    if pol is None and not (ch["genesis"] or {}).get("body"):
        pol = load()
    return _accounting_policy.effective(month, pol, ch)


def effective_digest(month, pol=None, path=None, *, changes=None):
    ""






    return _accounting_policy.digest_document(effective(month, pol, path, changes=changes))


def amendments_for(prefix, path=None):
    """影响某前缀（如 "fixed_assets."）的修订，按生效月升序。"""
    out = []
    for am in load_changes(path)["amendments"]:
        if any(k.startswith(prefix) for k in (am.get("set") or {})):
            out.append(am)
    return out


def verify_frozen(pol=None, path=None):
    changes = load_changes(path)
    if not changes["genesis"]:
        return []
    return rules.verify_frozen(load() if pol is None else pol,changes)


def validate_amendments(closed_through=None, path=None):
    return rules.validate_amendments(closed_through,load_changes(path))


def check(pol=None, path=None, closed_through=None):
    """加载期总闸：未实现取值 + locked 漂移 + 修订未追溯。"""
    validate(pol)
    validate_amendments(closed_through, path)
    drift = verify_frozen(pol, path)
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
    return _accounting_policy.setting(load() if pol is None else pol, dotted, default)


# ── 类型化取值（只在需要 Decimal / set / tuple 转换处提供）──────────

def currencies(pol=None) -> list:
    return _accounting_policy.currencies(load() if pol is None else pol)


def policy_of(root):
    """按数据根读该工作区的政策文档。读不到抛 OSError。"""
    return _root_inputs.projection(root)


@cache
def report_default_currencies():
    """保留旧报表入口首次装载时的进程默认币种。"""
    return currencies(_files.bootstrap_policy(_PATH))


def currencies_of(root):
    ""
    try:
        return currencies(policy_of(root))
    except FileNotFoundError:
        return list(report_default_currencies())


@cache
def report_default_technical_equity():
    return get("fx.technical_equity", "Equity:FXTranslation", _files.bootstrap_policy(_PATH))


def eq_tech_of(root):
    try:
        return get("fx.technical_equity", "Equity:FXTranslation", policy_of(root))
    except FileNotFoundError:
        return report_default_technical_equity()


def functional_currency(pol=None) -> str:
    return _accounting_policy.functional_currency(load() if pol is None else pol)


def capitalize_min(pol=None) -> dict:
    return _accounting_policy.capitalize_min(load() if pol is None else pol)


def capitalize_sources(pol=None) -> set:
    return _accounting_policy.capitalize_sources(load() if pol is None else pol)


def cost_account(pol=None) -> str:
    return _accounting_policy.cost_account(load() if pol is None else pol)


def treatment(pol=None) -> str:
    return _accounting_policy.treatment(load() if pol is None else pol)


def crypto_measurement(pol=None) -> str:
    return _accounting_policy.crypto_measurement(load() if pol is None else pol)


def unit_cost(pol=None) -> dict:
    return _accounting_policy.unit_cost(load() if pol is None else pol)


def snapshot(pol=None) -> dict:
    return _accounting_policy.snapshot(load() if pol is None else pol)


def snapshot_accounts(root) -> set:
    ""











    return _root_inputs.snapshot_accounts(root)


def cost_method(pol=None) -> str:
    return _accounting_policy.cost_method(load() if pol is None else pol)


def invest_benchmark(pol=None):
    return _accounting_policy.invest_benchmark(load() if pol is None else pol)


def audit_tolerance(pol=None) -> Decimal:
    return Decimal(str(get("audit.tolerance", "0.005", pol)))


def allow_negative(pol=None) -> set:
    return set(get("audit.allow_negative", [], pol) or [])


# ── 折旧：三个调用点共用的唯一实现 ────────────────────────────────

def depreciation_schedule(item, pol=None, path=None, *, changes=None) -> dict:
    """Legacy path entry or computation over an already obtained policy pair."""
    document = load() if pol is None else pol
    if changes is None and any(item.get(field) is None
                               for field in ("life_months", "residual_rate", "method")):
        changes = load_changes(path)
    return _accounting_policy.depreciation_schedule(item, document, changes)


accum_through = _accounting_policy.accum_through


def load_source_policy(root, *, fresh=False):
    """Use only this source root's policy or template for old partial setups."""
    directory = Path(root) / "config"
    for name in ("policy.yaml", "policy-template.yaml"):
        try:
            return load(directory / name, fresh=fresh)
        except FileNotFoundError:
            continue
    return {}
