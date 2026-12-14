"""Local-only first run for the independent program archive."""
import os
from pathlib import Path
import sys


def application():
    code = Path(__file__).resolve().parent
    home = Path.home().resolve() / ".unified-ledger"
    root = home / "ledgers/main"
    if root.resolve() != root.absolute() or (home / "registry.yaml").is_symlink():
        raise RuntimeError("请使用独立的本地账本目录。")
    os.environ["LEDGER_DATA_HOME"] = str(home)
    os.environ.pop("LEDGER_ROOT", None)
    os.environ.pop("LEDGER_PUBLIC_DEMO", None)
    sys.path[:0] = [str(code), str(code / "scripts"), str(code / "vendor/china_bean_importers")]
    from core import workspaces
    from scripts.desktop import _bootstrap_main_ledger

    if not home.exists() or not any(home.iterdir()):
        _bootstrap_main_ledger(code)
    if (workspaces.main_root(code) != root or not workspaces.exists(root)
            or any(not Path(r["root"]).resolve().is_relative_to(home / "ledgers")
                   for r in workspaces.ledgers(home))):
        raise RuntimeError("独立账本的登记或位置异常，未打开其他账本。")
    os.environ["LEDGER_ROOT"] = str(root)
    from scripts.webapp import app
    demos = home / "workspaces"
    if demos.is_symlink():
        raise RuntimeError("演示账本目录必须位于独立数据目录内。")
    demos.mkdir(mode=0o700, exist_ok=True)
    app.config["LEDGER_MAIN_ROOT"] = demos
    return app


if __name__ == "__main__":
    app = application()
    app.config["INCAKE_REQUIRE_SCOPE"] = True
    app.run(host="127.0.0.1", port=5001, debug=False)
