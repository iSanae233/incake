""







import sys
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_ROOT / "scripts"))
sys.path.insert(0, str(CODE_ROOT))

from core.engines.fair_value import *  # noqa: F401,F403,E402
from core.engines.fair_value import (  # noqa: F401,E402
    AUTO_TAG,
    CODE_ROOT,
    CRYPTO_MEASUREMENT,
    CRYPTO_PREFIX,
    FIRST_MONTH,
    OUT,
    PNL,
    ROOT,
    SNAPSHOT,
    SNAPSHOT_WINDOW_DAYS,
    UNIT_COST,
    config_of,
    main,
    run,
)

if __name__ == "__main__":
    main()
