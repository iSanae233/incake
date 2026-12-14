"""Run Ledger's local MCP over standard input/output; no GUI or HTTP listener."""
from pathlib import Path
import argparse
import asyncio
import json
import os
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--installation", type=Path, help="installed Mac app Resources/installation.json")
    selection.add_argument("--data-home", type=Path, help="registered data directory (requires --root)")
    parser.add_argument("--root", type=Path, help="expected physical path for the selected ledger")
    parser.add_argument("--ledger", default="main")
    parser.add_argument("--access", choices=("read", "daily", "monthly"), default="read")
    parser.add_argument("--sdk-dir", type=Path, help="privately installed MCP SDK dependencies")
    args = parser.parse_args(argv)
    manifest = installed_version = None
    if args.installation:
        if args.data_home or args.root or args.ledger != "main":
            parser.error("安装绑定只接受该应用安装时登记的主账本")
        manifest = args.installation.resolve(strict=True)
        installed = json.loads(manifest.read_text(encoding="utf-8"))
        data_home = Path(installed["data_home"]).expanduser()
        installed_version = installed["version"]
        root = data_home / "ledgers" / "main"
        code = manifest.parent / "app"
    else:
        if not args.data_home.is_absolute() or not args.root or not args.root.is_absolute():
            parser.error("--data-home 和 --root 需为已登记账本的绝对路径")
        data_home, root = args.data_home, args.root
        code = Path(__file__).resolve().parents[1]
    if not data_home.is_absolute() or not (code / "scripts" / "api_ops.py").is_file():
        parser.error("本机 Ledger 安装绑定不完整")
    # No inherited public-demo mode or development overrides select a different book.
    for key in ("LEDGER_PUBLIC_DEMO", "LEDGER_TRUSTED_HOSTS"):
        os.environ.pop(key, None)
    os.environ.update(LEDGER_DATA_HOME=str(data_home), LEDGER_ROOT=str(root), PYTHONDONTWRITEBYTECODE="1")
    if args.sdk_dir:
        sys.path.insert(0, str(args.sdk_dir.resolve(strict=True)))
    # Import the adapter from its own release and the finance code from the
    # selected Ledger installation. The independent Mac installer uses both.
    adapter = str(Path(__file__).resolve().parent)
    sys.path[:0] = [adapter, str(code), str(code / "scripts")]
    from mcp_backend import BookBinding
    from mcp_tools_server import serve
    binding = BookBinding(data_home, args.ledger, root.resolve(), manifest, installed_version)
    asyncio.run(serve(binding, code, args.access))


if __name__ == "__main__":
    main()
