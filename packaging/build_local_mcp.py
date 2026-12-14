"""Build the offline Mac ARM64 MCP companion for an existing Ledger desktop."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy
import shutil
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]
MODULES = ("ledger_mcp", "mcp_backend", "mcp_tools_server", "mcp_job_owner", "mcp_reports", "mcp_daily", "mcp_month",
           "mcp_cash_activity", "mcp_cash_comparison", "mcp_journal")
SDK_VERSION = "1.30.0"

# Resolve build-only checks by path, including under python -I. Never put the
# supplied SDK on sys.path or require these helpers in the installed companion.
reject_legacy_files = runpy.run_path(str(ROOT / "packaging/public_files.py"))["reject_legacy_files"]
installed_findings = runpy.run_path(str(ROOT / "tools/check_distribution_deps.py"))["installed_findings"]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def copy_sdk(source, target):
    if source.is_symlink() or not source.is_dir():
        raise ValueError("MCP SDK 必须是独立的依赖目录。")
    info = source / f"mcp-{SDK_VERSION}.dist-info"
    if info.is_symlink() or not info.is_dir():
        raise ValueError("MCP SDK 与已验收版本不符。")
    reject_legacy_files(source)  # Also catches loose modules without metadata.
    findings = list(installed_findings(source))  # Requires METADATA for every dist-info.
    if findings:
        raise ValueError("MCP SDK 含禁止分发的依赖：\n" + "\n".join(findings))

    # Keep library code and upstream licensing; installed CLI shims contain build paths.
    skip = shutil.ignore_patterns("bin", ".lock", "__pycache__", "*.pyc")

    def ignore(directory, names):
        folder = Path(directory)
        ignored = skip(directory, names)
        if folder.name.endswith(".dist-info"):
            ignored.add("direct_url.json")
        for name in set(names) - ignored:
            path = folder / name
            if path.is_symlink():
                raise ValueError(f"MCP SDK 不可包含链接：{path.relative_to(source)}")
            # Only flat, unpacked distributions with standard metadata are audited.
            suffix = path.suffix.lower()
            if suffix in {".whl", ".egg"} or (suffix in {".dist-info", ".egg-info"}
                                              and (folder != source or path.suffix != suffix)):
                raise ValueError(f"MCP SDK 含未检查的分发包：{path.relative_to(source)}")
        return ignored

    shutil.copytree(source, target, ignore=ignore)


def build(output, sdk, version):
    if output.exists() or not re.fullmatch(r"[0-9]{8}-[0-9a-f]{8,40}", version):
        raise ValueError("使用新包名及日期-源码提交版本。")
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        bundle = Path(tmp) / "LedgerMCP"
        modules = bundle / "server"
        modules.mkdir(parents=True)
        for module in MODULES:
            shutil.copyfile(ROOT / "scripts" / (module + ".py"), modules / (module + ".py"))
        copy_sdk(sdk, bundle / "sdk")
        shutil.copyfile(ROOT / "packaging" / "install_local_mcp.py", bundle / "install.py")
        shutil.copyfile(ROOT / "docs" / "interfaces" / "local-mcp.md", bundle / "使用说明.md")
        files = {p.relative_to(bundle).as_posix(): digest(p) for p in sorted(bundle.rglob("*")) if p.is_file()}
        (bundle / "manifest.json").write_text(json.dumps({"version": version, "sha256": files},
                                              ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        with zipfile.ZipFile(output, "x", zipfile.ZIP_DEFLATED) as archive:
            for p in sorted(bundle.rglob("*")):
                if p.is_file():
                    archive.write(p, p.relative_to(bundle.parent))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk-dir", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    build(args.output.absolute(), args.sdk_dir, args.version)
