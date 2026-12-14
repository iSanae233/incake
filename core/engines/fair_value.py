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

from core.journal.core.data import Balance, Transaction  # noqa: E402

from config import policy  # noqa: E402
from core.engines import measure_fair_value as measurement
from core.composition.measurement import files
from core.engines.report_common import (  # noqa: E402
    CCYS,
    build_rates,
    currencies_of,
    load_ledger,
    month_last_day,
    month_seq,
    policy_of,
    price_at,
    price_map,
)

# 进程缺省根的输出路径。**保留为兼容 re-export**；真正写盘的路径由
# `run(root)` 按 root 现算。
OUT = ROOT / "ledger" / "fairvalue.bean"
AUTO_TAG = measurement.AUTO_TAG
D01 = measurement.D01

# 公允价值计量口径来自 config/policy.yaml 的 fair_value 段。
# 保留模块级名称：export_registers.py 与 webapp.py 按名导入 SNAPSHOT / UNIT_COST。
# **这些是"进程启动时那个工作区"的值**（坑 51 同族纪律，见 report_common
# 模块文档串）；要算另一个根，走 `run(root=...)`，它经 `config_of(root)` 现读。
FIRST_MONTH = policy.get("fair_value.first_month", "2026-07")
PNL = policy.get("fair_value.pnl_account", "Income:FairValueChange")
# 单位成本模式：基础科目 → (市值报价币, 调整兄弟科目)
# 兄弟科目而非子科目——坑 4：beancount 余额断言覆盖整个子科目树
UNIT_COST = policy.unit_cost()
# 净值快照模式：账户 → 中文名（分录叙述用）
SNAPSHOT = policy.snapshot()
SNAPSHOT_WINDOW_DAYS = policy.get("fair_value.snapshot_window_days", 5)




CRYPTO_MEASUREMENT = policy.crypto_measurement()
CRYPTO_PREFIX = measurement.CRYPTO_PREFIX


def _missing_policy():
    return {"first_month": FIRST_MONTH, "pnl": PNL, "unit_cost": UNIT_COST,
            "snapshot": SNAPSHOT, "window_days": SNAPSHOT_WINDOW_DAYS,
            "crypto_measurement": CRYPTO_MEASUREMENT}


def config_of(root):
    return measurement.config_of(root, policy_files=files.policy_files, missing_policy=_missing_policy)

def run(root=None, month=None):
    """Keep the old CLI root and missing-policy defaults."""
    root = ROOT if root is None else Path(root)
    return measurement.run(root, month, files=files, missing_policy=_missing_policy,
                           missing_currencies=policy.report_default_currencies)


def main():
    """CLI 入口（`python scripts/fair_value.py [YYYY-MM]`）：跑进程缺省的数据根。"""
    run(month=sys.argv[1] if len(sys.argv) > 1 else None)


if __name__ == "__main__":
    main()
