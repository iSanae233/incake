"""Install a verified local MCP companion next to the Mac app; leave the book untouched."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile


ENTRY = '''#!/usr/bin/python3
import json, os, sys
from pathlib import Path
location = Path(__file__).resolve().parent
binding = json.loads((location / "active.json").read_text(encoding="utf-8"))
release = location / "releases" / binding["version"]
runtime = binding["runtime"]
os.execv(runtime, [runtime, "-I", "-B", "-X", "utf8", str(release / "server" / "ledger_mcp.py"),
                   "--installation", binding["installation"], "--sdk-dir", str(release / "sdk"), *sys.argv[1:]])
'''


def atomic(path, data, mode):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        target = Path(out.name)
        try:
            out.write(data.encode("utf-8"))
            out.flush()
            os.fsync(out.fileno())
            target.chmod(mode)
        except BaseException:
            target.unlink(missing_ok=True)
            raise
    target.replace(path)


def validate(folder, expected=None):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if not re.fullmatch(r"[0-9]{8}-[0-9a-f]{8,40}", manifest["version"]):
        raise ValueError("发行版本无效。")
    observed = {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in folder.rglob("*") if p.is_file() and p != folder / "manifest.json"}
    if observed != manifest["sha256"] or (expected and manifest != expected):
        raise ValueError("安装文件与发行清单不一致。")
    return manifest


def install(bundle, dest, runtime, app):
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise ValueError("此离线包适用于 Apple 芯片的 Mac。")
    installation = app / "Contents" / "Resources" / "installation.json"
    if not installation.is_file() or not os.access(runtime, os.X_OK):
        raise ValueError("请先安装 incake 与对应的 Python 运行环境。")
    abi = subprocess.check_output([str(runtime), "-I", "-B", "-c",
                                   "import sys; print(sys.implementation.cache_tag)"], text=True).strip()
    if abi != "cpython-312":
        raise ValueError("此本地包需要 incake 的原生 Python 3.12。")
    manifest = validate(bundle)
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    releases = dest / "releases"
    releases.mkdir(mode=0o700, exist_ok=True)
    release = releases / manifest["version"]
    if not release.exists():
        with tempfile.TemporaryDirectory(dir=releases) as tmp:
            staged = Path(tmp) / "staged"
            shutil.copytree(bundle, staged)
            validate(staged, manifest)
            staged.rename(release)
    validate(release, manifest)
    entry = dest / "ledger-mcp"
    atomic(entry, ENTRY, 0o700)
    binding = dict(version=manifest["version"], runtime=str(runtime), installation=str(installation))
    atomic(dest / "active.json", json.dumps(binding, ensure_ascii=False) + "\n", 0o600)
    return entry


if __name__ == "__main__":
    home = Path.home()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, default=home / "Library/Application Support/LedgerMCP")
    parser.add_argument("--runtime", type=Path, default=home / "Library/Application Support/DeveloperEnvironments/ledger-python312/bin/python")
    parser.add_argument("--app", type=Path, default=home / "Applications/incake.app")
    args = parser.parse_args()
    print(install(Path(__file__).resolve().parent, args.destination.absolute(), args.runtime.absolute(), args.app.absolute()))
