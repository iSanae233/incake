""






import sys
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_ROOT / "scripts"))
sys.path.insert(0, str(CODE_ROOT))

from core.engines.fx_reval import *  # noqa: F401,F403,E402
from core.engines.fx_reval import (  # noqa: F401,E402
    BASE_MONTH,
    CODE_ROOT,
    EQ_ACCT,
    FIRST_MONTH,
    OUT,
    PNL_ACCT,
    ROOT,
    config_of,
    main,
    run,
)

if __name__ == "__main__":
    main()
