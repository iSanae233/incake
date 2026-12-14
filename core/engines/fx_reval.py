""

















import os
import sys
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parents[2]
if not __package__:
    sys.path.insert(0, str(CODE_ROOT))
# 数据根：LEDGER_ROOT 环境变量指定工作区（runs.py/演示生成器注入），
# 缺省 = 主仓库。代码与依赖永远走 CODE_ROOT，账本数据走 ROOT。
ROOT = Path(os.environ.get("LEDGER_ROOT") or CODE_ROOT)

from core.journal.core.data import Transaction  # noqa: E402

from config import policy  # noqa: E402
from core.engines import measure_fx as measurement
from core.composition.measurement import exchange, files
from core.adapters.accounting_engine_state import of_root as accounting_version_of
from core.report_model import pnl_by_month  # noqa: E402
from core.engines.report_common import (  # noqa: E402
    CCYS,
    EQ_TECH,
    build_rates,
    cost_ccy_num,
    currencies_of,
    eq_tech_of,
    equity_by_month,
    load_ledger,
    month_last_day,
    month_seq,
    policy_of,
)

# 进程缺省根的输出路径。**保留为兼容 re-export**；真正写盘的路径由
# `run(root)` 按 root 现算。
OUT = ROOT / "ledger" / "fxreval.bean"
# 汇兑损益口径来自 config/policy.yaml 的 fx 段。
# base_month / first_month 属 locked 键——首次结账后不得改：
# 本脚本在 base_month 断言 S ≡ 0，改了会让所有已结月份的数字失真。
# **以下四个是"进程启动时那个工作区"的值**；要算另一个根走 `run(root=...)`，
# 它经 `config_of(root)` 现读（坑 51）。
BASE_MONTH = policy.get("fx.base_month", "2026-06")    # 开账月：S ≡ 0
FIRST_MONTH = policy.get("fx.first_month", "2026-07")  # 首个入账月
PNL_ACCT = policy.get("fx.pnl_account", "Income:FXGainLoss")
EQ_ACCT = EQ_TECH
D01 = measurement.D01


def _missing_policy():
    return {"base_month": BASE_MONTH, "first_month": FIRST_MONTH,
            "pnl": PNL_ACCT, "eq": EQ_ACCT}


def config_of(root):
    return measurement.config_of(root, policy_files=files.policy_files, missing_policy=_missing_policy)

def positions_at(entries, month_end, ccys=None):
    return measurement.positions_at(entries, month_end, CCYS if ccys is None else ccys)


def calculated_targets(root, months, version=None):
    return measurement.calculated_targets(root, months, version, files=files, missing_policy=_missing_policy,
                           missing_currencies=policy.report_default_currencies)


def run(root=None, month=None):
    """Keep the old CLI root and missing-policy defaults."""
    root = ROOT if root is None else Path(root)
    return exchange(root, month, missing_policy=_missing_policy,
                           missing_currencies=policy.report_default_currencies)


def main():
    """CLI 入口（`python scripts/fx_reval.py [YYYY-MM]`）：跑进程缺省的数据根。"""
    run(month=sys.argv[1] if len(sys.argv) > 1 else None)


if __name__ == "__main__":
    main()
