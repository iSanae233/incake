""








import sys
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_ROOT / "scripts"))
sys.path.insert(0, str(CODE_ROOT))

from core.engines.cashflow import *  # noqa: F401,F403,E402
from core.engines.cashflow import (  # noqa: F401,E402
    CASH_CN_L1,
    CODE_ROOT,
    FINANCING_PREFIXES,
    INVESTING_PREFIXES,
    ROOT,
    cash_accounts,
    main,
)

if __name__ == "__main__":
    main()
