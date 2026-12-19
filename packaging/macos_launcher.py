"""Open a bound Mac desktop or explicitly initialize an isolated candidate."""
from datetime import date
import json
import os
from pathlib import Path
import platform
import runpy
import shutil
import stat
import subprocess
import sys
import tempfile
import unicodedata


STANDALONE_MODE = "standalone-first-run"
STANDALONE_HOME = Path("~/Library/Application Support/统一账本独立候选")
BOUND_HOME = Path("~/Library/Application Support/统一账本")
STANDALONE_PYTHON = Path("runtime/bin/python3.12")
BOOK_FILES = ("main.bean", "accounts.bean", "opening.bean")


def demo_home(home, code):
    """Keep mutable demo workspaces outside the signed application."""
    workspaces = home / "workspaces"
    workspaces.mkdir(exist_ok=True, mode=0o700)
    demo = workspaces / "demo"
    if not demo.exists():
        with tempfile.TemporaryDirectory(dir=workspaces) as staging:
            prepared = Path(staging) / "demo"
            shutil.copytree(code / "demo", prepared)
            try:
                prepared.rename(demo)
            except OSError:
                if not (demo / "main.bean").is_file():
                    raise
    return workspaces


def candidate_home(value=STANDALONE_HOME):
    if not isinstance(value, (str, Path)):
        raise ValueError("数据位置无效，需要绝对路径或 ~/ 下的路径。")
    path = Path(value)
    if len(path.parts) < 2 or ".." in path.parts or path.parts[0] not in {"/", "~"}:
        raise ValueError("数据位置无效，需要绝对路径或 ~/ 下的路径，不能含 ..。")
    base = Path.home().resolve() if path.parts[0] == "~" else Path("/")
    home = base.joinpath(*path.parts[1:])
    for component in path.parts[1:-1]:
        base /= component
        try:
            info = base.lstat()
        except FileNotFoundError:
            break
        if not stat.S_ISDIR(info.st_mode) or not info.st_mode & 0o111 or not os.access(base, os.X_OK):
            raise ValueError(f"数据位置包含链接、文件或不可访问目录 {base}")
    return home


def check_home_location(home, *protected):
    def key(path):
        return Path(unicodedata.normalize("NFD", str(path)).casefold())

    def conflicts(path):
        other = key(path)
        return selected.is_relative_to(other) or other.is_relative_to(selected)

    selected = key(home)
    old_home = BOUND_HOME.expanduser()
    if any(conflicts(p) for p in (old_home, old_home.resolve(), *protected)):
        raise ValueError("数据位置无效，不能与日常数据、程序或构建运行环境互相包含。")


def _data_dir(path, device, *, optional=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        if optional:
            return None
        raise
    if (info.st_dev != device or not stat.S_ISDIR(info.st_mode) or not info.st_mode & 0o111
            or not os.access(path, os.X_OK)):
        raise ValueError(f"不是可访问的本地数据目录：{path}")
    return info


def _data_file(path, device, *, optional=False):
    def readable(info):
        return (info.st_dev == device and stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and info.st_mode & 0o444)

    try:
        info = path.lstat()
    except FileNotFoundError:
        if optional:
            return None
        raise
    if not readable(info):
        raise ValueError(f"不是可读的独立数据文件：{path}")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    if not readable(os.fstat(fd)):
        os.close(fd)
        raise ValueError(f"不是可读的独立数据文件：{path}")
    return os.fdopen(fd, encoding="utf-8")


def candidate_book(home, *, binding_home=None):
    """Check the book and binding, against the final location when staged."""
    import yaml
    from core.domain.workspace_names import ID_RE

    def damaged():
        return ValueError(f"账本不完整或路径已变更。请检查 {home}。原文件未被覆盖。")

    try:
        info = home.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise damaged() from exc

    class UniqueKeys(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            keys = [self.construct_object(key, deep=deep) for key, _ in node.value]
            if not all(isinstance(key, str) for key in keys) or len(set(keys)) != len(keys):
                raise damaged()
            return super().construct_mapping(node, deep=deep)

    try:
        _data_dir(home, info.st_dev)
        if os.path.lexists(home / "registry.yaml.part"):
            raise damaged()
        with _data_file(home / "registry.yaml", info.st_dev) as registry:
            doc = yaml.load(registry, Loader=UniqueKeys)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise damaged() from exc
    if (not isinstance(doc, dict) or type(doc.get("version")) is not int or doc["version"] != 1
            or doc.get("main") != "main" or not isinstance(doc.get("ledgers"), list)):
        raise damaged()
    rows = {}
    registered_home = binding_home if binding_home is not None else home
    for row in doc["ledgers"]:
        if not isinstance(row, dict):
            raise damaged()
        lid, name = row.get("id"), row.get("name")
        if (not isinstance(lid, str) or not ID_RE.fullmatch(lid) or lid in rows or lid == "demo"
                or not isinstance(name, str) or not name.strip()):
            raise damaged()
        if row.get("root") != str(registered_home / "ledgers" / lid):
            raise damaged()
        rows[lid] = row
    if "main" not in rows:
        raise damaged()
    # The registry describes the other books; their files are checked only on use.
    ledgers = home / "ledgers"
    book = ledgers / "main"
    try:
        _data_dir(ledgers, info.st_dev)
        _data_dir(book, info.st_dev)
        for name in (*BOOK_FILES, "prices.bean"):
            with _data_file(book / name, info.st_dev):
                pass
        _data_dir(book / "config", info.st_dev)
        with _data_file(book / "config/policy.yaml", info.st_dev) as policy:
            if not isinstance(yaml.safe_load(policy), dict):
                raise damaged()
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise damaged() from exc
    return rows["main"]


def check_desktop_paths(home):
    device = home.lstat().st_dev
    lock = _data_file(home / "desktop.lock", device, optional=True)
    if lock is not None:
        lock.close()
    store = home / "workspaces"
    if (_data_dir(store, device, optional=True) and _data_dir(store / "demo", device, optional=True)):
        with _data_file(store / "demo/main.bean", device):
            pass


def _publish_new_directory(prepared, home):
    """Atomically publish the directory, including when an empty destination races us."""
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        rename = libc.renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        result = rename(os.fsencode(prepared), os.fsencode(home), 0x00000004)  # RENAME_EXCL
    elif sys.platform == "linux":
        rename = libc.renameat2
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        result = rename(-100, os.fsencode(prepared), -100, os.fsencode(home), 1)  # AT_FDCWD, RENAME_NOREPLACE
    else:
        raise ValueError("无法安全创建账本目录，原有文件未变更。")
    if result:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(home))


def initialize_candidate(home, code):
    import yaml
    from core import workspaces

    home.parent.mkdir(parents=True, exist_ok=True)
    name = "主账本"
    row = dict(id="main", name=name, root=str(home / "ledgers/main"), created=date.today().isoformat())
    doc = dict(workspaces.empty_registry(), main="main", ledgers=[row])
    with tempfile.TemporaryDirectory(prefix=".ledger-first-run-", dir=home.parent) as staged:
        prepared = Path(staged) / "book-home"
        prepared.mkdir(mode=0o700)
        workspaces.scaffold(prepared / "ledgers/main", name, policy_template=code / "config/policy-template.yaml")
        registry = prepared / "registry.yaml"
        registry.write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
        candidate_book(prepared, binding_home=home)
        try:
            _publish_new_directory(prepared, home)
        except FileExistsError as exc:
            raise ValueError(f"目录 {home} 已存在，请核对后重试。") from exc
    return row


def is_interactive(args):
    return not args or all(arg.startswith("-psn_") for arg in args)


def confirm_first_run(home):
    script = ('on run argv\n'
              'display dialog ("将在以下独立目录创建空白主账本，不会读取或迁移旧账：" & return & (item 1 of argv)) '
              'with title "incake · 首次建账" buttons {"取消", "创建空白主账本"} '
              'default button "取消" cancel button "取消"\nend run')
    result = subprocess.run(["/usr/bin/osascript", "-e", script, "--", str(home)],
                            check=False, capture_output=True)
    if result.returncode and b"(-128)" not in result.stderr:
        raise ValueError("无法显示建账确认窗口。请重新打开 incake，账本尚未创建。")
    return result.returncode == 0


def running_candidate_python(resources):
    runtime = resources / "runtime"
    entry = resources / STANDALONE_PYTHON
    if ((sys.platform, platform.machine(), sys.implementation.cache_tag) != ("darwin", "arm64", "cpython-312")
            or runtime.resolve() != runtime or entry.resolve(strict=True) != entry
            or Path(sys.executable).resolve() != entry
            or any(not path or not Path(path).resolve().is_relative_to(runtime)
                   for path in (sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix, *sys.path))):
        raise ValueError("无法启动内置运行环境，请在 Apple 芯片 Mac 上重新解压应用。")
    return entry


def launch_standalone(resources, binding, args):
    if binding.get("runtime") != STANDALONE_PYTHON.as_posix():
        raise ValueError("内置运行环境路径不正确，请重新解压应用。")
    if not is_interactive(args) and args not in (["--check"], ["--diag"], ["--initialize"]):
        raise ValueError("仅支持 --check、--diag 或 --initialize。")
    python = running_candidate_python(resources)
    home = candidate_home(binding.get("data_home"))
    check_home_location(home, resources.parents[1])
    book, code = home / "ledgers/main", resources / "app"
    sys.path[:0] = [str(code / "scripts"), str(code)]
    row = candidate_book(home)
    if row is not None:
        from core.composition.desktop_upgrade import prepare
        prepare(home, check_only=not is_interactive(args))
    report = {"mode": STANDALONE_MODE, "version": binding["version"], "book": str(book),
              "data_home": str(home), "installation": str(resources / "installation.json"), "runtime": str(python),
              "architecture": platform.machine(), "python_version": platform.python_version()}

    def status():
        report["state"] = "ready" if row else "uninitialized"
        if row:
            report["name"] = row["name"]
        print(json.dumps(report, ensure_ascii=False))

    if args == ["--check"] or (args == ["--diag"] and row is None):
        status()
        return
    if row is None and is_interactive(args) and not confirm_first_run(home):
        return
    if row is not None and args == ["--initialize"]:
        status()
        return
    desktop_environment(home, book, code)
    import webview.platforms.cocoa  # A missing native backend must fail before creating a book.
    if row is None:
        row = initialize_candidate(home, code)
    if args == ["--initialize"]:
        status()
        return
    import webapp
    webapp.app.config["LEDGER_STANDALONE_FIRST_RUN"] = True
    from core.composition.desktop_selection import DesktopSelection
    webapp.app.config["INCAKE_SELECTION"] = DesktopSelection(home)
    if args == ["--diag"]:
        status()
    else:
        check_desktop_paths(home)
        webapp.app.config["LEDGER_MAIN_ROOT"] = demo_home(home, code)
    run_desktop(code, args)


def launch_bound(resources, binding):
    import yaml
    home = Path(binding["data_home"]).expanduser()
    book = home / "ledgers" / "main"
    if not (home / "registry.yaml").is_file():
        raise ValueError("找不到已登记的主账本，请检查账本目录。")
    registry = yaml.safe_load((home / "registry.yaml").read_text(encoding="utf-8"))
    matches = [row for row in registry.get("ledgers", []) if row.get("id") == "main"]
    if (registry.get("main") != "main" or len(matches) != 1
            or Path(matches[0]["root"]).resolve() != book.resolve()
            or not all((book / name).is_file() for name in BOOK_FILES)):
        raise ValueError("主账本绑定或文件不完整，请检查原账本目录后重新打开。")
    if sys.argv[1:] == ["--check"]:
        print(json.dumps({"version": binding["version"], "book": str(book), "name": matches[0]["name"]},
                         ensure_ascii=False))
        return
    code = resources / "app"
    sys.path[:0] = [str(code / "scripts"), str(code)]
    from core.composition.desktop_upgrade import prepare
    prepare(home, check_only=not is_interactive(sys.argv[1:]))
    desktop_environment(home, book, code)
    import webview  # A Finder launch requires a native window.
    import webapp
    webapp.app.config["LEDGER_MAIN_ROOT"] = demo_home(home, code)
    from core.composition.desktop_selection import DesktopSelection
    webapp.app.config["INCAKE_SELECTION"] = DesktopSelection(home)
    run_desktop(code, sys.argv[1:])


def desktop_environment(home, book, code):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("LEDGER_", "PYTHON"))}
    env.update(LEDGER_DATA_HOME=str(home), LEDGER_ROOT=str(book), PYTHONUTF8="1",
               PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
    os.environ.clear()
    os.environ.update(env)
    os.chdir(code)


def run_desktop(code, args):
    entry = code / "scripts" / "desktop.py"
    sys.argv = [str(entry), *(["--diag"] if args == ["--diag"] else [])]
    runpy.run_path(str(entry), run_name="__main__")


def launch(resources=None):
    resources = resources or Path(__file__).resolve().parent
    binding = json.loads((resources / "installation.json").read_text(encoding="utf-8"))
    if "mode" not in binding:
        launch_bound(resources, binding)
    elif binding["mode"] == STANDALONE_MODE:
        launch_standalone(resources, binding, sys.argv[1:])
    else:
        raise ValueError("无法识别应用的启动方式。")


if __name__ == "__main__":
    try:
        launch()
    except Exception as exc:
        message = f"incake 启动失败：{exc}"
        print(message, file=sys.stderr)
        if is_interactive(sys.argv[1:]):
            subprocess.run(["/usr/bin/osascript", "-e",
                            'on run argv\ndisplay alert "incake 暂时无法打开" message (item 1 of argv) as critical\nend run',
                            "--", message], check=False)
        sys.exit(1)
