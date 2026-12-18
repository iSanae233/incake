"""Prepare and check an offline, relocatable Apple Silicon CPython prefix."""
import argparse
import base64
import csv
from email.parser import BytesHeaderParser
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import unicodedata

from public_files import CONNECTOR_PROBE, LEGACY_DISTS, RUNTIME_PROBE, dist_key, reject_legacy_files


PYTHON = Path("bin/python3.12")
STDLIB = Path("lib/python3.12")
SITE = STDLIB / "site-packages"
SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
_LICENSES = {"LICENSE", "LICENSE.txt", "LICENSE.rst", "LICENSE.md", "COPYING", "NOTICE"}
_ALIASES = {Path("bin/python"), Path("bin/python3")}
_BUILD_DISTS = {"pip", "setuptools", "wheel", "pytest"}
_STDLIB_NOT_SHIPPED = {"ensurepip", "venv", "idlelib", "tkinter", "turtle.py", "turtledemo",
                      "EXTERNALLY-MANAGED"}
_INSTALLER_METADATA = {"direct_url.json", "uv_cache.json", "uv_build.json", "RECORD.jws", "RECORD.p7s"}
# Only known upstream test suites; a package data directory named 'tests' is not evidence.
_WHEEL_TESTS = {"certifi": ("certifi/tests",), "numpy": ("numpy/tests",), "pandas": ("pandas/tests",)}
_MACHO = {bytes.fromhex(magic) for magic in (
    "feedface", "cefaedfe", "feedfacf", "cffaedfe", "cafebabe", "bebafeca", "cafebabf", "bfbafeca")}


def _fail(detail):
    raise ValueError(f"独立运行环境不合规：{detail}")


def path_key(path):
    # Default APFS is case and Unicode normalization insensitive.
    return Path(unicodedata.normalize("NFD", str(path)).casefold())


def overlaps(first, second):
    first, second = (path_key(p.resolve()) for p in (first, second))
    return first.is_relative_to(second) or second.is_relative_to(first)


def _directory(path):
    if path.is_symlink() or not path.is_dir():
        _fail(f"输入须为实际目录：{path}")
    return path.resolve()


def _regular(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        _fail(f"清单所列文件缺失：{path}")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & (stat.S_ISUID | stat.S_ISGID):
        _fail(f"须为独立普通文件：{path}")
    return info


def _record_path(value):
    parts = value.split("/")
    if (any(p in ("", ".") for p in parts) or any(c in value for c in "\\\r\n\0")
            or re.match(r"^[A-Za-z]:", value)):
        _fail(f"安装清单含无效路径：{value!r}")
    return Path(*parts)


def _wheel_payload(site, *, prepare):
    """Inventory and authenticate the bytes of installed payloads, not their publisher."""
    reject_legacy_files(site)
    files, records, claimed, checked_dirs = set(), {}, set(), {site}
    for metadata in sorted(site.glob("*.dist-info")):
        _directory(metadata)
        record = metadata / "RECORD"
        _regular(record)
        dist = dist_key(metadata.name[:-10].rpartition("-")[0])
        if dist in LEGACY_DISTS:
            _fail(f"运行环境含遗留依赖：{dist}")
        if not dist:
            _fail(f"wheel 元数据目录无效：{metadata.name}")
        rows, kept = set(), []
        with record.open(encoding="utf-8", newline="") as stream:
            for row in csv.reader(stream, strict=True):
                if len(row) != 3:
                    _fail(f"安装清单损坏：{record}")
                value, digest, size = row
                rel = _record_path(value)
                key = path_key(rel)
                if key in claimed:
                    _fail(f"安装清单重复归属：{rel}")
                claimed.add(key)
                if ".." in rel.parts:
                    # An ordinary prefix install may record ../.../bin/name. Never read it.
                    parts = rel.parts
                    while parts and parts[0] == "..":
                        parts = parts[1:]
                    if prepare and len(parts) == 2 and parts[0] == "bin" and parts[1] != "..":
                        continue
                    _fail(f"安装清单路径越界：{rel}")
                rows.add(rel)
                if any(part.lower().endswith(".dist-info") for part in rel.parts) and rel.parts[0] != metadata.name:
                    _fail(f"安装清单冒领其他 wheel 元数据：{rel}")
                own_metadata = rel.parent == Path(metadata.name)
                self_row = rel == Path(metadata.name) / "RECORD"
                if self_row:
                    if digest or size:
                        _fail(f"RECORD 自身不能带摘要：{rel}")
                else:
                    top = rel.parts[0].lower()
                    if (top.split(".", 1)[0] in {"sitecustomize", "usercustomize"} or top == "pyvenv.cfg"
                            or top.startswith("__editable__") or top.endswith(".egg-link")):
                        _fail(f"不支持启动钩子或可编辑安装：{rel}")
                    file = site / rel
                    for parent in reversed(file.parents):
                        if parent.is_relative_to(site) and parent not in checked_dirs:
                            _directory(parent)
                            checked_dirs.add(parent)
                    info = _regular(file)
                    cached = "__pycache__" in rel.parts or rel.suffix in {".pyc", ".pyo"}
                    installer = own_metadata and rel.name in _INSTALLER_METADATA
                    if digest or size or not (prepare and (cached or installer)):
                        algorithm, _, encoded = digest.partition("=")
                        if algorithm not in {"sha256", "sha384", "sha512"} or size != str(info.st_size):
                            _fail(f"文件摘要或大小不符：{rel}")
                        with file.open("rb") as payload:
                            actual = base64.urlsafe_b64encode(hashlib.file_digest(payload, algorithm).digest())
                        if actual.rstrip(b"=").decode("ascii") != encoded:
                            _fail(f"文件摘要或大小不符：{rel}")
                    if own_metadata and rel.name == "direct_url.json":
                        url = json.loads(file.read_text(encoding="utf-8"))
                        if (not isinstance(url, dict) or not isinstance(url.get("dir_info", {}), dict)
                                or url.get("dir_info", {}).get("editable")):
                            _fail(f"不支持可编辑安装或无效的安装来源：{rel}")
                    if (cached or installer or top == "bin" or (len(rel.parts) == 1 and rel.suffix.lower() == ".pth")
                            or any(rel.is_relative_to(p) for p in _WHEEL_TESTS.get(dist, ()))):
                        if not prepare:
                            _fail(f"未清理的安装载荷：{rel}")
                        continue
                kept.append(row)
                files.add(rel)
        if not {Path(metadata.name) / name for name in ("RECORD", "METADATA", "WHEEL")} <= rows:
            _fail(f"缺少 wheel 安装元数据：{metadata.name}")
        with (metadata / "METADATA").open("rb") as stream:
            declared = BytesHeaderParser().parse(stream).get("Name", "")
        if dist_key(declared) != dist:
            _fail(f"wheel 名称与安装目录不符：{metadata.name}")
        if dist in _BUILD_DISTS:
            if not prepare:
                _fail(f"不应携带的分发包：{metadata.name}")
            files.difference_update(Path(row[0]) for row in kept)
        else:
            text = io.StringIO(newline="")
            csv.writer(text, lineterminator="\n").writerows(kept)
            records[record.relative_to(site)] = text.getvalue().encode("utf-8")
    if not prepare:
        dirs = {parent for rel in files for parent in rel.parents}
        for folder, subdirs, names in os.walk(site, onerror=_raise):
            for name in subdirs + names:
                path = Path(folder) / name
                if path.relative_to(site) not in (dirs if not path.is_symlink() and path.is_dir() else files):
                    _fail(f"不属于 wheel 载荷：{path}")
    return files, records


def _raise(exc):
    raise exc


def _base_payload(root, *, prepare):
    for part in (PYTHON.parent, STDLIB.parent, STDLIB):
        _directory(root / part)
    reject_legacy_files(root / STDLIB)
    entry = root / PYTHON
    if entry.is_symlink() or not entry.is_file() or not os.access(entry, os.X_OK):
        _fail(f"缺少真实可执行的 {PYTHON}")
    if any(os.path.lexists(root / p) for p in ("pyvenv.cfg", "bin/pyvenv.cfg")):
        _fail("不能使用 venv 作为 CPython 基座")

    def collect(folder):
        for path in sorted((root / folder).iterdir()):
            rel = path.relative_to(root)
            name = path.name
            if rel == SITE:
                continue
            directory = not path.is_symlink() and path.is_dir()
            if folder == Path("."):
                allowed = (name in {"bin", "lib"} and directory or name in _LICENSES and not directory)
            elif folder == PYTHON.parent:
                allowed = rel in (_ALIASES | {PYTHON}) and not directory
            elif folder == STDLIB.parent:
                allowed = (rel == STDLIB and directory or path.suffix == ".dylib" and not directory
                           and not name.startswith(("libtcl", "libtk")))
            else:
                runtime = not (name in {"test", "tests", "__pycache__", "sitecustomize", "usercustomize"}
                               or name.startswith((".", "_tkinter.", "sitecustomize.", "usercustomize."))
                               or folder == STDLIB and (name in _STDLIB_NOT_SHIPPED or name.startswith("config-")))
                allowed = runtime and (directory or path.suffix in {".py", ".so", ".dylib"} or name in _LICENSES
                                       or folder == STDLIB / "lib2to3" and name in {"Grammar.txt", "PatternGrammar.txt"})
            if not allowed:
                if not prepare:
                    _fail(f"不属于运行环境载荷：{rel}")
            elif directory:
                yield from collect(rel)
            else:
                yield rel

    files = set(collect(Path(".")))
    for rel in files:
        source = root / rel
        if source.is_symlink():
            target = source.readlink()
            if (rel not in _ALIASES and rel.suffix != ".dylib" or len(target.parts) != 1
                    or target.is_absolute() or ".." in target.parts or rel.parent / target not in files):
                _fail(f"链接必须指向包内同目录运行文件：{rel}")
            try:
                resolved = source.resolve(strict=True)
            except (OSError, RuntimeError):
                _fail(f"链接目标无效：{rel}")
            if (resolved.parent != source.parent
                    or (resolved != entry if rel in _ALIASES else resolved.suffix != ".dylib")):
                _fail(f"链接没有指向对应的包内文件：{rel}")
        else:
            _regular(source)
    return files


def _native_files(sources):
    native = []
    for rel, path in sorted(sources.items()):
        if path.is_symlink():  # Only checked CPython/dylib aliases can arrive here.
            continue
        with path.open("rb") as stream:
            magic = stream.read(4)
            # Java classes share FAT_MAGIC, but their version field is not a slice count.
            macho = magic in _MACHO
            if magic == b"\xca\xfe\xba\xbe":
                count = stream.read(4)
                macho = len(count) == 4 and 0 < int.from_bytes(count, "big") < 32
        if macho:
            native.append(path)
        elif rel.parent == PYTHON.parent or rel.suffix in {".dylib", ".so"}:
            _fail(f"不是 Mach-O 原生文件：{rel}")
    return native


def _write_tree(output, sources, records=None, *, native_check=False):
    records = records or {}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.mkdir(mode=0o755)  # Exclusive: never delete or replace an existing destination.
    try:
        (output / SITE).mkdir(parents=True)
        for rel, source in sorted(sources.items()):
            target = output / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.is_symlink():
                target.symlink_to(source.readlink())
            else:
                with target.open("xb") as dest:
                    if rel in records:
                        dest.write(records[rel])
                    else:
                        with source.open("rb") as stream:
                            shutil.copyfileobj(stream, dest)
                target.chmod(0o755 if source.stat().st_mode & 0o111 else 0o644)
        if records or native_check:
            # Recheck copied bytes, including RECORD hashes, before exposing success.
            files = inspect_tree(output)
            if native_check:
                check_native_files(output.resolve(), files)
    except BaseException:
        shutil.rmtree(output)
        raise


def prepare_runtime(python_prefix, site_packages, output, *, native_check=False):
    """Copy two explicit, trusted offline inputs to a new directory; execute neither."""
    root, site = _directory(python_prefix), _directory(site_packages)
    if ((overlaps(root, site) and site != root / SITE)
            or any(overlaps(output, p) for p in (root, site))):
        _fail("CPython、依赖及输出目录不能重叠（显式选择基座自己的 site-packages 除外）")
    base = _base_payload(root, prepare=True)
    wheels, records = _wheel_payload(site, prepare=True)
    if not records:
        _fail("没有可携带的生产 wheel 安装清单")
    sources = {rel: root / rel for rel in base} | {SITE / rel: site / rel for rel in wheels}
    _write_tree(output, sources, {SITE / rel: data for rel, data in records.items()}, native_check=native_check)


def inspect_tree(root, *, copy_to=None):
    """Reject loose files and indirection in a prepared runtime before executing it."""
    source = _directory(root)
    base = _base_payload(source, prepare=False)
    wheels, _ = _wheel_payload(_directory(source / SITE), prepare=False)
    sources = {p: source / p for p in base | {SITE / rel for rel in wheels}}
    native = _native_files(sources)
    if copy_to is not None:
        if overlaps(source, copy_to):
            _fail("运行环境与副本目录不能重叠")
        _write_tree(copy_to, sources)
    return native


_LOAD = {"LC_LOAD_DYLIB", "LC_LOAD_WEAK_DYLIB", "LC_REEXPORT_DYLIB", "LC_LOAD_UPWARD_DYLIB",
         "LC_LAZY_LOAD_DYLIB", "LC_ID_DYLIB", "LC_LOAD_DYLINKER", "LC_RPATH"}


def _load_paths(text):
    command = ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("cmd "):
            command = line[4:]
            if command == "LC_DYLD_ENVIRONMENT":
                _fail("原生文件设置了 dyld 环境变量")
        elif command in _LOAD:
            match = re.fullmatch(r"(?:name|path) (.+) \(offset \d+\)", line)
            if match:
                yield command, match[1]


def _is_system(path):
    return ".." not in path.parts and any(path.is_relative_to(base) for base in
                                         ("/usr/lib", "/System/Library"))


def _native_location(value, loader, root):
    if _is_system(Path(value)):
        return Path(value)
    for token, base in (("@loader_path", loader.parent), ("@executable_path", root / PYTHON.parent)):
        if value == token or value.startswith(token + "/"):
            suffix = value[len(token):].removeprefix("/")
            # Walk every prefix: a path that exits and then re-enters is not relocatable.
            location = base
            for piece in Path(suffix).parts:
                location = (location / piece).resolve()
                if not location.is_relative_to(root):
                    _fail(f"原生路径逃出运行环境：{loader.relative_to(root)} → {value}")
            return location
    _fail(f"原生路径不受支持：{loader.relative_to(root)} → {value}")


def check_native(root, commands):
    """Resolve supported dyld references in the arm64 slice; no host fallback."""
    native = set(commands)
    rpaths = {}
    for loader, loads in commands.items():
        dependencies = [path for cmd, path in loads if cmd not in {"LC_ID_DYLIB", "LC_RPATH"}]
        # Wheel builders can leave a build-directory LC_RPATH in a leaf such as
        # libjpeg. Its absolute system loads do not consult that search path.
        if loader.suffix == ".dylib" and dependencies and all(_is_system(Path(path)) for path in dependencies):
            rpaths[loader] = []
        else:
            rpaths[loader] = [_native_location(path, loader, root) for cmd, path in loads if cmd == "LC_RPATH"]
    for loader, loads in commands.items():
        for cmd, value in loads:
            if cmd in {"LC_RPATH", "LC_ID_DYLIB"}:
                continue  # An install ID is not a load path (e.g. delocate's /DLC/... IDs).
            if value.startswith("@rpath/"):
                suffix = Path(value[len("@rpath/"):])
                if not suffix.parts or suffix.is_absolute() or ".." in suffix.parts:
                    _fail(f"无效的原生 @rpath：{loader.relative_to(root)} → {value}")
                choices = [(base / suffix if _is_system(base) else (base / suffix).resolve())
                           for base in (*rpaths[loader], *rpaths[root / PYTHON])]
            else:
                choices = [_native_location(value, loader, root)]
            if not any(_is_system(p) or p in native for p in choices):
                _fail(f"原生引用找不到包内目标：{loader.relative_to(root)} → {value}")


# pywebview creates NSApplication as a module-level side effect in its Cocoa
# backend. Inspect these package files without importing them or their parents.
# check_native_files has already inspected the arm64 slices and dyld links.
HEADLESS_MAC_PROBE = r"""
from importlib.machinery import EXTENSION_SUFFIXES
site = root / "lib/python3.12/site-packages"

def inspect_component(name, *, native=False):
    stem = site.joinpath(*name.split("."))
    paths = ([stem.with_suffix(ext) for ext in EXTENSION_SUFFIXES] if native else
             [stem / "__init__.py", stem.with_suffix(".py")])
    path = next((p for p in paths if p.is_file()), None)
    if path is None:
        raise RuntimeError(f"独立运行环境缺少组件：{name}")
    inside(path)
    if not native:
        compile(path.read_bytes(), str(path), "exec")

for name in ("webview", "webview.platforms", "webview.platforms.cocoa", "PyObjCTools.AppHelper",
             "objc", "AppKit", "Foundation", "WebKit", "Security", "Quartz", "Vision"):
    inspect_component(name)
for name in ("objc._objc", "AppKit._AppKit", "Foundation._Foundation", "WebKit._WebKit",
             "Security._Security", "Quartz.CoreGraphics._CoreGraphics", "Vision._Vision"):
    inspect_component(name, native=True)
"""


# Execute this with the copied interpreter, not the builder's Python. The
# app directory is added only after dependency provenance has been checked.
PROBE = r'''
import importlib, platform, sys
from pathlib import Path
root, app = map(Path, sys.argv[1:])

def inside(path):
    if not path or not Path(path).resolve().is_relative_to(root):
        raise RuntimeError(f"运行时引用了包外 Python 路径：{path}")

if (sys.platform, platform.machine(), sys.implementation.cache_tag) != ("darwin", "arm64", "cpython-312"):
    raise RuntimeError("需要原生 arm64 CPython 3.12")
if Path(sys.executable).resolve() != root / "bin/python3.12":
    raise RuntimeError("未执行候选内的 Python")
for path in (sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix, *sys.path):
    inside(path)
''' + RUNTIME_PROBE + HEADLESS_MAC_PROBE + r'''
for name in ("openpyxl", "babel", "requests", "dateutil", "ssl", "sqlite3"):
    importlib.import_module(name)
for module in tuple(sys.modules.values()):
    filename = getattr(module, "__file__", None)
    if filename:
        inside(filename)
    for path in getattr(module, "__path__", ()):
        inside(path)
for path in sys.path:
    inside(path)
if not (app / "scripts/webstatic/app/index.html").is_file():
    raise RuntimeError("缺少已构建的桌面页面")
sys.path[:0] = [str(app / "scripts"), str(app)]
''' + CONNECTOR_PROBE + r'''
for name in ("core.journal.loader", "importers.ingestion", "importers.ibkr_wrapped"):
    if not Path(importlib.import_module(name).__file__).resolve().is_relative_to(app.resolve()):
        raise RuntimeError(f"应用模块未来自候选：{name}")
import china_bean_importers
import webapp
from core.runs import _venv_python
if Path(_venv_python(webapp.ROOT)).resolve() != root / "bin/python3.12":
    raise RuntimeError("结账子进程未绑定包内 Python")
'''


def _run(scratch, *args, timeout=60):
    env = dict(HOME=scratch, TMPDIR=scratch, PATH=SYSTEM_PATH, PYTHONUTF8="1",
               PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1",
               LEDGER_DATA_HOME=str(Path(scratch) / "data"), LEDGER_ROOT=str(Path(scratch) / "book"))
    result = subprocess.run(args, cwd=scratch, env=env, text=True, encoding="utf-8",
                            errors="replace", capture_output=True, timeout=timeout)
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        _fail(f"{Path(args[0]).name} 检查失败：{detail[-2000:]}")
    return result.stdout


def check_native_files(root, files):
    with tempfile.TemporaryDirectory(prefix="ledger-mac-native-") as scratch:
        commands = {}
        for file in files:
            if "arm64" not in _run(scratch, "/usr/bin/lipo", "-archs", str(file)).split():
                _fail(f"缺少 arm64 原生切片：{file.relative_to(root)}")
            commands[file] = list(_load_paths(_run(scratch, "/usr/bin/otool", "-arch", "arm64", "-l", str(file))))
        check_native(root, commands)


def verify_bound_runtime(python):
    with tempfile.TemporaryDirectory(prefix="ledger-bound-probe-") as scratch:
        _run(scratch, str(python.absolute()), "-I", "-B", "-X", "utf8", "-c", RUNTIME_PROBE)


def verify_runtime(root, app, demo_builder):
    files = inspect_tree(root)
    root = root.resolve()
    check_native_files(root, files)
    check_application(root, app)
    generate_demo(root, app, demo_builder)


def check_application(root, app):
    """This step requires a logged-in macOS session able to launch the signed XPC."""
    with tempfile.TemporaryDirectory(prefix="ledger-mac-probe-") as scratch:
        python = str(root / PYTHON)
        # The runtime probe imports the application with an explicit, isolated
        # book. Give that book only the code-supplied empty policy template.
        policy = Path(scratch) / "book" / "config" / "policy.yaml"
        policy.parent.mkdir(parents=True)
        shutil.copyfile(app / "config" / "policy-template.yaml", policy)
        _run(scratch, python, "-I", "-B", "-X", "utf8", "-c", PROBE, str(root), str(app))


def generate_demo(root, app, demo_builder):
    with tempfile.TemporaryDirectory(prefix="ledger-demo-probe-") as scratch:
        python = str(root / PYTHON)
        _run(scratch, python, "-I", "-B", "-X", "utf8", "-c",
             "import sys; sys.path.insert(0, sys.argv[1]); from build_portable import build_demo_workspace; "
             "from pathlib import Path; build_demo_workspace(Path(sys.argv[2]))",
             str(demo_builder), str(app), timeout=1500)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python-prefix", type=Path, required=True, help="Trusted CPython 3.12 install-only directory.")
    parser.add_argument("--site-packages", type=Path, required=True, help="Dedicated offline wheel install or uv target.")
    parser.add_argument("--output", type=Path, required=True, help="New prepared runtime directory.")
    parser.add_argument("--check-native", action="store_true", help="Check arm64/dyld with lipo and otool; do not run Python from the output.")
    args = parser.parse_args()
    try:
        prepare_runtime(args.python_prefix.expanduser(), args.site_packages.expanduser(), args.output.expanduser(),
                        native_check=args.check_native)
    except (OSError, ValueError, csv.Error, subprocess.SubprocessError) as exc:
        parser.exit(1, f"{exc}\n")
