"""Exercise public Apple Silicon builds in chronological order and across skipped releases.

Pass trusted, checksum-verified, unpacked incake.app paths from oldest to newest.
Only temporary users are initialized. The desktop probe substitutes a Flask test
client for the native window, so it does not test Finder, Gatekeeper or WebKit.
"""
import json
import os
from pathlib import Path
import platform
import runpy
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_macos_upgrade as upgrade
from check_macos_upgrade import DATA, PYTHON, require, snapshot
sys.path.pop(0)


IDS = ("main", "wallets", "investments", "imports", "unfinished", "second")


def seed_books(data, code):
    from core import initialization, workspaces
    from core.composition.ledger_queries import queries
    require(workspaces.data_home() == data, "wrong test data location")
    for key in IDS[1:] + ("retired",):
        row = workspaces.create_ledger(key.title(), home=data, policy_template=code / "config/policy-template.yaml")
        require(row["id"] == key, "unexpected ledger id")
        root = Path(row["root"])
        if key in ("wallets", "investments", "imports"):
            root.rename(data.parent.parent / ("empty-" + key))
            shutil.copytree(code / "demo", root)
            with (root / "main.bean").open("a") as file:
                file.write("\n; synthetic " + key + "\n")
        if key == "unfinished":
            initial = initialization.snapshot(root, key, queries=queries)
            draft = initial["defaults"]
            if "functional_currency" in draft:
                draft["functional_currency"] = "HKD"
            (Path.home() / "currency").write_text(draft.get("functional_currency", "CNY"))
            draft.update(start_month="2026-08", accounts=[
                dict(draft_id=n, channel="alipay_cn", label="Synthetic " + n, params={}) for n in ("one", "two")])
            initialization.save(root, dict(revision=initial["revision"], draft=draft), key, queries=queries)
    workspaces.unregister("retired", delete_dir=True, home=data)


def probe(resources, phase):
    """Run inside the installed interpreter with a disposable home."""
    home = Path.home()
    data = home / DATA
    require(home.name == "home" and home.parent.name.startswith("incake-upgrade-")
            and resources == home.parent / "incake.app/Contents/Resources"
            and Path(sys.executable) == resources / PYTHON
            and data == data.resolve() and (home.parent / "tmp").is_dir(), "not a test installation")
    sys.argv = [str(resources / "launch.py")]
    launch = runpy.run_path(sys.argv[0])["launch"]

    def unexpected_prompt(*args):
        raise RuntimeError("existing account prompted for setup")

    def inspect(code, args):
        import webapp
        require(code == resources / "app" and Path(webapp.__file__) == code / "scripts/webapp.py",
                "unexpected application code")
        require(Path(os.environ["LEDGER_ROOT"]) == data / "ledgers/main", "incorrect ledger root")
        if phase == "seed":
            seed_books(data, code)
        from core import close_archive
        from core.journal import loader
        from core.journal.core.data import Transaction
        for key in ("wallets", "investments", "imports"):
            root = data / "ledgers" / key
            entries, errors, _ = loader.load_file(str(root / "main.bean"))
            require(not errors and sum(isinstance(e, Transaction) for e in entries) == 50, "lost secondary entries")
            archive = root / "archives/2026-07/v1"
            require(not close_archive.verify(archive) and close_archive.replay_statements(archive)["bs"]["check"] == 0,
                    "secondary archive changed")
        require((data / "trash/retired-1/main.bean").is_file(), "lost trash")
        client = webapp.app.test_client()
        books = client.get("/api/ledgers").get_json()
        roots = {r["id"]: Path(r["root"]) for r in books["ledgers"] if r["exists"]}
        require(roots == {k: data / "ledgers" / k for k in IDS}, "lost a ledger")
        active = books["current"]
        require(active in roots, "unknown selected book")
        for key in IDS:
            if key != active:
                require(client.post("/api/workspace", json={"id": key}).status_code == 200, "switch failed")
            active = client.get("/api/workspaces").get_json()["current"]
            require(active == key, "wrong active book")
            setup = client.get("/api/setup")
            require(setup.status_code == 200 and setup.get_json()["initialization"]["required"] ==
                    (key in ("second", "unfinished")), "wrong onboarding state for " + key)
            if key == "unfinished":
                pending = setup.get_json()["initialization"]["draft"]
                require(len(pending["accounts"]) == 2 and pending.get("functional_currency", "CNY") == (home / "currency").read_text(), "draft lost")
        if phase == "restart":
            require(books["current"] == "second", "last ledger not restored")
        print(json.dumps({"fresh_session": books["current"], "selected_at_exit": active, "books": len(roots)}))

    launch.__globals__.update(confirm_first_run=unexpected_prompt, run_desktop=inspect)
    launch(resources)


def exercise(builds, *, fingerprints=None):
    with tempfile.TemporaryDirectory(prefix="incake-upgrade-") as tmp:
        work = Path(tmp).resolve()
        home, app = work / "home", work / "incake.app"
        home.mkdir(mode=0o700)
        (work / "tmp").mkdir(mode=0o700)
        data = home / DATA
        env = dict(HOME=str(home), TMPDIR=str(work / "tmp"), PATH="/usr/bin:/bin:/usr/sbin:/sbin",
                   LEDGER_CORRECTION_OFFLINE="1")
        for i, (version, source) in enumerate(builds):
            if i:
                app.rename(work / f"retired-{i}")
            subprocess.run(["/usr/bin/ditto", str(source), str(app)], check=True, timeout=180)
            resources = upgrade.verify_app(app, version)
            if fingerprints is not None:
                require(upgrade.app_fingerprint(app) == fingerprints[source], "revision copy changed")
            if not i:
                upgrade.status(app, home, version, state="uninitialized")
                upgrade.status(app, home, version, "--initialize")
                book = data / "ledgers/main"
                book.rename(home / "empty-book")
                demo = resources / "app/demo"
                shutil.copytree(demo, book)
                require(snapshot(book) == snapshot(demo), "demo copy mismatch")
            else:
                upgrade.status(app, home, version)
                require(snapshot(data, skip_device=True) == baseline, "update changed existing files")
            session = subprocess.run([str(resources / PYTHON), "-IB", str(Path(__file__).resolve()),
                                      "--probe", str(resources), "seed" if not i else "open"],
                                     cwd=home, env=env, check=True,
                                     stdout=subprocess.PIPE, timeout=90)
            if i == len(builds) - 1:
                session = subprocess.run([str(resources / PYTHON), "-IB", str(Path(__file__).resolve()),
                                          "--probe", str(resources), "restart"],
                                         cwd=home, env=env, check=True, stdout=subprocess.PIPE, timeout=90)
            if not i:
                baseline = snapshot(data, skip_device=True)
            require(snapshot(data, skip_device=True) == baseline, "opening the books changed existing files")
            result = upgrade.check_installed(app, home, version, baseline, skip_device=True)
            if not i:
                original = result
            require(result == original, "historical results changed")
            if fingerprints is not None:
                require(upgrade.app_fingerprint(app) == fingerprints[source], "revision changed on restart")
            print(json.dumps(dict(start=builds[0][0], version=version, data_sha256=baseline,
                                  **json.loads(session.stdout), **result)), flush=True)


def revision_matrix(history, same_version, candidate, version, fingerprints):
    ""
    require(sys.platform == "darwin" and platform.machine() == "arm64", "Apple Silicon required")
    from core.composition.app_updates import version_key
    require(history and len(same_version) == 2 and version_key(version), "incomplete revision matrix")
    paths = [*history, *same_version, candidate]
    require(len(set(paths)) == len(paths) and set(paths) == set(fingerprints)
            and len(set(fingerprints.values())) == len(paths), "repeated or missing revision")
    builds = []
    last = ()
    for path in paths:
        label = upgrade.app_version(path)
        order = version_key(label)
        if path in history:
            require(order and last < order < version_key(version), "out-of-order version")
            last = order
        else:
            require(label == version, "wrong revision label")
        upgrade.verify_app(path, label)
        require(upgrade.app_fingerprint(path) == fingerprints[path], "revision source changed")
        builds.append((label, path))
    exercise(builds, fingerprints=fingerprints)
    for prior in builds[:-1]:
        exercise([prior, builds[-1]], fingerprints=fingerprints)


def matrix(paths):
    require(sys.platform == "darwin" and platform.machine() == "arm64", "Apple Silicon required")
    require(len(paths) >= 2, "pass the previous releases and candidate, oldest first")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.composition.app_updates import version_key
    builds = []
    last = ()
    for path in paths:
        app = Path(path).resolve()
        version = json.loads((app / "Contents/Resources/installation.json").read_bytes())["version"]
        order = version_key(version)
        require(order, "invalid public version")
        require(order > last, "duplicate or out-of-order version")
        upgrade.verify_app(app, version)
        builds.append((version, app))
        last = order
    exercise(builds)
    if len(builds) > 2:
        for prior in builds[:-1]:
            exercise([prior, builds[-1]])


if __name__ == "__main__":
    if sys.argv[1:2] == ["--probe"]:
        probe(Path(sys.argv[2]), sys.argv[3])
    else:
        matrix(sys.argv[1:])
