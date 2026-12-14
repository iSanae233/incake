from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from functools import wraps
import http.client
import os
from pathlib import Path
import stat
import time
from urllib.parse import urlsplit

from core.adapters import format_protocol as wire
from core.adapters.format_protocol import StoreError, canonical, digest, item_pin, require
from core.adapters.root_lock import locked, RootLockTimeout
from core.adapters.storage_atomic import replace_bytes

_CHECK_INTERVAL = 86400
_STATE_LIMIT = 2 * wire.CATALOG_LIMIT


@dataclass(frozen=True)
class Source:
    root: bytes
    read: Callable[[str, int], bytes] | None = None


def https_source(root, base_url):
    url = urlsplit(base_url)
    require(url.scheme == "https" and url.hostname and not url.username and not url.password
            and not url.query and not url.fragment, "unconfigured")
    prefix = url.path.rstrip("/")

    def download(path, limit):
        import certifi
        import ssl
        context = ssl.create_default_context(cafile=certifi.where())
        connection = http.client.HTTPSConnection(url.hostname, url.port, timeout=10, context=context)
        try:
            connection.request("GET", prefix + "/" + path, headers={"Accept": "application/json"})
            response = connection.getresponse()
            if path == "catalog.json" and response.status == 404:
                raise StoreError("not_published")
            require(response.status == 200, "offline")
            require(response.length is None or response.length <= limit, "size")
            data = response.read(limit + 1)
            require(len(data) <= limit, "size")
            return data
        finally:
            connection.close()

    return Source(root, download)


_SOURCE = https_source(bytes.fromhex("7164e41e270e92eb8c9ccf702cd2a83ef4761f878db61c964696bf02ac10d584"),
                       "https://raw.githubusercontent.com/leslieeeth/incake-connectors/catalog/v1/")


def _now():
    return int(time.time())


def _request(source, path, limit):
    require(source.read is not None, "offline")
    try:
        data = source.read(path, limit)
    except (OSError, http.client.HTTPException):
        raise StoreError("offline") from None
    require(type(data) is bytes and len(data) <= limit, "size")
    return data


def _guard(function):
    @wraps(function)
    def guarded(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except RootLockTimeout:
            raise StoreError("busy") from None
        except OSError:
            raise StoreError("storage") from None
    return guarded


def _configured():
    require(_SOURCE is not None and type(_SOURCE.root) is bytes and len(_SOURCE.root) == 32,
            "unconfigured")
    return _SOURCE


def _node(path, directory):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    kind = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    require(kind and not getattr(info, "st_file_attributes", 0) & 0x400, "unsafe_path")
    return True


def _folder(parent, name, create):
    path = parent / name
    if not _node(path, True) and create:
        path.mkdir(mode=0o700, exist_ok=True)
        require(_node(path, True), "unsafe_path")
        if os.name == "posix":
            descriptor = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
    return path


def _directory(source, create=False):
    from core.workspaces import data_home
    home = Path(data_home()).resolve()
    if create:
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
    base = _folder(home, "statement-formats", create)
    return _folder(base, digest(source.root), create)


def _read(path, limit):
    if not _node(path, False):
        return None
    with path.open("rb") as stream:
        return stream.read(limit + 1)


def _write(path, data):
    _node(path, False)
    try:
        replace_bytes(path, data, sync_directory=os.name == "posix")
    except OSError:
        if _read(path, len(data)) != data:
            raise


@dataclass
class _State:
    root: Path
    catalog: wire.Catalog | None
    active: dict
    history: set
    checked: int

    def save(self):
        data = canonical(dict(catalog=self.catalog.envelope, active=self.active,
                              history=sorted(self.history), checked=self.checked))
        require(len(data) <= _STATE_LIMIT, "size")
        _write(self.root / "state.json", data)

    def current(self, selection):
        require(self.catalog is not None, "empty")
        self.catalog.fresh(_now())
        slug, revision, checksum = selection
        item = self.catalog.entries.get((slug, revision))
        require(item is not None, "not_found")
        require(item_pin(item)[2] == checksum, "conflict")
        require(not item["withdrawn"], "withdrawn")
        require(item is self.catalog.latest[slug], "stale")
        require(item["protocol"] == wire.PROTOCOL, "incompatible")
        return item

    def cached(self, item):
        path = _object_path(self.root, item, False)
        data = _read(path, wire.PACKAGE_LIMIT)
        if data is not None:
            try:
                return wire.verify_package(item, data)
            except StoreError:
                return None
        return None


def _object_path(root, item, create):
    path = Path(wire.package_path(item))
    for name in path.parts[:-1]:
        root = _folder(root, name, create)
    return root / path.name


def _load(source, root):
    raw = _read(root / "state.json", _STATE_LIMIT)
    if raw is None:
        return _State(root, None, {}, set(), 0)
    try:
        doc = wire.decode(raw, _STATE_LIMIT)
        require(type(doc) is dict and set(doc) == {"catalog", "active", "history", "checked"})
        catalog = wire.verify_catalog(canonical(doc["catalog"]), source.root)
        require(type(doc["active"]) is dict and type(doc["history"]) is list
                and wire.number(doc["checked"], 0))
        history = set()
        for pair in doc["history"]:
            require(type(pair) is list and len(pair) == 2 and type(pair[0]) is str and wire.number(pair[1])
                    and tuple(pair) in catalog.entries)
            history.add(tuple(pair))
        for slug, version in doc["active"].items():
            require(wire.number(version) and (slug, version) in history)
        return _State(root, catalog, doc["active"], history, doc["checked"])
    except StoreError:
        raise StoreError("invalid_state") from None


@contextmanager
def _transaction(source):
    root = _directory(source, create=True)
    with locked(root):
        yield _load(source, root)


def _empty(status):
    return dict(formats=[], status=status, revision="", check_due=status == "empty")


def _snapshot(state, status=None):
    catalog = state.catalog
    if catalog is None:
        return _empty(status or "empty")
    now = _now()
    expired = now >= catalog.signed["expires"] or now < catalog.signed["issued"]
    rows = []
    for key, item in sorted(catalog.latest.items()):
        selected = state.active.get(key)
        active = catalog.entries[key, selected] if selected else None
        installed_hash = None
        if active and state.cached(active) is not None:
            installed_hash = item_pin(active)[2]
        row = {**item["row"], "installed_revision": selected if installed_hash else None,
               "installed_mapping_sha256": installed_hash,
               "installed_withdrawn": bool(active and active["withdrawn"]),
               "compatible": item["protocol"] == wire.PROTOCOL, "withdrawn": item["withdrawn"],
               "changes": item["changes"], "guide": item["guide"]}
        if installed_hash:
            row["installed_format"] = {
                **active["row"], "compatible": active["protocol"] == wire.PROTOCOL,
                "changes": active["changes"], "guide": active["guide"], "withdrawn": active["withdrawn"]}
        rows.append(row)
    revision = digest(canonical([catalog.signed["sequence"], rows]))
    due = expired or now < state.checked or now - state.checked >= _CHECK_INTERVAL
    return dict(formats=rows, revision=revision, status="expired" if expired else status or "ready",
                check_due=due)


@_guard
def snapshot():
    if _SOURCE is None:
        return _empty("unconfigured")
    source = _configured()
    try:
        state = _load(source, _directory(source))
        result = _snapshot(state, "not_published" if source.read is None else None)
        if source.read is None:
            result["check_due"] = False
        return result
    except StoreError as exc:
        if exc.code in ("invalid_state", "unsafe_path"):
            return _empty("invalid")
        raise


def _prior(state, slug, revision):
    if (slug, revision) not in state.history:
        return None
    item = state.catalog.entries[slug, revision]
    if item["withdrawn"] or item["protocol"] != wire.PROTOCOL:
        return None
    raw = state.cached(item)
    return (item["row"], raw) if raw is not None else None


@_guard
def installed():
    if _SOURCE is None:
        return {}
    source = _configured()
    try:
        state = _load(source, _directory(source))
    except StoreError:
        return {}
    result = {}
    for slug, revision in state.active.items():
        try:
            found = _prior(state, slug, revision)
        except StoreError:
            continue
        if found:
            result["csv_" + slug.replace("-", "_")] = found
    return result


@_guard
def installed_revision(format_id, revision):
    if _SOURCE is None or type(format_id) is not str or not wire.number(revision):
        return None
    source = _configured()
    return _prior(_load(source, _directory(source)), format_id, revision)


@_guard
def revoked(format_id, revision, sha256):
    if _SOURCE is None:
        return False
    source = _configured()
    key = wire.pin(format_id, revision, sha256)
    state = _load(source, _directory(source))
    if state.catalog is None:
        return False
    item = state.catalog.entries.get(key[:2])
    return bool(item and item_pin(item) == key and item["withdrawn"])


def _accept(source, catalog, packages):
    with _transaction(source) as state:
        now = _now()
        wire.advance(state.catalog, catalog, now)
        for item, raw in packages:
            _write(_object_path(state.root, item, True), raw)
        catalog.fresh(_now())
        state.catalog, state.checked = catalog, now
        state.save()
        return _snapshot(state)


@_guard
def refresh():
    if _SOURCE is None:
        return _empty("unconfigured")
    source = _configured()
    if source.read is None:
        return snapshot()
    try:
        raw = _request(source, "catalog.json", wire.CATALOG_LIMIT)
    except StoreError as exc:
        if exc.code not in ("offline", "not_published"):
            raise
        return _snapshot(_load(source, _directory(source)), exc.code)
    return _accept(source, wire.verify_catalog(raw, source.root), ())


@_guard
def import_bundle(data):
    source = _configured()
    bundle = wire.decode(data, wire.BUNDLE_LIMIT)
    require(type(bundle) is dict and set(bundle) == {"catalog", "packages"}
            and type(bundle["packages"]) is dict, "invalid_bundle")
    catalog = wire.verify_catalog(canonical(bundle["catalog"]), source.root)
    catalog.fresh(_now())
    allowed = {wire.package_path(item): item for item in catalog.latest.values()
               if not item["withdrawn"]}
    packages = []
    for path, encoded in bundle["packages"].items():
        item = allowed.get(path)
        require(item is not None, "invalid_bundle")
        packages.append((item, wire.verify_package(item, wire.unbase64(encoded))))
    return _accept(source, catalog, packages)


@_guard
def fetch(format_id, revision, mapping_sha256):
    source = _configured()
    key = wire.pin(format_id, revision, mapping_sha256)
    state = _load(source, _directory(source))
    item = state.current(key)
    cached = state.cached(item)
    if cached is not None:
        return cached
    raw = _request(source, wire.package_path(item), item["length"])
    with _transaction(source) as current:
        item = current.current(key)
        wire.verify_package(item, raw)
        _write(_object_path(current.root, item, True), raw)
    return raw


@_guard
def install(format_id, revision, mapping_sha256):
    source = _configured()
    key = wire.pin(format_id, revision, mapping_sha256)
    fetch(*key)
    with _transaction(source) as state:
        item = state.current(key)
        require(state.cached(item) is not None, "invalid_package")
        if state.active.get(format_id) != revision:
            state.active[format_id] = revision
            state.history.add(key[:2])
            state.save()
        return _snapshot(state)


@_guard
def remove(format_id, revision, mapping_sha256):
    source = _configured()
    key = wire.pin(format_id, revision, mapping_sha256)
    with _transaction(source) as state:
        if state.catalog is None:
            raise StoreError("empty")
        item = state.catalog.entries.get(key[:2])
        require(item and item_pin(item) == key, "not_found")
        current = state.active.get(format_id)
        if current is not None:
            require(current == revision, "stale")
            del state.active[format_id]
            state.save()
        return _snapshot(state)
