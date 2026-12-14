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

from core.application import depreciation  # noqa: E402
from core.application.depreciation import _genesis_floor, _horizon  # noqa: E402
from core.composition.measurement import files  # noqa: E402

# 进程缺省根的输出路径。**保留为兼容 re-export**（shim 转出、既有消费者按名
# 导入）；真正写盘的路径由 `run(root)` 按 root 现算，别在新代码里读这个常量。
LEDGER_OUT = ROOT / "ledger" / "depreciation.bean"


def run(root=None, through=None):
    return depreciation.run(ROOT if root is None else root, through, files=files)


def main(argv=None):
    """CLI 入口（`python scripts/depreciate.py [YYYY-MM]`）：跑进程缺省的数据根。

    月份可选，与 `fair_value.py` / `fx_reval.py` 的 CLI 形状对齐；不给 =
    到今天为止（手工补跑折旧文件的老用法逐字不变）。
    """
    args = sys.argv[1:] if argv is None else list(argv)
    run(through=args[0] if args else None)


if __name__ == "__main__":
    sys.exit(main())
