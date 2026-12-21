"""Device-scoped presentation preferences, outside every ledger workspace."""
from pathlib import Path
from threading import Lock

from core.adapters.json_files import atomic_json, read_json


def _valid(value):
    return (isinstance(value, dict) and set(value) == {"locale", "theme"}
            and value["locale"] in ("zh-CN", "en")
            and value["theme"] in ("light", "dark", "system"))


class DeviceAppearance:
    def __init__(self, home):
        self._path = Path(home) / "desktop-preferences.json"
        self._lock = Lock()

    def read(self):
        with self._lock:
            try:
                saved = read_json(self._path)
            except (ValueError, OSError):
                saved = None
            return saved if _valid(saved) else {"locale": "zh-CN", "theme": "light"}

    def save(self, value):
        if not _valid(value):
            return None
        with self._lock:
            try:
                atomic_json(self._path, value)
            except OSError:
                return None
            return value
