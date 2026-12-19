"""Exercise an incake Mac app and MCP SDK over stdio with only a disposable demo.

Run with --app PATH_TO_INCAKE_APP --sdk-dir PATH_TO_SDK. Optionally add
--entry PATH_TO_LAUNCHER for the same app's installed, HOME-aware launcher.
No client registration, desktop launch or financial writes are needed.
"""
import argparse
import asyncio
import calendar
from decimal import Decimal
import json
from pathlib import Path
import re
import shutil
import tempfile


PROTOCOL = "2025-11-25"
RUNTIME = "runtime/bin/python3.12"
READ = {
    "list_report_versions", "get_report", "get_report_notes", "get_report_detail",
    "get_cash_summary", "get_cash_breakdown", "get_journal", "compare_cash_months",
    "ledger_find_transactions", "ledger_entry_options", "ledger_entry_status",
    "month_workflow", "month_review_items", "voucher_category_options", "month_correction_status",
}
DAILY = {"ledger_set_voucher_note", "ledger_prepare_entry", "ledger_confirm_entry"}
MONTHLY = {"draft_month_category", "draft_voucher_category", "draft_month_reissue", "preview_month_correction"}
SCOPES = {"read": READ, "daily": READ | DAILY, "monthly": READ | DAILY | MONTHLY}
BOOK = "MCP compatibility demo"


class ProbeError(ValueError):
    """A diagnostic safe to include in a release report."""


def require(condition, message):
    if not condition:
        raise ProbeError(message)


def stage(app, home):
    # Keep symlinks intact for the runtime, but never dereference an external
    # bundle link, especially when replacing the staged installation manifest.
    bundle = home / "incake.app"
    shutil.copytree(app, bundle, symlinks=True)
    for link in bundle.rglob("*"):
        if link.is_symlink():
            require(bundle in link.resolve().parents, "External link in staged app")
    resources = bundle / "Contents" / "Resources"
    manifest = resources / "installation.json"
    config = json.loads(manifest.read_text(encoding="utf-8"))
    # A bound desktop omits the standalone runtime field.
    require(config.get("runtime", RUNTIME) == RUNTIME and (resources / RUNTIME).is_file()
            and isinstance(config.get("version"), str) and config["version"],
            "Unexpected app runtime or version")
    # Accept only a home-relative installation. Never follow a supplied
    # absolute registry path, even inside the disposable copy.
    relative = Path(config["data_home"])
    require(relative.parts[:1] == ("~",) and ".." not in relative.parts and len(relative.parts) > 1,
            "Expected a home-relative data location")
    data = home.joinpath(*relative.parts[1:])
    root = data / "ledgers" / "main"
    shutil.copytree(resources / "app" / "demo", root)
    registry = {"version": 1, "main": "main", "ledgers": [
        {"id": "main", "name": BOOK, "root": str(root)}]}
    (data / "registry.yaml").write_text(json.dumps(registry), encoding="utf-8")
    months = sorted(p.name for p in (root / "archives").iterdir()
                    if p.is_dir() and re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", p.name))
    require(months, "Bundled demo has no issued month")
    return manifest, config, months[-1]


async def probe(manifest, config, month, sdk, access, home, entry=None):
    res = manifest.parent
    original = manifest.read_bytes()
    env = {"HOME": str(home), "TMPDIR": str(home), "CFFIXED_USER_HOME": str(home),
           "PATH": "/usr/bin:/bin", "LEDGER_CORRECTION_OFFLINE": "1"}
    command = [str(entry)] if entry else [
        str(res / RUNTIME), "-I", "-B", "-X", "utf8",
        str(res / "app/scripts/ledger_mcp.py"), "--installation", str(manifest),
        "--sdk-dir", str(sdk),
    ]
    proc = await asyncio.create_subprocess_exec(
        *command, "--access", access, env=env, cwd=home,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, limit=2**20,
    )

    async def rpc(method, params, seq=None):
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if seq is not None:
            message["id"] = seq
        proc.stdin.write((json.dumps(message) + "\n").encode())
        await proc.stdin.drain()
        if seq is None:
            return
        line = await asyncio.wait_for(proc.stdout.readline(), timeout=30)
        require(line, f"{access} closed before replying to {method}")
        reply = json.loads(line)
        require(reply.get("jsonrpc") == "2.0" and reply.get("id") == seq and "result" in reply,
                f"{access} invalid response to {method}")
        return reply["result"]

    def read(result):
        require(not result.get("isError") and result.get("structuredContent", {}).get("book") == BOOK,
                f"{access} could not read the isolated demo")
        return result["structuredContent"]

    try:
        init = await rpc("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                         "clientInfo": {"name": "incake-pair-check", "version": "1"}}, 1)
        require(init.get("protocolVersion") == PROTOCOL and "tools" in init["capabilities"]
                and init["serverInfo"]["name"] == "ledger-local", f"{access} handshake failed")
        await rpc("notifications/initialized", {})
        menu = await rpc("tools/list", {}, 2)
        tools = menu["tools"]
        require(not menu.get("nextCursor") and len(tools) == len(SCOPES[access])
                and {t["name"] for t in tools} == SCOPES[access], f"{access} tool set mismatch")
        for tool in tools:
            require(tool["annotations"]["readOnlyHint"] is (tool["name"] in READ)
                    and tool["inputSchema"]["type"] == "object", f"{access} tool schema mismatch")
        query = {"name": "list_report_versions", "arguments": {"month": month}}
        periods = read(await rpc("tools/call", query, 3))["periods"]
        require(len(periods) == 1 and periods[0]["month"] == month and periods[0]["formal"]
                and periods[0]["formal"] in [v["archive"] for v in periods[0]["versions"]],
                f"{access} could not resolve the formal report")
        last = calendar.monthrange(*map(int, month.split("-")))[1]
        dates = {"date_from": month + "-01", "date_to": f"{month}-{last}"}
        cash = read(await rpc("tools/call", {"name": "get_cash_summary", "arguments": dates}, 4))
        require(cash["basis"] == "actual_cash" and cash["period"]["has_activity"]
                and cash["period"]["from"] == dates["date_from"] and cash["period"]["to"] == dates["date_to"]
                and Decimal(str(cash["income"])) - Decimal(str(cash["expense"])) == Decimal(str(cash["surplus"])),
                f"{access} cash summary mismatch")

        result = {"access": access, "tools": len(tools), "server_version": init["serverInfo"]["version"],
                  "formal": periods[0]["formal"], "cash_summary": "ok"}
        if entry:
            return result
        # Change only the version in the temporary copy while the same
        # process is alive. The identical business request must now fail.
        manifest.write_text(json.dumps(dict(config, version=config["version"] + "-probe")), encoding="utf-8")
        changed = await rpc("tools/call", query, 5)
        require(changed.get("isError") is True and not changed.get("structuredContent")
                and json.loads(changed["content"][0]["text"])["code"] == "installation_changed",
                f"{access} stale connection did not reject the request")
        return dict(result, stale_connection="installation_changed")
    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
        if not entry:
            manifest.write_bytes(original)


async def verify(app, sdk, entry=None):
    require(app.suffix == ".app" and (app / "Contents/Resources/installation.json").is_file(),
            "Expected an incake application bundle")
    require((sdk / "mcp").is_dir(), "MCP SDK not found")
    with tempfile.TemporaryDirectory(prefix="incake-mcp-pair-") as tmp:
        home = Path(tmp).resolve()
        manifest, config, month = stage(app, home)
        results = [await probe(manifest, config, month, sdk, access, home) for access in SCOPES]
        report = {"ok": True, "app_version": config["version"], "protocol": PROTOCOL,
                  "demo_month": month, "checks": results}
        if entry:
            require(entry.is_file(), "Launcher not found")
            # The installed entry resolves the live manifest itself. Recheck
            # the binding before launch and never write to the source bundle.
            source = app / "Contents/Resources/installation.json"
            report["entry_checks"] = []
            for access in SCOPES:
                require(source.read_bytes() == manifest.read_bytes(), "Installation changed during verification")
                check = await probe(manifest, config, month, sdk, access, home, entry)
                report["entry_checks"].append(check)
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", required=True, type=Path)
    parser.add_argument("--sdk-dir", required=True, type=Path)
    parser.add_argument("--entry", type=Path, help="Also check this app's installed MCP launcher")
    args = parser.parse_args()
    try:
        report = asyncio.run(verify(args.app.resolve(strict=True), args.sdk_dir.resolve(strict=True),
                                    args.entry.resolve(strict=True) if args.entry else None))
    except (OSError, asyncio.TimeoutError, KeyError, IndexError, TypeError, ValueError, ArithmeticError) as exc:
        # Do not emit local paths, ledger contents or SDK diagnostic output.
        reason = str(exc) if isinstance(exc, ProbeError) else type(exc).__name__
        print(json.dumps({"ok": False, "error": reason}))
        return 1
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
