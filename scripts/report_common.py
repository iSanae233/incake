"""转发 shim：本体已迁入 `core/engines/report_common.py`（P2b 引擎归位）。

留着这个文件，是为了让**已有的 import 路径与 CLI/子进程入口一个字都不用改**
（webapp / export_reports / export_registers / report_json / audit / reconcile /
close_month / 测试都写着 `from report_common import ...`）。新代码请直接写
`from core.engines.report_common import ...`。

`import *` 之外再显式点名一遍关键常量：一是让「shim 漏掉某个符号」在读代码
时就看得见（有 tests/test_engines_layout.py 逐个 import 把关），二是将来
引擎加 `__all__` 时这几个名字不会悄悄消失。
"""

import sys
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_ROOT / "scripts"))
sys.path.insert(0, str(CODE_ROOT))

from core.engines.report_common import *  # noqa: F401,F403,E402
from core.engines.report_common import (  # noqa: F401,E402
    CCYS,
    CODE_ROOT,
    EQ_TECH,
    ROOT,
)
