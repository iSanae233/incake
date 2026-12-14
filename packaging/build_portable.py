"""Source-only Mac payload builder, exported as packaging/build_portable.py.

The release coordinator pins packaging/mac-source-sha256.json independently.
An extracted source tree need not be a working copy. Only approved, matching
files and the assets referenced by the current frontend enter the application.
"""
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile

import incake_source_guard as guard
import public_files

CODE_ROOT = Path(__file__).resolve().parents[1]
MANIFEST = Path("packaging/mac-source-sha256.json")
CONFIG = frozenset(("__init__.py", "policy.py", "rules.py", "channels.py",
                    "account_defaults.py", "channels.yaml", "policy-template.yaml"))
SCRIPTS = frozenset("""
api_ops api_policy_routes api_routes audit book_corporate_actions cashflow close_month
correct_financial_facts correction_worker depreciate desktop export_registers export_reports
fair_value fetch_prices fx_reval investment_reward_candidates ledger_mcp link_counterparty manual_csv_routes statement_format_routes
mcp_backend mcp_cash_activity mcp_cash_comparison mcp_daily mcp_job_owner mcp_journal
mcp_month mcp_reports mcp_tools_server migrate_accounting migrate_data monthly_runtime
reconcile register_sheets report_common report_drill report_export report_json report_range
report_routes report_views restate_approved statement_sheets summary_export webapp
""".split())
ROOT_FILES = ("import.py", "requirements.txt", "LICENSE", "packaging/notice_sources/inter-ofl.txt")
REQUIRED = frozenset(Path(name) for name in (
    *ROOT_FILES, "scripts/desktop.py", "scripts/webapp.py", "scripts/api_routes.py",
    "scripts/close_month.py", "scripts/monthly_runtime.py", "scripts/ledger_mcp.py",
    "core/workspaces.py", "core/demo.py", "core/secretbox_macos.py",
    "config/config.py", "vendor/china_bean_importers/LICENSE", "incake_connectors/LICENSE",
    "scripts/webstatic/InterVariable.woff2",
))


class BuildError(ValueError):
    pass


def _manifest():
    raw = public_files._source(CODE_ROOT, MANIFEST).read_bytes()
    table = json.loads(raw, object_pairs_hook=public_files._unique_object)
    if not isinstance(table, dict):
        raise BuildError("invalid source inventory")
    result = {}
    for name, digest in table.items():
        guard.validate_path(name)
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
            raise BuildError("invalid source digest")
        result[Path(name)] = digest
    if not REQUIRED <= result.keys():
        raise BuildError("incomplete source inventory")
    return result


def _source(path, manifest):
    data = public_files._source(CODE_ROOT, path).read_bytes()
    if sha256(data).hexdigest() != manifest.get(path):
        raise BuildError("source digest mismatch")
    guard.validate_bytes(path.as_posix(), data)
    return data


def _runtime_policy(inventory):
    # A separate module instance keeps this invocation's source index local.
    # Retain the ordinary runtime, catalog, MIT and mapping validators.
    spec = importlib.util.spec_from_file_location("_mac_runtime_files", public_files.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def tracked(root, *prefixes):
        return {p for p in inventory if any(p.is_relative_to(prefix) for prefix in prefixes)}

    module._tracked = tracked
    return module


def _selected(path):
    return (public_files._runtime_file(path) or path.as_posix() in ROOT_FILES
            or (path.parent == Path("scripts") and path.suffix == ".py" and path.stem in SCRIPTS)
            or (path.parent == Path("config") and path.name in CONFIG)
            or path in (Path("incake_connectors") / n for n in ("__init__.py", "LICENSE", "check.py", "catalog.json", "manual_csv.py", "institutions.py", "institutions.json"))
            or re.fullmatch(r"incake_connectors/connectors/[a-z][a-z0-9-]{0,63}/mapping\.json",
                            path.as_posix()))


def _check_asset(name, data):
    # The local Mac review can carry the original HK payment mark. Never
    # enable arbitrary photos or change the public source export policy.
    if re.fullmatch(r"scripts/webstatic/app/assets/alipayhk-[\w-]{8}\.jpg", name):
        if sha256(data).hexdigest() != "f81ee090dba23647908143d2d6fd92498413b239512d3d259fe8fd2f200390ab":
            raise BuildError("unreviewed payment mark")
        return
    guard.validate_bytes(name, data)


def copy_app(app):
    """Filter into a fresh snapshot before any code from it can run."""
    manifest = _manifest()
    scripts = [p.name for p in manifest if p.parent == Path("scripts") and _selected(p)]
    assets = set(public_files._web_files(CODE_ROOT))
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp)
        for path in {p for p in manifest if _selected(p)} | assets:
            if path in assets and path not in manifest:
                if path == Path("scripts/webstatic/InterVariable.woff2"):
                    raise BuildError("unreviewed font")
                data = public_files._source(CODE_ROOT, path).read_bytes()
                _check_asset(path.as_posix(), data)
            else:
                data = _source(path, manifest)
            dest = source / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        policy = _runtime_policy(manifest)
        policy.copy_runtime(source, app, scripts=scripts, config=CONFIG, files=ROOT_FILES)


def write_sanitized(app):
    """The approved program contains a generic loader, never a user's configuration."""
    path = Path("config/config.py")
    data = _source(path, _manifest())
    with (app / path).open("xb") as out:
        out.write(data)


def _files(tree):
    if tree.is_symlink() or not tree.is_dir():
        raise BuildError("invalid tree")
    for path in tree.rglob("*"):
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise BuildError("linked or non-regular file")
        yield path


def scan_ledger_data(app):
    """Check the final names against the reviewed application and synthetic demo."""
    manifest = _manifest()
    assets = set(public_files._web_files(app))
    names = set()
    demo_names = []
    for path in _files(app):
        rel = path.relative_to(app)
        if rel.parts[0] == "demo":
            demo_names.append(rel.relative_to("demo").as_posix())
        else:
            guard.validate_path(rel.as_posix())
            names.add(rel)
    files = {p for p in manifest if _selected(p)} | assets | {Path("config/config.py")}
    if names != files:
        return ["application inventory mismatch"]
    # Exact 63 paths generated by the July synthetic workflow, including the
    # archived XLSX and reports. Any new name needs an explicit review.
    if sha256("\n".join(sorted(demo_names)).encode()).hexdigest() != (
            "943c99ae06e620c2e3fc91d3925a324981f67939e45b729adea2b68f61e27818"):
        return ["unexpected demo inventory"]
    return []


def scan_leaks(app):
    for path in _files(app):
        rel = path.relative_to(app)
        if rel.parts[0] == "demo" and path.suffix == ".xlsx":
            with zipfile.ZipFile(path) as archive:
                if sum(i.file_size for i in archive.infolist()) > 8 * 1024 * 1024:
                    return ["oversized demo workbook"]
                for entry in archive.infolist():
                    if not entry.filename.endswith((".xml", ".rels")):
                        return ["unexpected demo workbook member"]
                    guard.validate_bytes("example.xml", archive.read(entry))
            continue
        # Ledger-shaped names are expected only within the generated example.
        name = "example.txt" if rel.parts[0] == "demo" else rel.as_posix()
        _check_asset(name, path.read_bytes())
    return []


DEMO_MONTH = "2026-07"
DEMO_ASSETS = [
    {"channel": "wechat", "n": 1, "label": "微信 1"},
    {"channel": "wechat", "n": 2},
    {"channel": "alipay_cn", "n": 1},
    {"channel": "boc", "n": 1},
    {"channel": "hsbc", "n": 1, "tail": "1234"},
    {"channel": "alipayhk", "n": 1},
    {"channel": "ibkr", "n": 1},
    {"channel": "kraken", "n": 1},
]
DEMO_PAYLOAD = {
    "assets": DEMO_ASSETS,
    "policy": {"capitalize_min": 800, "default_life_years": 3,
               "crypto_measurement": "fair_value",
               "fixed_assets_method": "straight_line",
               "fixed_assets_treatment": "capitalize"},
    "opening_assets": [
        {"name": "MacBook Pro", "cost": 14999, "bought": "2025-10",
         "life_years": 3, "method": "straight_line", "residual_pct": 10},
    ],
}


def _require_demo_settled(root):
    from core.adapters.apply_recovery import require_settled
    from core.adapters.run_records import lock_path
    from core.contracts.errors import ApplyRecoveryError, CorrectionError, InitializationError
    from core.correction_guard import require_settled_publication

    if root.is_symlink() or lock_path(root).exists() or any((root / "archives").glob("*/v*.part")):
        raise BuildError("演示账本仍有未完成操作")
    try:
        require_settled(root)
        require_settled_publication(root)
    except (ApplyRecoveryError, CorrectionError, InitializationError) as exc:
        raise BuildError(f"演示账本仍有未完成操作：{exc}") from exc


def _copy_demo_template(workspace, destination):
    from core.contracts.operation_paths import APPLY_EPOCH, APPLY_HISTORY, PUBLICATION_EPOCH

    excluded = {Path(path) for path in (APPLY_EPOCH, APPLY_HISTORY, PUBLICATION_EPOCH)}
    _require_demo_settled(workspace)

    def ignore(directory, names):
        current = Path(directory).relative_to(workspace)
        return [name for name in names if current / name in excluded]

    shutil.copytree(workspace, destination, ignore=ignore)


def _seed_demo_holding_intent(workspace):
    """The packaged example investor intends to keep both sample investments."""
    from core.adapters.report_inputs import save_reporting_facts
    from core.demo import DEMO_UNIT_COST
    from core.domain.reporting_basis import validated

    assets = {item["channel"] for item in DEMO_ASSETS}
    liquidity = []
    for channel, positions in DEMO_UNIT_COST.items():
        if channel in assets:
            for account, (_, adjustment) in positions.items():
                for target in (account, adjustment):
                    liquidity.append(dict(account=target, valid_from=DEMO_MONTH + "-01",
                                          classification="noncurrent", evidence_kind="user_holding_intent",
                                          source="演示账设定：该示例持仓计划长期持有。"))
    save_reporting_facts(workspace, validated(dict(version=1, liquidity=liquidity)))


def build_demo_workspace(app):
    """Build in a new isolated process using only the package's own modules."""
    if (app / "demo").exists() or (app / "demo").is_symlink():
        raise BuildError("expected a fresh demo destination")
    sys.path[:0] = [str(app), str(app / "scripts"), str(app / "vendor/china_bean_importers")]
    # The isolated probe has no ledger yet. Fall back to the generic policy template.
    os.environ.pop("LEDGER_ROOT", None)
    from core import demo as demo_mod
    from core.composition.ledger_queries import queries
    from core import month_state, queue_api
    from core.contracts.source_job import PORTABLE_DEMO_ROOT_ENV

    demo_root = app / "demo"

    scratch_home = Path(tempfile.mkdtemp(prefix="ledger-demo-build-"))
    workspace = scratch_home / "demo"
    old_home = os.environ.get("LEDGER_DATA_HOME")
    os.environ["LEDGER_DATA_HOME"] = str(scratch_home)
    try:
        r = demo_mod.provision(scratch_home, DEMO_PAYLOAD,
                               policy_template=app / "config" / "policy-template.yaml",
                               portable_sources=True, queries=queries)
        if r["stage"] != "extract":
            raise BuildError(f"演示账本 provision 未到 extract 阶段：{r}")

        doc = queue_api.read_queue(workspace, DEMO_MONTH, queries=queries)
        decisions = {}
        for g in doc["groups"]:
            if g["resolved"]:
                continue
            decisions[g["id"]] = ({"durable": True}
                                  if g["reason"] == "durable-confirm"
                                  else {"confirmed": True})
        if decisions:
            queue_api.patch_decisions(workspace, DEMO_MONTH, doc["rev"],
                                      decisions, queries=queries)

        st = month_state.month_state(workspace, DEMO_MONTH, queries=queries)
        if st["counts"]["unresolved"]:
            raise BuildError(f"演示账本仍有未决项，无法结账：{st['counts']}")

        _seed_demo_holding_intent(workspace)
        env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", LEDGER_ROOT=str(workspace))
        env[PORTABLE_DEMO_ROOT_ENV] = str(workspace.resolve())
        r2 = subprocess.run(
            [sys.executable, "-B", str(app / "scripts" / "close_month.py"),
             DEMO_MONTH, "all"],
            cwd=str(app), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=600)
        if r2.returncode != 0:
            tail = "\n".join(((r2.stdout or "") + "\n" + (r2.stderr or ""))
                             .strip().splitlines()[-30:])
            raise BuildError(f"演示账本结账未通过，退出码 {r2.returncode}：\n{tail}")
        if not month_state.is_closed(workspace, DEMO_MONTH):
            raise BuildError("演示账本尚无正式归档，无法复制模板")
        if (workspace / "config" / "secrets").exists():
            raise BuildError("演示账本里出现了 config/secrets/")
        _copy_demo_template(workspace, demo_root)
    finally:
        if old_home is None:
            os.environ.pop("LEDGER_DATA_HOME", None)
        else:
            os.environ["LEDGER_DATA_HOME"] = old_home
        shutil.rmtree(scratch_home, ignore_errors=True)
