"""Compatibility entry for the shared core implementation; no second renderer."""
from pathlib import Path
import sys

_repo=str(Path(__file__).resolve().parents[1])
if _repo not in sys.path:sys.path.insert(0,_repo)
from core import report_range as _implementation

# Keep one module object, including existing CCYS/monkeypatch callers.
sys.modules[__name__]=_implementation
