"""Device-local selection for the native shell. Never infer a replacement by name."""
from pathlib import Path
from uuid import uuid4
import hashlib
import stat

from core.adapters.json_files import atomic_json, read_json
from core.adapters.root_lock import locked
from core.domain.workspace_names import ID_RE


class DesktopSelection:
    def __init__(self, home):
        self.home = Path(home).resolve()
        self.path = self.home / "desktop-selection.json"

    def _record(self):
        if self.path.is_symlink():
            raise ValueError("invalid preference")
        doc = read_json(self.path, {"version": 1, "books": {}, "last": "main"})
        if (not isinstance(doc, dict) or doc.get("version") != 1
                or not isinstance(doc.get("books"), dict) or not isinstance(doc.get("last"), str)):
            raise ValueError("invalid preference")
        return doc

    def _identity(self, lid, directory):
        if not isinstance(lid, str) or not ID_RE.fullmatch(lid) or lid == "demo":
            return None
        row = directory.get(lid)
        root = self.home / "ledgers" / lid
        if not row or Path(row["root"]) != root or root.resolve() != root:
            return None
        if not stat.S_ISDIR(root.stat().st_mode):
            return None
        for part in ("main.bean", "accounts.bean", "opening.bean", "prices.bean", "config/policy.yaml"):
            path = root / part
            if path.resolve() != path or not path.is_file():
                return None
        return self.fingerprint(lid, root)

    @staticmethod
    def fingerprint(lid, root):
        info = root.stat()
        # A renamed ledger keeps its directory. A restored copy must be confirmed again.
        birth = getattr(info, "st_birthtime_ns", getattr(info, "st_birthtime", None))
        return hashlib.sha256(repr((lid, info.st_ino, birth if birth is not None else info.st_dev)).encode()).hexdigest()

    def available(self, lid, directory):
        try:
            return self._identity(lid, directory) is not None
        except (OSError, ValueError, RuntimeError):
            return False

    def restore(self, directory, cookie=None, token=None):
        try:
            doc = self._record()
            lid = cookie or doc["last"]
            entry = doc["books"].get(lid)
            if lid == "main" and entry is None and not cookie:
                return lid if self._identity(lid, directory) else None
            if (not isinstance(entry, dict) or not entry.get("uuid")
                    or (cookie and token != entry["uuid"])
                    or not entry.get("physical") or entry["physical"] != self._identity(lid, directory)):
                return None
            return lid
        except (OSError, ValueError, RuntimeError):
            return None

    def select(self, lid, directory):
        with locked(self.home):
            actual = self._identity(lid, directory)
            if not actual:
                raise ValueError("ledger unavailable")
            try:
                doc = self._record()
            except ValueError:
                if lid != "main" or self.path.is_symlink():
                    raise
                doc = {"version": 1, "books": {}, "last": "main"}
            entry = doc["books"].get(lid)
            if not isinstance(entry, dict) or entry.get("physical") != actual or not entry.get("uuid"):
                entry = {"physical": actual, "uuid": uuid4().hex}
                doc["books"][lid] = entry
            doc["last"] = lid
            atomic_json(self.path, doc)
            return entry["uuid"]

    def forget(self, lid):
        with locked(self.home):
            doc = self._record()
            if lid in doc["books"]:
                del doc["books"][lid]
                if doc["last"] == lid:
                    doc["last"] = "main"
                atomic_json(self.path, doc)
