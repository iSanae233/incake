"""Install or start the optional incake bridge. No copy of the accounting engine."""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import runpy
import shlex
import shutil
import subprocess
import sys
import tempfile

RUNTIME = "runtime/bin/python3.12"
SDK = "1.30.0"
VERSION = r"(?:\d+\.\d+\.\d+(?:-beta\.\d+(?:\.\d+)?)?|[0-9]{8}-[0-9a-f]{8,40})"
MODULES = ("ledger_mcp", "mcp_backend", "mcp_tools_server", "mcp_job_owner", "mcp_reports",
           "mcp_daily", "mcp_month", "mcp_cash_activity", "mcp_cash_comparison", "mcp_journal")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def validate(folder, expected=None):
    manifest = json.loads((folder / "manifest.json").read_bytes())
    require(manifest.get("format") == 2 and manifest.get("sdk") == SDK
            and re.fullmatch(VERSION, manifest["version"]), "Invalid MCP package version.")
    observed = {}
    for p in folder.rglob("*"):
        require(not p.is_symlink(), "Unexpected link in MCP package.")
        name = p.relative_to(folder).as_posix()
        if p.is_dir() or name == "manifest.json" or p.name == ".DS_Store":
            continue
        require(p.is_file() and not name.startswith("server/"), "Unexpected MCP payload.")
        observed[name] = digest(p)
    require(observed == manifest["sha256"] and (expected is None or manifest == expected),
            "MCP package checksum mismatch.")
    require("install.py" in observed and "sdk/mcp/__init__.py" in observed
            and f"sdk/mcp-{SDK}.dist-info/METADATA" in observed, "MCP SDK missing.")
    return manifest


def app_info(app):
    require(app.is_absolute() and app.resolve() == app and app.suffix == ".app", "Select an installed incake.app.")
    contents = app / "Contents"
    res = contents / "Resources"
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    require(info["CFBundleIdentifier"] == "io.github.leslieeeth.incake"
            and info["CFBundleExecutable"] == "Ledger", "This is not the incake Mac application.")
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", "--deep", str(app)], check=True, timeout=60)
    conf = json.loads((res / "installation.json").read_bytes())
    require(re.fullmatch(VERSION, conf["version"]) and conf.get("runtime", RUNTIME) == RUNTIME,
            "Unsupported application runtime or version.")
    home = Path(conf["data_home"])
    require(home.parts[:1] == ("~",) and ".." not in home.parts and len(home.parts) > 1,
            "Unexpected data home.")
    files = [res / RUNTIME, res / "installation.json", res / "app/scripts/api_ops.py",
             res / "app/core/composition/desktop_upgrade.py"]
    files += [res / "app/scripts" / (name + ".py") for name in MODULES]
    require(all(f.is_file() and f.resolve() == f for f in files), "Incomplete or redirected desktop installation.")
    require(os.access(res / RUNTIME, os.X_OK), "Application runtime unavailable.")
    return res, conf, info["CFBundleIdentifier"]


def atomic(path, data, mode):
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fchmod(out.fileno(), mode)
            os.fsync(out.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def launcher(runtime, runner):
    # Determine no paths from PATH or the client's working directory.
    return ('#!/bin/sh\nset -eu\numask 077\nexec ' + shlex.quote(str(runtime)) +
            ' -I -B -X utf8 ' + shlex.quote(str(runner)) + ' --run "$@"\n').encode()


def install(bundle, dest, app):
    require(platform.system() == "Darwin" and platform.machine() == "arm64", "Apple Silicon Mac required.")
    manifest = validate(bundle)
    res, conf, identifier = app_info(app)
    require(conf["version"] == manifest["version"], "Install the MCP package for this app version.")
    runtime = res / RUNTIME
    abi = subprocess.check_output([runtime, "-IB", "-c", "import sys;print(sys.implementation.cache_tag)"],
                                  text=True, timeout=15).strip()
    require(abi == "cpython-312", "MCP needs the app's Python 3.12.")
    require(dest.is_absolute() and dest.resolve() == dest and not dest.is_relative_to(app)
            and not dest.is_relative_to(Path(conf["data_home"]).expanduser()), "Unsafe MCP destination.")
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    releases = dest / "releases"
    require(not releases.is_symlink(), "MCP releases path was redirected.")
    releases.mkdir(mode=0o700, exist_ok=True)
    release = releases / manifest["version"]
    require(not release.is_symlink(), "MCP package path was redirected.")
    entry = dest / "ledger-mcp"
    active = dest / "active.json"
    require(not entry.is_symlink() and not active.is_symlink(), "MCP entry was redirected.")
    with contextlib.closing(os.fdopen(os.open(dest / ".install.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "r+b")) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not release.exists():
            with tempfile.TemporaryDirectory(dir=releases) as tmp:
                staged = Path(tmp) / "payload"
                shutil.copytree(bundle, staged, symlinks=True)
                validate(staged, manifest)
                staged.rename(release)
        validate(release, manifest)
        metadata = dict(format=2, version=manifest["version"], runtime=str(runtime), identifier=identifier,
                        installation=str(res / "installation.json"), data_home=conf["data_home"],
                        manifest=digest(release / "manifest.json"))
        before = active.read_bytes() if active.exists() else None
        if before is not None:
            old = json.loads(before)
            old_manifest = Path(old["installation"])
            require(old_manifest == res / "installation.json" and old.get("data_home",conf["data_home"]) == conf["data_home"],
                    "The existing MCP has a different application or data binding. Check it before rebinding.")
        atomic(active, (json.dumps(metadata, ensure_ascii=False) + "\n").encode(), 0o600)
        try:
            atomic(entry, launcher(runtime, release / "install.py"), 0o700)
        except BaseException:
            if before is None:
                active.unlink()
            else:
                atomic(active, before, 0o600)
            raise
    return entry


def start(bundle, access, check):
    active = bundle.parent.parent / "active.json"
    binding = json.loads(active.read_bytes())
    require(binding["format"] == 2 and binding["version"] == bundle.name
            and binding["manifest"] == digest(bundle / "manifest.json"), "MCP installation changed. Reconnect.")
    app = Path(binding["installation"]).parents[2]
    res, conf, identity = app_info(app)
    require(identity == binding["identifier"] and conf["data_home"] == binding["data_home"] and
            Path(binding["installation"]) == res / "installation.json" and
            Path(sys.executable) == res / RUNTIME == Path(binding["runtime"]) and
            sys.implementation.cache_tag == "cpython-312", "Desktop binding changed. Reinstall the matching MCP package.")
    manifest = validate(bundle)
    require(manifest["version"] == conf["version"] == binding["version"],
            "Install the matching MCP package after this upgrade.")
    contract = res / "mcp-compatibility.json"
    if contract.exists():
        require(json.loads(contract.read_bytes()) == dict(version=conf["version"], sdk=SDK, abi="cpython-312", format=2),
                "MCP compatibility changed. Install the matching MCP package.")
    code = res / "app"
    server = code / "scripts" / "ledger_mcp.py"
    sdk = bundle / "sdk"
    sys.path[:0] = [str(code), str(server.parent), str(sdk)]
    from core.composition.desktop_upgrade import prepare
    prepare(Path(conf["data_home"]).expanduser(), check_only=True)
    if check:
        import mcp
        import mcp_tools_server
        import core
        require(Path(mcp.__file__).is_relative_to(sdk)
                and Path(mcp_tools_server.__file__).parent == server.parent
                and Path(core.__file__).parent == code / "core", "MCP loaded an unexpected module.")
        print(json.dumps(dict(version=conf["version"], launcher=manifest["version"], sdk=SDK,
                              runtime=str(res/RUNTIME), server=str(server), engine=str(code/"core"))))
        return
    sys.argv = [str(server), "--installation", str(res/"installation.json"),
                "--sdk-dir", str(sdk), "--access", access]
    runpy.run_path(str(server), run_name="__main__")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    bundle = Path(__file__).resolve().parent
    if sys.argv[1:2] == ["--run"]:
        parser.add_argument("--access", choices=["read", "daily", "monthly"], default="read")
        parser.add_argument("--check", action="store_true")
        opts = parser.parse_args(sys.argv[2:])
        start(bundle, opts.access, opts.check)
    else:
        parser.add_argument("--app", required=True, type=Path)
        parser.add_argument("--destination", type=Path, default=Path.home()/"Library/Application Support/LedgerMCP")
        opts = parser.parse_args()
        print(install(bundle, opts.destination.absolute(), opts.app.absolute()))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
