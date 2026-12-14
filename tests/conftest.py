""












import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.acceptance import load_context, prepare_isolation

_TMP_HOME = None


def pytest_configure(config):
    """整个 pytest 进程共用一个空的数据主目录（不预建，保持「无注册表」态）。"""
    global _TMP_HOME
    context = load_context()
    if context:
        os.environ["LEDGER_DATA_HOME"] = context["isolation"]["data_home"]
        os.environ["LEDGER_ROOT"] = context["isolation"]["ledger_root"]
    else:
        _TMP_HOME = Path(tempfile.mkdtemp(prefix="ledger-tests-"))
        safe = prepare_isolation(_TMP_HOME)
        for key in ("LEDGER_DATA_HOME", "LEDGER_ROOT", "LOCALAPPDATA", "APPDATA", "XDG_DATA_HOME"):
            os.environ[key] = safe[key]


def pytest_unconfigure(config):
    if _TMP_HOME and _TMP_HOME.exists():
        shutil.rmtree(_TMP_HOME, ignore_errors=True)


@pytest.fixture
def data_home(tmp_path, monkeypatch):
    """要真正读写注册表的用例：每个用例一套独立的数据主目录。"""
    home = tmp_path / "datahome"
    home.mkdir()
    monkeypatch.setenv("LEDGER_DATA_HOME", str(home))
    return home




