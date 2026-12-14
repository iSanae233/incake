""














import os
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parents[2]
if not __package__:
    sys.path.insert(0, str(CODE_ROOT))
# 数据根：LEDGER_ROOT 环境变量指定工作区（runs.py/演示生成器注入），
# 缺省 = 主仓库。代码与依赖永远走 CODE_ROOT，账本数据走 ROOT。
ROOT = Path(os.environ.get("LEDGER_ROOT") or CODE_ROOT)

from core.adapters.beancount_read import read_ledger  # noqa: E402
from core.domain.market_prices import month_end_rates, price_at, price_map
from core.contracts.period import month_last_day, month_seq

from config import policy  # noqa: E402
# 口径原语的**唯一实现**在 core/report_model.py（坑 19）。这里只做转出，
# 让既有消费方（fx_reval / export_registers / …）的 import 路径不变。
from core.report_model import (  # noqa: E402,F401
    cn_map,
    cost_ccy_num,
    equity_by_month as _equity_by_month,
)

# 旧 CLI 与脚本的入口继续指向同一具名政策实现。
CCYS = policy.report_default_currencies()
currencies_of = policy.currencies_of
policy_of = policy.policy_of

# 外币折算对冲：技术科目，不列报、不参与权益估值
EQ_TECH = policy.report_default_technical_equity()
eq_tech_of = policy.eq_tech_of


def changes_path_of(root):
    """该数据根的政策变更时间线路径（`policy.load_changes` / `depreciation_schedule`
    的 `path=` 参数要的就是它）。文件可以不存在——加载器自己回落空时间线。"""
    return Path(root) / "config" / "policy-changes.yaml"


def load_ledger(tolerate_balance=False, root=None):
    """加载 main.bean 并返回 (entries, options)。

    tolerate_balance=True 时容忍 balance 断言失败——月末计量脚本
    （fair_value/fx_reval）先于快照调整分录生成而运行，天然存在
    "断言先于分录"的先后关系；其余错误仍然中止。

    `root` 缺省 = 模块级 `ROOT`（= 进程启动时的 LEDGER_ROOT）。**长驻进程里
    要算"另一个根"必须显式传**——不传就是坑 35 的第三形态：进程内调用跑的
    永远是主账本。参数化之后 `core/restate.py` 才敢把三个引擎的 subprocess
    换成进程内调用（坑 51 解除）。
    """
    root = ROOT if root is None else Path(root)
    return read_ledger(root, tolerate_balance=tolerate_balance)


def build_rates(entries, end, ccys=None):
    """从价格库取 end（不含当日）前最新汇率，链式（≤2 跳）折算到 CNY

    ccys 缺省 = 进程缺省 `CCYS`；归档重放传归档里的币种表（见模块文档串）。
    """
    ccys = CCYS if ccys is None else ccys
    from core.domain.market_prices import exchange_rates as rates
    return rates(entries, end, ccys)


def rate_to_cny(entries_rates_cache, entries, month, ccys=None):
    """月末汇率表（按月缓存）：{ccy: Decimal}，截止次月首日（不含）"""
    if month not in entries_rates_cache:
        end = month_last_day(month) + timedelta(days=1)
        entries_rates_cache[month] = build_rates(entries, end, ccys)
    return entries_rates_cache[month]


def equity_by_month(entries, month_end, eq_tech=None):
    """见 core.report_model.equity_by_month；此处只补上本工作区的技术科目名。"""
    return _equity_by_month(entries, month_end,
                            EQ_TECH if eq_tech is None else eq_tech)


def month_rates_fn(entries, ccys=None, cutoff=None):
    """Compatible monthly conversion callback with the existing process defaults."""
    return month_end_rates(entries, CCYS if ccys is None else ccys, cutoff)
