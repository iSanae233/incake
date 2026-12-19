"""Public Mac release notifications. No credentials, book data or installer requests."""
import json
from pathlib import Path
import re
from threading import Lock
import time
import urllib.request
import webbrowser

from core.adapters.json_files import atomic_json, read_json

REPO = "leslieeeth/incake"
RELEASES = f"https://github.com/{REPO}/releases"
API = f"https://api.github.com/repos/{REPO}/releases?per_page=100"
DAY = 86400


def version_key(value):
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"(\d{1,8})\.(\d{1,8})\.(\d{1,8})(?:-beta\.(\d{1,8})(?:\.(\d{1,8}))?)?", value)
    if not match:
        return None
    major, minor, patch, beta, fix = match.groups()
    return int(major), int(minor), int(patch), beta is None, int(beta or 0), int(fix or 0)


def eligible(row, current):
    if not isinstance(row, dict) or row.get("draft") is not False:
        return None
    tag = row.get("tag_name")
    if not isinstance(tag, str) or not tag.startswith("v"):
        return None
    version = tag[1:]
    key = version_key(version)
    if not key or row.get("prerelease") is not (not key[3]) or (current[3] and not key[3]):
        return None
    assets = row.get("assets")
    if not isinstance(assets, list):
        return None
    names = {a["name"] for a in assets if isinstance(a, dict) and a.get("state") == "uploaded"
             and isinstance(a.get("name"), str)}
    if {f"incake-{version}-macos-arm64.zip", "SHA256SUMS"} <= names:
        return version
    return None


class _Direct(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(page):
    request = urllib.request.Request(f"{API}&page={page}", headers={
        "Accept": "application/vnd.github+json", "User-Agent": "incake-release-check"})
    with urllib.request.build_opener(_Direct()).open(request, timeout=6) as response:
        payload = response.read(4_000_001)
    if len(payload) > 4_000_000:
        raise ValueError("oversized response")
    return json.loads(payload)


def latest_version(version, source):
    current = version_key(version)
    versions = []
    for page in range(1, 11):
        rows = source(page)
        if not isinstance(rows, list):
            raise ValueError("invalid release list")
        versions.extend(v for row in rows if (v := eligible(row, current)))
        if len(rows) < 100:
            break
    else:
        raise ValueError("release list incomplete")
    if not versions:
        raise ValueError("no matching Mac release")
    return max(versions, key=version_key)


class UpdateCheck:
    def __init__(self, home, resources, *, source=fetch, now=time.time):
        self.path = Path(home) / "desktop-updates.json"
        self.source = source
        self.now = now
        self.lock = Lock()
        self.version = None
        try:
            version = read_json(Path(resources) / "installation.json", {}).get("version")
            if version_key(version):
                self.version = version
        except (OSError, ValueError, AttributeError):
            pass

    def call(self, action):
        if not self.version or action not in ("status", "auto", "check", "enable", "disable", "open"):
            return None
        with self.lock:
            try:
                return self._handle(action)
            except (OSError, ValueError, TypeError, OverflowError, webbrowser.Error):
                return dict(version=self.version, automatic=False, failed=True)

    def _handle(self, action):
        if self.path.is_symlink():
            raise ValueError("invalid update cache")
        saved = read_json(self.path, {})
        if not isinstance(saved, dict):
            raise ValueError("invalid update cache")
        enabled = saved.get("automatic", True) is True
        if action in ("enable", "disable"):
            enabled = action == "enable"
            saved["automatic"] = enabled
            atomic_json(self.path, saved)
        now = int(self.now())
        previous = saved.get("attempt", 0)
        fresh = type(previous) is int and previous > 0 and 0 <= now - previous < DAY
        failed = False
        if action == "check" or (action == "auto" and enabled and not fresh):
            saved.update(attempt=now, automatic=enabled)
            atomic_json(self.path, saved)
            try:
                value = latest_version(self.version, self.source)
            except Exception:
                failed = True
            else:
                saved.update(latest=value, checked=now)
                atomic_json(self.path, saved)
        version = saved.get("latest")
        key = version_key(version)
        current = version_key(self.version)
        newer = bool(key and key > current and (not current[3] or key[3]))
        if action == "open" and newer:
            failed = not webbrowser.open(f"{RELEASES}/tag/v{version}")
        return dict(version=self.version, automatic=enabled, latest=version if newer else None, failed=failed)
