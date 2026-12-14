""



















import os
import sys
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_ROOT / "scripts"))
sys.path.insert(0, str(CODE_ROOT))
# 数据根：LEDGER_ROOT 环境变量指定工作区（runs.py/演示生成器注入），
# 缺省 = 主仓库。代码与依赖永远走 CODE_ROOT，账本数据走 ROOT。
ROOT = Path(os.environ.get("LEDGER_ROOT") or CODE_ROOT)

from core.composition.matching import diagnose


from core.adapters.matching_console import render


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    from datetime import date

    month = args[0] if args else date.today().isoformat()[:7]
    focus = args[1] if len(args) > 1 else ""

    report = diagnose(ROOT, month)
    render(report, focus)


if __name__ == "__main__":
    main()
