""






























import os
import sys
from pathlib import Path

from core.journal import loader


CODE_ROOT = Path(__file__).resolve().parents[2]
# 数据根：LEDGER_ROOT 环境变量指定工作区（runs.py/演示生成器注入），
# 缺省 = 主仓库。代码与依赖永远走 CODE_ROOT，账本数据走 ROOT。
ROOT = Path(os.environ.get("LEDGER_ROOT") or CODE_ROOT)

from core.contracts.period import month_window
from core.domain.cashflow import (
    CASH_CN_L1, FINANCING_PREFIXES, INVESTING_PREFIXES, cash_accounts,
    classify, compute_cashflow, is_cash,
)


def main():
    month = sys.argv[1] if len(sys.argv) > 1 else "2026-07"
    start, end = month_window(month)
    entries, errors, _ = loader.load_file(str(ROOT / "main.bean"))
    assert not errors, errors[:3]
    flows, opening, closing = compute_cashflow(entries, start, end)

    print(f"现金流量表（直接法） {start} — {end}（不含末日）")
    print("=" * 62)
    cats = ["经营活动", "投资活动", "筹资活动", "现金内部划转与换汇", "其他（权益等）"]
    for ccy in sorted(set(opening) | set(flows)):
        print(f"\n【{ccy}】期初现金及等价物: {opening[ccy]:>14,.2f}")
        net = 0
        for cat in cats:
            v = flows[ccy].get(cat, 0)
            if v:
                print(f"  {cat}现金流量净额: {v:>14,.2f}")
                net += v
        print(f"  现金净变动:           {net:>14,.2f}")
        print(f"  期末现金及等价物:     {closing[ccy]:>14,.2f}")
        # 勾稽校验：期初 + 净变动 = 期末（按构造应恒等）
        assert opening[ccy] + net == closing[ccy], f"{ccy} 勾稽不平"


if __name__ == "__main__":
    main()
