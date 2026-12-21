"""Check an upgrade and rollback using an isolated home."""
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import shutil
import stat
import subprocess
import sys
import tempfile

DATA = Path("Library/Application Support/incake")
PYTHON = Path("runtime/bin/python3.12")
IDENTIFIER = "io.github.leslieeeth.incake"


def require(value, reason):
    if not value:
        raise RuntimeError(reason)


def app_version(app):
    return json.loads((app / "Contents/Resources/installation.json").read_bytes())["version"]


def app_fingerprint(app, *, include_directories=False):
    """Keep the published revision format unless comparing packaged bundles."""
    require(app.is_dir() and app.resolve() == app, "invalid app tree")
    entries = {}
    directories = {}
    for file in app.rglob("*"):
        name = file.relative_to(app).as_posix()
        if file.is_symlink():
            entries[name] = dict(link=str(file.readlink()))
        elif file.is_dir():
            if include_directories:
                directories[name] = stat.S_IMODE(file.stat().st_mode)
        else:
            require(file.is_file(), "unexpected application entry")
            with file.open('rb') as stream:
                entries[name] = dict(mode=file.stat().st_mode & 0o777,
                                     sha256=hashlib.file_digest(stream, 'sha256').hexdigest())
    require(entries, "empty app tree")
    if include_directories:
        directories["."] = stat.S_IMODE(app.stat().st_mode)
        entries.update(directories)
    return hashlib.sha256(json.dumps(entries, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def snapshot(root, *, skip_device=False):
    require(root.is_dir() and root == root.resolve(), "unexpected test directory")
    records = {}
    for path in sorted(root.rglob("*")):
        require(not path.is_symlink(), "link in synthetic ledger")
        if path.is_dir() or (skip_device and path == root / "desktop-selection.json"):
            continue
        require(path.is_file() and path.stat().st_nlink == 1, "unexpected file in synthetic ledger")
        records[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    require(records, "empty synthetic ledger")
    return hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest()


def verify_app(app, version):
    require(app.name == "incake.app" and app == app.resolve() and app.is_dir(), "invalid application")
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", "--deep", str(app)], check=True, timeout=120)
    contents = app / "Contents"
    resources = contents / "Resources"
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    require((info["CFBundleIdentifier"], info["CFBundleExecutable"], info["CFBundleVersion"],
             info["CFBundleShortVersionString"]) ==
            (IDENTIFIER, "Ledger", version.split("-beta.")[-1], version.split("-")[0]), "wrong application build")
    binding = json.loads((resources / "installation.json").read_bytes())
    require(binding == dict(mode="standalone-first-run", data_home="~/" + DATA.as_posix(),
                            version=version, runtime=PYTHON.as_posix()), "unexpected installation binding")
    binary = resources / PYTHON
    require(binary == binary.resolve(), "redirected interpreter")
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", "--arch", "arm64", str(binary)], check=True, timeout=30)
    return resources


def status(app, home, version, flag="--check", state="ready"):
    env = dict(HOME=str(home), TMPDIR=str(home.parent / "tmp"), PATH="/usr/bin:/bin:/usr/sbin:/sbin")
    data = home / DATA
    require(home == home.resolve() and data == data.resolve(), "redirected data directory")
    out = subprocess.run([str(app / "Contents/MacOS/Ledger"), flag], cwd=home, env=env,
                         check=True, timeout=120, stdout=subprocess.PIPE)
    report = json.loads(out.stdout)
    resources = app / "Contents/Resources"
    require((report["state"], report["version"], report["architecture"], report["mode"]) ==
            (state, version, "arm64", "standalone-first-run"), "unexpected launcher state")
    expected = {"book": data / "ledgers/main", "data_home": data, "runtime": resources / PYTHON,
                "installation": resources / "installation.json"}
    for name, path in expected.items():
        require(Path(report[name]) == path == path.resolve(), "wrong launcher path for " + name)


def seed(app, home, previous_version):
    data = home / DATA
    require(not data.exists(), "temporary ledger already exists")
    status(app, home, previous_version, state="uninitialized")
    status(app, home, previous_version, "--initialize")
    book = data / "ledgers/main"
    snapshot(book)
    demo = app / "Contents/Resources/app/demo"
    snapshot(demo)
    book.rename(home / "empty-book")
    shutil.copytree(demo, book)
    require(snapshot(book) == snapshot(demo), "demo copy mismatch")
    return snapshot(data)


def replay(resources):
    from decimal import Decimal
    home = Path.home()
    require(home.name == "home" and home.parent.name.startswith("incake-upgrade-") and
            resources == home.parent / "incake.app/Contents/Resources", "not an upgrade fixture")
    root = home / DATA / "ledgers/main"
    require(root == root.resolve() == Path(os.environ["LEDGER_ROOT"]), "wrong replay book")
    require(Path(sys.executable) == resources / PYTHON, "wrong replay interpreter")
    source = resources / "app"
    sys.path[:0] = [str(source / "scripts"), str(source)]
    from core import close_archive, statement_models
    from core.journal import loader
    from core.journal.core.data import Transaction
    from config.policy import currencies_of, eq_tech_of
    for module in (close_archive, statement_models, loader):
        require(Path(module.__file__).resolve().is_relative_to(source), "external accounting code")
    issued = root / "archives/2026-07/v1"
    require(close_archive.verify(issued) == [], "archive verification failed")
    report = close_archive.replay_statements(issued)
    entries, errors, _ = loader.load_file(str(root / "main.bean"))
    count = sum(isinstance(entry, Transaction) for entry in entries)
    require(not errors and count == 50, "unexpected journal")
    version = json.loads((root / "config/accounting-engine.yaml").read_text())["version"]
    model = statement_models.full_month(entries, "2026-07", currencies_of(root), eq_tech_of(root), version)
    bs, income = model["bs"], model["is"]
    require(bs.check_cny == Decimal("0.002550") and report["bs"]["check"] == 0, "balance mismatch")
    for section, key, exact, expected in (
            ("bs", "a_cny", bs.assets_cny, "109634.49"), ("bs", "l_cny", bs.liabs_cny, "0"),
            ("is", "inc_total", income.income_cny, "19194.42"), ("is", "exp_total", income.expense_cny, "7612.73"),
            ("is", "net", income.net_cny, "11581.69")):
        require(round(exact, 2) == Decimal(str(report[section][key])) == Decimal(expected), "wrong " + key)
    print(json.dumps(dict(transactions=count, assets=bs.assets_cny, liabilities=bs.liabs_cny,
                          income=income.income_cny, expense=income.expense_cny, net=income.net_cny,
                          balance=bs.check_cny, archive=hashlib.sha256(json.dumps(
                              report, sort_keys=True, default=str).encode()).hexdigest(),
                          files=snapshot(root)), default=str, sort_keys=True))


def check_installed(app, home, version, baseline, *, skip_device=False):
    resources = verify_app(app, version)
    data = home / DATA
    for flag in ("--check", "--initialize"):
        status(app, home, version, flag)
        require(snapshot(data, skip_device=skip_device) == baseline, "startup changed the registry or ledger")
    env = dict(HOME=str(home), LEDGER_ROOT=str(data / "ledgers/main"), LEDGER_DATA_HOME=str(data),
               LEDGER_CORRECTION_OFFLINE="1", TMPDIR=str(home.parent / "tmp"), PATH="/usr/bin:/bin:/usr/sbin:/sbin")
    result = subprocess.run([str(resources / PYTHON), "-IB", str(Path(__file__).resolve()), "--replay", str(resources)],
                            env=env, cwd=home, check=True, timeout=180, stdout=subprocess.PIPE)
    require(snapshot(data, skip_device=skip_device) == baseline, "replay changed the registry or ledger")
    verify_app(app, version)
    return json.loads(result.stdout)


def exercise(previous, candidate):
    require(sys.platform == "darwin" and platform.machine() == "arm64", "native Apple Silicon required")
    previous_version, candidate_version = app_version(previous), app_version(candidate)
    require(previous_version != candidate_version, "identical builds")
    _roundtrip(previous, candidate, previous_version, candidate_version)


def revision_roundtrip(previous, candidate, version, fingerprints):
    """Same public version, two separately authenticated physical installations."""
    require(sys.platform == "darwin" and platform.machine() == "arm64", "native Apple Silicon required")
    require(previous != candidate and fingerprints[previous] != fingerprints[candidate],
            "identical revision builds")
    for app in (previous, candidate):
        require(app_version(app) == version and app_fingerprint(app) == fingerprints[app],
                "wrong revision source")
    _roundtrip(previous, candidate, version, version, fingerprints)


def _roundtrip(previous, candidate, previous_version, candidate_version, fingerprints=None):
    verify_app(previous, previous_version)
    verify_app(candidate, candidate_version)
    with tempfile.TemporaryDirectory(prefix="incake-upgrade-") as tmp:
        work = Path(tmp).resolve()
        home, app = work / "home", work / "incake.app"
        home.mkdir(mode=0o700)
        (work / "tmp").mkdir(mode=0o700)
        steps = ((previous, previous_version), (candidate, candidate_version), (previous, previous_version))
        for index, (package, version) in enumerate(steps):
            if index:
                app.rename(work / ("retired-" + str(index)))
            subprocess.run(["/usr/bin/ditto", str(package), str(app)], check=True, timeout=180)
            verify_app(app, version)
            if fingerprints is not None:
                require(app_fingerprint(app) == fingerprints[package], "wrong revision installed")
            if not index:
                baseline = seed(app, home, previous_version)
            current = check_installed(app, home, version, baseline)
            if not index:
                original = current
            require(original == current, "upgrade or rollback changed historical results")
            if fingerprints is not None:
                require(app_fingerprint(app) == fingerprints[package], "revision changed after replay")
            print(json.dumps(dict(version=version, data_sha256=baseline, **current), sort_keys=True), flush=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--compare-bundles"]:
        require(len(sys.argv) == 4, "expected two application paths")
        original, packaged = (Path(arg).absolute() for arg in sys.argv[2:])
        require(app_fingerprint(original, include_directories=True) ==
                app_fingerprint(packaged, include_directories=True), "packaged app differs from original")
    elif len(sys.argv) != 3:
        raise SystemExit("expected two application paths")
    elif sys.argv[1] == "--replay":
        replay(Path(sys.argv[2]))
    else:
        exercise(*(Path(arg).resolve() for arg in sys.argv[1:]))
