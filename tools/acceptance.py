"""Explicit package acceptance; no installed-app or personal-ledger discovery.

The Python invoking this tool runs pytest. --runtime is the candidate's actual
interpreter, independently probed and used by candidate-specific tests. Only
an independently copied reference is exposed to the legacy live_root facade.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path, PureWindowsPath
import plistlib
import re
import shlex
import signal
import stat
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parents[1]
MANIFEST_ENV = "LEDGER_ACCEPTANCE_MANIFEST"
MARKER = ".acceptance-work.json"
SECRET_FILES = {"transferwise.yaml", "ibkr.yaml", "kraken.yaml", "pdf.yaml"}
SECRET_KEYS = {"token", "secret", "password", "pdf_password", "api_key", "api_secret",
               "private_key", "access_token", "refresh_token"}


class AcceptanceError(ValueError):
    pass


def absolute(value):
    return Path(os.path.abspath(Path(value).expanduser()))


def within(path, parent):
    return path == parent or path.is_relative_to(parent)


def reject_managed(path):
    """Reject known live/install locations without reading a registry or book."""
    home = Path.home()
    blocked = [home / "Applications", Path("/Applications"),
               home / "Library/Application Support/统一账本", home / ".local/share/ledger",
               home / "AppData/Local/ledger", REPO / "dist/当前版本", REPO / "dist/历史版本"]
    if os.environ.get("LOCALAPPDATA"):
        blocked.append(Path(os.environ["LOCALAPPDATA"]) / "ledger")
    resolved = path.resolve()
    if any(within(path, p) or within(resolved, p.resolve()) for p in blocked):
        raise AcceptanceError("目标位于正式安装/用户数据或发行位置；请显式提供独立候选和参考副本。")


def resolved_directory(value, label):
    path = absolute(value)
    reject_managed(path)
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
        raise AcceptanceError(label + "不能是目录链接或junction。")
    if not path.is_dir():
        raise AcceptanceError(label + "目录不存在。")
    return path.resolve()


def candidate_layout(value):
    candidate = resolved_directory(value, "候选")
    bound = None
    if candidate.suffix.lower() == ".app":
        if sys.platform != "darwin":
            raise AcceptanceError("此宿主不能执行Mac候选。")
        code = candidate / "Contents/Resources/app"
        try:
            info = plistlib.loads((candidate / "Contents/Info.plist").read_bytes())
            name = info["CFBundleExecutable"]
            if Path(name).name != name:
                raise ValueError()
            launcher = candidate / "Contents/MacOS" / name
            line = next(x for x in launcher.read_text().splitlines() if x.startswith("python="))
            values = shlex.split(line[len("python="):])
            if len(values) != 1 or "$" in values[0]:
                raise ValueError()
            bound = absolute(values[0])
        except (OSError, ValueError, KeyError, StopIteration, TypeError) as exc:
            raise AcceptanceError("Mac候选布局或显式Python启动绑定无效。") from exc
        kind = "mac-app"
    else:
        if os.name != "nt":
            raise AcceptanceError("此宿主不能执行Windows程序目录。")
        code = candidate / "app"
        bound = candidate / "python/python.exe"
        kind = "windows-portable"
    for rel in ("import.py", "scripts/desktop.py", "core/__init__.py", "config/policy-template.yaml",
                "core/journal/loader.py", "importers/ingestion.py", "importers/LICENSE-tariochbctools.txt",
                "scripts/webstatic/app/index.html"):
        if not (code / rel).is_file() or not (code / rel).resolve().is_relative_to(candidate):
            raise AcceptanceError("候选缺少必需代码/静态布局：" + rel)
    return dict(root=str(candidate), code=str(code), kind=kind), bound


def files_in(root):
    for folder, dirs, files in os.walk(root, followlinks=False):
        dirs.sort(); files.sort()
        for name in dirs + files:
            path = Path(folder) / name
            if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
                raise AcceptanceError("输入含目录链接/符号链接，不能作为独立验收输入。")
        for name in files:
            path = Path(folder) / name
            if not stat.S_ISREG(path.stat().st_mode):
                raise AcceptanceError("输入含非常规文件。")
            yield path


def fingerprint(root):
    rows = {}
    for path in files_in(root):
        before = path.stat()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise AcceptanceError("读取期间输入发生变化，未运行测试。")
        rows[path.relative_to(root).as_posix()] = dict(sha256=digest, size=after.st_size,
                                                      mtime_ns=after.st_mtime_ns, mode=stat.S_IMODE(after.st_mode))
    return rows


def excluded(rel):
    parts = tuple(x.lower() for x in rel.parts)
    return (any(x in {"secrets", ".git", "__pycache__", ".venv", "node_modules"} for x in parts)
            or rel.name.lower() in SECRET_FILES
            or rel.name.lower() in {"registry.yaml", "installation.json", "desktop.lock", ".lock", "credential-verification.json"})


def check_reference_file(path, root):
    if path.suffix.lower() == ".bean":
        for name in re.findall(r'^\s*include\s+"([^"]+)"', path.read_text(encoding="utf-8"), re.M):
            if (Path(name).is_absolute() or PureWindowsPath(name).is_absolute()
                    or not (path.parent / name).resolve().is_relative_to(root)):
                raise AcceptanceError("参考账本包含越界include；请提供自包含的脱敏参考。")
    if path.suffix.lower() in (".yaml", ".yml", ".json"):
        try:
            if path.suffix.lower() == ".json":
                value = json.loads(path.read_text(encoding="utf-8"))
            else:
                import yaml
                value = yaml.safe_load(path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise AcceptanceError("无法验证参考配置的凭据边界，请使用含PyYAML的测试解释器和有效配置。") from exc
        def inspect(node):
            if isinstance(node, dict):
                for key, val in node.items():
                    normalized = re.sub(r'[^a-z0-9]', '', str(key).lower())
                    names = {re.sub(r'[^a-z0-9]', '', name) for name in SECRET_KEYS}
                    schema_flag = (normalized == 'secret' and isinstance(val, bool)
                                   and 'key' in node and 'label' in node)
                    if normalized in names and val not in (None, '', False) and not schema_flag:
                        raise AcceptanceError("参考配置含旧明文凭据，请先提供脱敏参考；未复制该配置。")
                    inspect(val)
            elif isinstance(node, list):
                for val in node: inspect(val)
        inspect(value)


def copy_reference(source, destination):
    """Copy, never restore. Keep source bytes/mtime unchanged; exclude secrets/binding."""
    import shutil
    paths = list(files_in(source))
    included = [p for p in paths if not excluded(p.relative_to(source))]
    # Validate every file before copying any financial input.
    for path in included: check_reference_file(path, source)
    destination.mkdir(parents=True, exist_ok=False)
    for path in included:
        target = destination / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    included_set = set(included)
    return [p.relative_to(source).as_posix() for p in paths if p not in included_set]


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    path.chmod(0o600)


def isolated_env(work):
    env = {k: v for k, v in os.environ.items() if not k.startswith("LEDGER_")}
    env.pop("PYTEST_ADDOPTS", None)
    env.update(LEDGER_DATA_HOME=str(work / "data-home"), LEDGER_ROOT=str(work / "unbound-ledger"),
               LOCALAPPDATA=str(work / "local-appdata"), APPDATA=str(work / "appdata"),
               XDG_DATA_HOME=str(work / "xdg-data"), PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", PYTHONPATH="")
    env["PYTHONNOUSERSITE"] = "1"
    env.update(TMPDIR=str(work / "tmp"), TEMP=str(work / "tmp"), TMP=str(work / "tmp"))
    return env


def prepare_isolation(work):
    """Empty explicit runtime root with factory policy, never a real ledger."""
    import shutil
    env = isolated_env(work)
    for key in ("LEDGER_DATA_HOME", "LOCALAPPDATA", "APPDATA", "XDG_DATA_HOME", "TMPDIR"):
        Path(env[key]).mkdir(mode=0o700)
    config = Path(env["LEDGER_ROOT"]) / "config"
    config.mkdir(parents=True)
    shutil.copyfile(REPO / "config/policy-template.yaml", config / "policy.yaml")
    return env


def run_logged(command, *, cwd, env, log, timeout):
    """Own process group only; file output avoids inherited-pipe timeout hangs."""
    kwargs = dict(start_new_session=True) if os.name != "nt" else dict(creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    with log.open("wb") as output:
        child = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                 stdout=output, stderr=subprocess.STDOUT, **kwargs)
        try:
            return child.wait(timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(child.pid), "/T", "/F"], capture_output=True, timeout=15)
            else:
                try: os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError: pass
            child.wait(timeout=15)
            return 124


# Verify independently from the builder. Neither the runner nor a bound
# interpreter is expected to have the candidate application on sys.path.
LEGACY_MODULES = ("beancount", "beangulp", "fava", "beanprice", "beanquery", "pymupdf",
                  "fitz", "tariochbctools", "camelot")
LEGACY_DISTS = {*LEGACY_MODULES, "camelot-py", "pymupdfb"}
REQUIRED_PINS = {"pdfminer-six": "20260107", "ibflex": "1.1"}
PROBE = f'legacy_modules={LEGACY_MODULES!r}\nlegacy_dists={sorted(LEGACY_DISTS)!r}\n' + '''
import sys,json,platform,hashlib,re,importlib.metadata as m
from importlib.util import find_spec
legacy=[name for name in legacy_modules if find_spec(name) is not None]
packages={}; critical={}; has_legacy_dist=False
for d in m.distributions():
 name=d.metadata.get('Name')
 if not name:continue
 packages[name]=d.version
 key=re.sub(r'[-_.]+','-',name).lower()
 if key in legacy_dists:
  has_legacy_dist=True
  continue
 if (key in {'pdfminer-six','pyyaml','ibflex','china-bean-importers','flask','requests','urllib3','cryptography','pytest','pluggy'}
     or name.lower().startswith(('pyobjc','winrt'))):
  values={}
  for f in d.files or []:
   p=d.locate_file(f)
   if (p.suffix.lower() in {'.py','.so','.pyd','.dll'} or (key=='pdfminer-six' and p.name.endswith('.json.gz'))) and p.is_file():
    values[str(f)]=hashlib.sha256(p.read_bytes()).hexdigest()
  critical[name]=dict(files=len(values),sha256=hashlib.sha256(json.dumps(values,sort_keys=True).encode()).hexdigest())
if not legacy and not has_legacy_dist:
 import flask,yaml,pdfminer.high_level,ibflex
print('ACCEPTANCE_RUNTIME '+json.dumps(dict(executable=sys.executable,prefix=sys.prefix,base_prefix=sys.base_prefix,legacy_modules=legacy,
 version=sys.version,platform=sys.platform,machine=platform.machine(),packages=packages,critical_packages=critical),sort_keys=True))
'''


def runtime_identity(runtime, candidate, bound, work, env, *, log_name="runtime-probe.log"):
    runtime = absolute(runtime)
    reject_managed(runtime)
    if not runtime.is_file() or not os.access(runtime, os.X_OK):
        raise AcceptanceError("显式runtime不是可执行解释器。")
    # Preserve the venv invocation, not just its binary symlink target: two
    # environments may resolve to the same base Python but have different deps.
    if runtime.parent.resolve() / runtime.name != bound.parent.resolve() / bound.name:
        raise AcceptanceError("runtime与候选启动绑定不一致；不能改测开发解释器或其他环境。")
    log = work / log_name
    rc = run_logged([str(runtime), "-I", "-B", "-c", PROBE], cwd=work, env=env, log=log, timeout=30)
    line = next((s for s in log.read_text(errors="replace").splitlines() if s.startswith("ACCEPTANCE_RUNTIME ")), None)
    if rc or line is None:
        raise AcceptanceError(f"runtime探针失败；见隔离目录{log_name}。")
    identity = json.loads(line[len("ACCEPTANCE_RUNTIME "):])
    expected = "darwin" if candidate["kind"] == "mac-app" else "win32"
    if identity["platform"] != expected or Path(identity["executable"]).resolve() != runtime.resolve():
        raise AcceptanceError("runtime实际平台/解释器与候选不一致。")
    packages = identity["packages"]
    versions = {re.sub(r"[-_.]+", "-", name).lower(): version for name, version in packages.items()}
    legacy = (LEGACY_DISTS & versions.keys()) | set(identity["legacy_modules"])
    if legacy:
        raise AcceptanceError("runtime含遗留依赖：" + ", ".join(sorted(legacy)))
    if not {"flask", "pyyaml"} <= versions.keys() or any(versions.get(k) != v for k, v in REQUIRED_PINS.items()):
        raise AcceptanceError("runtime基础依赖缺失或版本不符，需要 Flask、PyYAML、pdfminer.six==20260107 和 ibflex==1.1。")
    identity.update(invocation=str(runtime), binary_sha256=hashlib.sha256(runtime.resolve().read_bytes()).hexdigest(),
                    dependencies_sha256=hashlib.sha256(json.dumps(
                        [packages, identity['critical_packages']], sort_keys=True).encode()).hexdigest())
    return identity


def browser_identity(value, work, env, candidate):
    if value is None:
        return None
    browser = absolute(value)
    if not browser.is_file() or not os.access(browser, os.X_OK):
        raise AcceptanceError("--browser必须是显式可执行Chromium浏览器，不接受目录或缺失路径。")
    resolved = browser.resolve()
    if (within(resolved, Path(candidate["root"]))
            or any(p.lower() in {"统一账本.app", "incake.app"} for p in resolved.parts)
            or not re.match(r'^(?:google chrome|chromium|chrome|microsoft edge|msedge|brave)', resolved.name, re.I)):
        raise AcceptanceError("不能把账本应用、候选程序或其他解释器作为浏览器运行。")
    log = work / "browser-version.log"
    rc = run_logged([str(browser), "--headless=new", "--no-first-run", "--no-default-browser-check",
                     "--disable-background-networking", "--user-data-dir=" + str(work / "browser-probe-profile"),
                     "--version"], cwd=work, env=env, log=log, timeout=15)
    version = log.read_text(errors="replace").strip()
    if rc or not re.search(r"Chromium|Google Chrome|Microsoft Edge|Brave", version, re.I):
        raise AcceptanceError("--browser不是受支持的Chromium测试浏览器，未运行测试。")
    return dict(executable=str(browser), version=version[:300],
                sha256=hashlib.sha256(browser.read_bytes()).hexdigest())


def load_context():
    """Small strict manifest reader for tests; absence is an explicit condition."""
    name = os.environ.get(MANIFEST_ENV)
    if not name:
        return None
    try:
        path = absolute(name)
        if path.is_symlink(): raise ValueError()
        value = json.loads(path.read_text(encoding="utf-8"))
        if value["version"] != 1: raise ValueError()
        work = Path(value["work_dir"]).resolve()
        reject_managed(work)
        if path.resolve() != work / "acceptance.json": raise ValueError()
        if json.loads((work / MARKER).read_text())["identity"] != value["identity"]: raise ValueError()
        candidate, bound = candidate_layout(value["candidate"]["root"])
        if candidate != value["candidate"]: raise ValueError()
        for key in ("data_home", "ledger_root", "reference_copy", "temp_dir"):
            target = value["isolation"].get(key)
            if target:
                p = Path(target).resolve(); reject_managed(p)
                if p == work or not p.is_relative_to(work): raise ValueError()
        runtime = absolute(value["runtime"]["invocation"])
        reject_managed(runtime)
        if runtime.parent.resolve() / runtime.name != bound.parent.resolve() / bound.name: raise ValueError()
        if not runtime.is_file(): raise ValueError()
        reference = value["isolation"].get("reference_copy")
        if reference and not (Path(reference) / "main.bean").is_file(): raise ValueError()
        return value
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise AcceptanceError("显式验收manifest无效或目标漂移，不会回落默认候选/账本。") from exc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--runtime", required=True)
    parser.add_argument("--work-dir", required=True)
    parser.add_argument("--reference-root")
    parser.add_argument("--browser", help="显式Chromium可执行文件；不继承LEDGER_TEST_BROWSER")
    parser.add_argument("--offline", action="store_true", help="显式设置现有LEDGER_CORRECTION_OFFLINE=1报价/更正离线策略；不是OS网络沙箱")
    parser.add_argument("--timeout", type=float, default=900)
    parser.add_argument("pytest_args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    work = None; result = dict(status="invalid", exit_code=2)
    try:
        targets = args.pytest_args[1:] if args.pytest_args[:1] == ["--"] else args.pytest_args
        if not targets or not math.isfinite(args.timeout) or args.timeout <= 0:
            raise AcceptanceError("必须显式选择pytest目标并提供正超时，不能默认运行全仓。")
        if any(x.split("=", 1)[0] in ("--basetemp", "--rootdir", "--pyargs") for x in targets):
            raise AcceptanceError("隔离目录/测试根由入口管理，不允许覆盖。")
        if not any((REPO / x.split("::", 1)[0]).is_file() or (REPO / x).is_dir() for x in targets if not x.startswith("-")):
            raise AcceptanceError("pytest参数没有明确存在的测试目标。")
        candidate, bound = candidate_layout(args.candidate)
        selected_work = absolute(args.work_dir); reject_managed(selected_work)
        reference = resolved_directory(args.reference_root, "参考账本") if args.reference_root else None
        for source in (Path(candidate["root"]), reference):
            if source and (within(selected_work.resolve(), source) or within(source, selected_work.resolve())):
                raise AcceptanceError("工作目录必须与候选/参考完全独立，不能使用链接别名。")
        if selected_work.exists() or selected_work.is_symlink():
            raise AcceptanceError("工作目录必须是新目录，已有证据不能覆盖。")
        if reference and (not (reference / "main.bean").is_file() or not (reference / "accounts.bean").is_file()):
            raise AcceptanceError("参考账本缺少main.bean/accounts.bean。")
        selected_work.mkdir(parents=True, mode=0o700); work = selected_work.resolve()
        import uuid
        identity = uuid.uuid4().hex
        write_json(work / MARKER, dict(identity=identity))
        env = prepare_isolation(work)
        runtime = runtime_identity(args.runtime, candidate, bound, work, env)
        runner = runtime_identity(sys.executable, candidate, absolute(sys.executable), work, env, log_name="runner-probe.log")
        if "pytest" not in {x.lower() for x in runner["packages"]}:
            raise AcceptanceError("调用入口的测试解释器缺少pytest，不能改测其他宿主。")
        browser = browser_identity(args.browser, work, env, candidate)
        frontend_evidence = work / "frontend-evidence"
        frontend_evidence.mkdir()
        env["LEDGER_FRONTEND_EVIDENCE_DIR"] = str(frontend_evidence)
        if browser: env["LEDGER_TEST_BROWSER"] = browser["executable"]
        if args.offline: env["LEDGER_CORRECTION_OFFLINE"] = "1"
        package_before = fingerprint(Path(candidate["root"]))
        prefix = Path(candidate["code"]).relative_to(Path(candidate["root"])).as_posix() + "/"
        static_prefix = prefix + "scripts/webstatic/"
        def part_hash(static):
            values = {name[len(prefix):]: row["sha256"] for name, row in package_before.items()
                      if name.startswith(prefix) and name.startswith(static_prefix) == static}
            return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()
        original_before = fingerprint(reference) if reference else None
        copied = work / "reference-copy" if reference else None
        omissions = copy_reference(reference, copied) if reference else []
        if reference and fingerprint(reference) != original_before:
            raise AcceptanceError("复制期间参考发生变化，未运行测试。")
        manifest = dict(version=1, identity=identity, candidate=candidate, runtime=runtime, work_dir=str(work),
                        runner=runner,
                        test_configuration=dict(browser=browser, correction_offline=args.offline,
                                                frontend_evidence=str(frontend_evidence)),
                        candidate_identity=dict(code_sha256=part_hash(False), static_sha256=part_hash(True),
                                                file_count=len(package_before)),
                        isolation=dict(data_home=env["LEDGER_DATA_HOME"], ledger_root=env["LEDGER_ROOT"],
                                       reference_copy=str(copied) if copied else None, temp_dir=env["TMPDIR"]),
                        excluded_reference_files=omissions)
        write_json(work / "acceptance.json", manifest)
        manifest_digest = hashlib.sha256((work / "acceptance.json").read_bytes()).hexdigest()
        write_json(work / "candidate-before.json", package_before)
        if reference: write_json(work / "reference-before.json", original_before)
        env[MANIFEST_ENV] = str(work / "acceptance.json")
        host = str(REPO / "tools/acceptance_runner.py")
        command = [sys.executable, "-B", host, "--basetemp", str(work / "pytest-tmp"),
                   "-p", "no:cacheprovider", *targets]
        rc = run_logged(command, cwd=REPO, env=env, log=work / "pytest.log", timeout=args.timeout)
        cleanup_rc = run_logged([sys.executable, "-B", host, "--cleanup", str(work), identity], cwd=REPO, env=env,
                                log=work / "keychain-cleanup.log", timeout=30)
        cleanup_info = json.loads((work / "keychain-cleanup.json").read_text()) if (work / "keychain-cleanup.json").is_file() else None
        runner_info = json.loads((work / "runner-result.json").read_text()) if (work / "runner-result.json").is_file() else None
        package_after = fingerprint(Path(candidate["root"]))
        reference_after = fingerprint(reference) if reference else None
        runtime_after = runtime_identity(args.runtime, candidate, bound, work, env, log_name="runtime-after.log")
        runner_after = runtime_identity(sys.executable, candidate, absolute(sys.executable), work, env, log_name="runner-after.log")
        runtime_intact = (runtime_after["binary_sha256"] == runtime["binary_sha256"]
                          and runtime_after["dependencies_sha256"] == runtime["dependencies_sha256"])
        runner_intact = (runner_after["binary_sha256"] == runner["binary_sha256"]
                        and runner_after["dependencies_sha256"] == runner["dependencies_sha256"])
        manifest_intact = hashlib.sha256((work / "acceptance.json").read_bytes()).hexdigest() == manifest_digest
        browser_intact = not browser or hashlib.sha256(Path(browser["executable"]).read_bytes()).hexdigest() == browser["sha256"]
        intact = (package_after == package_before and reference_after == original_before
                  and runtime_intact and runner_intact and manifest_intact and browser_intact
                  and cleanup_rc == 0 and cleanup_info and cleanup_info.get("cleaned") is True)
        write_json(work / "candidate-after.json", package_after)
        write_json(work / "runtime-after.json", runtime_after)
        write_json(work / "runner-after.json", runner_after)
        if reference: write_json(work / "reference-after.json", reference_after)
        code = (rc if rc >= 0 else 128 - rc) if intact else 3
        result.update(status="passed" if code == 0 else "failed", exit_code=code,
                      pytest_exit=runner_info["pytest_exit"] if runner_info else None, test_process_exit=rc, command=command,
                      candidate_unchanged=package_after == package_before,
                      reference_unchanged=reference_after == original_before, reference_configured=bool(reference),
                      runtime_unchanged=runtime_intact,
                      runner_unchanged=runner_intact,
                      manifest_unchanged=manifest_intact,
                      browser_unchanged=browser_intact, keychain_cleanup=cleanup_info,
                      candidate_fingerprint=hashlib.sha256(json.dumps(package_before, sort_keys=True).encode()).hexdigest(),
                      runtime_fingerprint=runtime["dependencies_sha256"])
        result["conditions"] = dict(candidate_runtime_configured=True, reference_configured=bool(reference),
                                    browser_configured=bool(browser), correction_offline=args.offline)
    except (AcceptanceError, OSError, ValueError, subprocess.SubprocessError) as exc:
        result["detail"] = str(exc)
    if work:
        write_json(work / "result.json", result)
    print(json.dumps(dict(status=result["status"], exit_code=result["exit_code"], work_dir=str(work) if work else None,
                          **({"conditions": result["conditions"]} if "conditions" in result else {}),
                          **({"detail": result["detail"]} if "detail" in result else {})), ensure_ascii=False))
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
