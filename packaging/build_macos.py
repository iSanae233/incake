"""Build a bound Mac app or an isolated first-run candidate with offline Python."""
import argparse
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

import build_portable
from _macos_runtime import SYSTEM_PATH, inspect_tree, overlaps, verify_bound_runtime, verify_runtime
from macos_launcher import (BOUND_HOME, STANDALONE_HOME, STANDALONE_MODE, STANDALONE_PYTHON,
                            candidate_home, check_home_location)


def stamp_mcp_compatibility(resources, version):
    """Bind the optional launcher to the signed application, never to a second server copy."""
    installer = runpy.run_path(str(Path(__file__).with_name("install_local_mcp.py")))
    scripts = resources.resolve() / "app/scripts"
    for name in installer["MODULES"]:
        path = scripts / (name + ".py")
        if not path.is_file() or path.resolve() != path:
            raise ValueError(f"Missing or redirected application MCP module: {name}")
    contract = dict(version=version, sdk=installer["SDK"], abi="cpython-312", format=2)
    with (resources / "mcp-compatibility.json").open("x", encoding="utf-8") as out:
        json.dump(contract, out)


def pair_csv_service(resources, version):
    root = resources / "app"
    if not (root / "core/adapters/csv_service.py").is_file():
        return
    module = Path(__file__).with_name("csv_wasm") / "reader.wasm"
    digest = hashlib.sha256(module.read_bytes()).hexdigest()
    if f'WASM_SHA256 = "{digest}"' not in (root / "core/adapters/csv_service.py").read_text():
        raise ValueError("CSV module does not match the host")
    from mac_xpc import build as build_xpc
    build_xpc(resources.parent, version)
    (resources / "csv-service.json").write_text(json.dumps(
        dict(version=version, sha256=digest, ipc=2)), encoding="utf-8")


def build_icon(resources):
    source = Path(__file__).with_name("ledger-mac-icon.svg")
    with tempfile.TemporaryDirectory() as temp:
        icons = Path(temp) / "incake.iconset"
        icons.mkdir()
        for size in (16, 32, 128, 256, 512):
            for scale, suffix in ((1, ""), (2, "@2x")):
                pixels = str(size * scale)
                target = icons / f"icon_{size}x{size}{suffix}.png"
                subprocess.run(["/usr/bin/sips", "-s", "format", "png", "-z", pixels, pixels,
                                str(source), "--out", str(target)], check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["/usr/bin/iconutil", "-c", "icns", str(icons), "-o",
                        str(resources / "incake.icns")], check=True)


def build(output, runtime, data_home, version, identifier=None, *, user_relative=False, runtime_dir=None):
    if sys.platform != "darwin" or platform.machine() != "arm64":
        raise ValueError("请使用 Mac ARM 原生运行环境构建。")
    if output.suffix != ".app" or output.exists() or output.is_symlink():
        raise ValueError("请指定新的 .app 候选位置。")
    if runtime_dir is not None:
        if runtime is not None:
            raise ValueError("--runtime-dir 不可与 --runtime 混用。")
        if data_home is None:
            data_home = STANDALONE_HOME
        elif user_relative and data_home.parts[:1] != ("~",):
            relative = data_home.relative_to(Path.home()) if data_home.is_absolute() else data_home
            data_home = Path("~") / relative
        elif not data_home.is_absolute() and data_home.parts[:1] != ("~",):
            data_home = data_home.absolute()
        identifier = identifier or "local.unifiedledger.standalone"
        build_standalone(output, runtime_dir, data_home, version, identifier)
        return
    if runtime is None or not runtime.is_file() or not os.access(runtime, os.X_OK):
        raise ValueError("找不到本机 Python 运行环境。")
    if data_home is None:
        raise ValueError("既有绑定模式需要 --data-home。")
    verify_bound_runtime(runtime)
    identifier = identifier or "local.unifiedledger.desktop"
    runner = shlex.quote(str(runtime))
    if user_relative:
        runner = '"$HOME"/' + shlex.quote(str(runtime.relative_to(Path.home())))
        data_home = Path("~") / data_home.relative_to(Path.home())
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".ledger-build-", suffix=".noindex") as temp:
        staged = Path(temp) / output.name
        assemble(staged, {"data_home": str(data_home), "version": version}, identifier, runner)
        resources = staged / "Contents/Resources"
        if (resources / "csv-service.json").is_file():
            verify_bound_csv(runtime, resources)
        output.mkdir()
        (staged / "Contents").rename(output / "Contents")


def verify_bound_csv(runtime, resources):
    """Check the signed helper through the external interpreter, using only synthetic CSV."""
    script = """
from pathlib import Path
import sys
app = Path(sys.argv[1]).resolve()
if sys.implementation.cache_tag != 'cpython-312':
    raise RuntimeError("Bound runtime does not satisfy the application MCP ABI")
sys.path.insert(0, str(app))
from core.adapters import csv_trials, csv_service
if not all(Path(m.__file__).resolve().is_relative_to(app) for m in (csv_trials, csv_service)):
    raise RuntimeError("CSV reader loaded outside the candidate application")
if not csv_trials.available():
    raise RuntimeError("Bound application CSV service unavailable")
"""
    with tempfile.TemporaryDirectory(prefix="incake-csv-probe-") as scratch:
        subprocess.run([str(runtime.absolute()), "-IB", "-X", "utf8", "-c", script,
                        str((resources / "app").resolve())], check=True, cwd=scratch, timeout=60,
                       stdin=subprocess.DEVNULL, env=dict(HOME=scratch, TMPDIR=scratch, PATH=SYSTEM_PATH))


def build_standalone(output, runtime_dir, data_home, version, identifier):
    data = candidate_home(data_home)
    home = Path.home()
    support = home / "Library/Application Support"
    protected = (Path("/Applications"), home / "Applications", STANDALONE_HOME.expanduser(),
                 BOUND_HOME.expanduser(), support / "DeveloperEnvironments", runtime_dir, data)
    if any(overlaps(output, p) for p in protected):
        raise ValueError("独立候选必须在日常程序、账本和运行环境源目录之外。")
    check_home_location(data, output.resolve(), runtime_dir.resolve(),
                        Path("/Applications/incake.app").resolve(),
                        (home / "Applications/incake.app").resolve(),
                        (home / "Applications/统一账本.app").resolve())
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".ledger-build-", suffix=".noindex") as temp:
        staged = Path(temp) / output.name
        manifest = {"mode": STANDALONE_MODE, "data_home": str(data_home), "version": version,
                    "runtime": STANDALONE_PYTHON.as_posix()}
        assemble(staged, manifest, identifier, '"$resources"/' + manifest["runtime"], runtime_dir=runtime_dir)
        # Claim the destination exclusively; do not replace even an empty directory.
        output.mkdir()
        (staged / "Contents").rename(output / "Contents")


def assemble(output, binding, identifier, runner, *, runtime_dir=None):
    assemble_payload(output, binding, identifier, runner, runtime_dir=runtime_dir)
    standalone = runtime_dir is not None
    resources = output / "Contents/Resources"
    app = resources / "app"
    runtime = resources / "runtime"
    if standalone:
        # The connector probe now checks the signed host. It subsequently adds
        # the synthetic demo book, so seal the final tree a second time below.
        subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", str(output)], check=True)
        verify_runtime(runtime, app, Path(__file__).resolve().parent)
    seal(output, standalone)


def assemble_payload(output, binding, identifier, runner, *, runtime_dir=None):
    """Prepare files. The result still requires runtime checks, demo generation and sealing."""
    version = binding["version"]
    beta = re.fullmatch(r"\d+\.\d+\.\d+-beta\.([1-9]\d*(?:\.\d+)?)", version)
    contents = output / "Contents"
    resources = contents / "Resources"
    executable = contents / "MacOS" / "Ledger"
    executable.parent.mkdir(parents=True)
    resources.mkdir()
    app = resources / "app"
    build_portable.copy_app(app)
    build_portable.write_sanitized(app)
    if runtime_dir is None:
        build_portable.build_demo_workspace(app)
    else:
        runtime = resources / "runtime"
        inspect_tree(runtime_dir, copy_to=runtime)
    if runtime_dir is not None and ((app / "demo").exists() or build_portable.scan_leaks(app)):
        raise ValueError("演示数据生成前的源码检查失败。")
    shutil.copyfile(Path(__file__).with_name("macos_launcher.py"), resources / "launch.py")
    build_icon(resources)
    stamp_mcp_compatibility(resources, version)
    pair_csv_service(resources, version)
    (resources / "installation.json").write_text(json.dumps(binding, ensure_ascii=False), encoding="utf-8")
    with (contents / "Info.plist").open("xb") as f:
        plistlib.dump(dict(CFBundlePackageType="APPL", CFBundleExecutable="Ledger",
                           CFBundleIdentifier=identifier, CFBundleName="incake",
                           CFBundleDisplayName="incake", CFBundleIconFile="incake.icns",
                           CFBundleVersion=beta[1] if beta else version.split("-")[0],
                           CFBundleShortVersionString=version.split("-")[0], NSHighResolutionCapable=True), f)
    resources_line = 'resources="$(cd "$(/usr/bin/dirname "$0")/../Resources" && pwd -P)"\n'
    standalone = runtime_dir is not None
    missing = ("应用缺少运行组件，请重新下载并解压。" if standalone
               else "本机运行环境缺失，请恢复后再打开。")
    exec_prefix = ('/usr/bin/env -i HOME="$HOME" PATH=' + SYSTEM_PATH + ' TMPDIR="${TMPDIR:-/tmp}" '
                   if standalone else "")
    executable.write_text(
        '#!/bin/sh\nset -eu\numask 077\n'
        + (resources_line if standalone else '')
        + 'python=' + runner + '\n'
        + 'if [ ! -x "$python" ]; then\n'
        + (f'  printf "%s\\n" "{missing}" >&2\n' if standalone else '')
        + f'  if [ "$#" -eq 0 ]; then /usr/bin/osascript -e \'display alert "incake 暂时无法打开" message "{missing}"\'; fi\n'
        + '  exit 1\nfi\n'
        + ('' if standalone else resources_line)
        + f'exec {exec_prefix}"$python" -I -B -X utf8 "$resources/launch.py" "$@"\n', encoding="utf-8")
    executable.chmod(0o755)


def seal(output, standalone):
    app = output / "Contents/Resources/app"
    # The public inventory includes the generated example and its closed reports.
    if build_portable.scan_ledger_data(app) or build_portable.scan_leaks(app):
        raise ValueError("发布副本的数据隔离检查失败。")
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", str(output)], check=True)
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", "--deep",
                    str(output)], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--runtime", type=Path, help="Existing native Python executable (bound mode).")
    source.add_argument("--runtime-dir", type=Path, help="Prepared offline arm64 CPython 3.12 prefix (standalone mode).")
    parser.add_argument("--data-home", type=Path, help="Bind a data directory (required in existing-runtime mode).")
    parser.add_argument("--version", required=True)
    parser.add_argument("--identifier")
    parser.add_argument("--user-relative", action="store_true",
                        help="Resolve data under the current user's home at launch (also the Python path in bound mode).")
    args = parser.parse_args()
    if args.runtime and not args.data_home:
        parser.error("--runtime requires --data-home")
    data_home = args.data_home.expanduser().absolute() if args.runtime else args.data_home
    build(args.output.expanduser().absolute(), args.runtime.expanduser().absolute() if args.runtime else None,
          data_home, args.version, args.identifier, user_relative=args.user_relative,
          runtime_dir=args.runtime_dir.expanduser().absolute() if args.runtime_dir else None)
