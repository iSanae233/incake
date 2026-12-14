"""转发 shim + CLI 入口：本体已迁入 `core/engines/depreciate.py`（P2b 引擎归位）。

用法：python scripts/depreciate.py [YYYY-MM]
月份**可选**，与 `fair_value.py` / `fx_reval.py` 的 CLI 形状对齐：给了就按
该月月末封顶期次，不给 = 到今天为止（手工补跑折旧文件的老用法逐字不变）。
（`close_month.py` 的 close 阶段以子进程调这条命令，且**一定带月份**——
折旧是月末计量件，写出去的分录不许越过正在结的那个月。）
"""

import sys
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_ROOT / "scripts"))
sys.path.insert(0, str(CODE_ROOT))

from core.engines.depreciate import *  # noqa: F401,F403,E402
from core.engines.depreciate import (  # noqa: F401,E402
    CODE_ROOT,
    LEDGER_OUT,
    ROOT,
    main,
    run,
)

if __name__ == "__main__":
    sys.exit(main())
