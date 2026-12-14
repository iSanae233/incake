"""Expose explicitly selected Ledger operations via the standard MCP SDK."""
import json

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from core.contracts.errors import CorrectionError
from mcp_backend import LedgerToolError, LocalLedger
import mcp_cash_activity
import mcp_cash_comparison
import mcp_journal
import mcp_daily
import mcp_month
import mcp_reports


async def serve(binding, code_root, access):
    groups = {"read": {"read"}, "daily": {"read", "daily"}, "monthly": {"read", "daily", "monthly"}}
    tools = {}
    catalog = (*mcp_reports.TOOLS, *mcp_daily.TOOLS, *mcp_month.TOOLS,
               *mcp_cash_activity.TOOLS, *mcp_journal.TOOLS, *mcp_cash_comparison.TOOLS)
    for name, description, schema, mode, handler in catalog:
        if mode in groups[access]:
            if name in tools:
                raise RuntimeError("Duplicate Ledger tool " + name)
            tools[name] = (types.Tool(name=name, description=description, inputSchema=schema,
                annotations=types.ToolAnnotations(readOnlyHint=mode == "read", openWorldHint=False)), handler)
    server = Server("ledger-local", version="1.1.0")
    api = None

    @server.list_tools()
    async def list_tools():
        return [item for item, _ in tools.values()]

    @server.call_tool()
    async def call_tool(name, arguments):
        nonlocal api
        if name not in tools:
            raise ValueError("此连接没有该工具的权限。")
        try:
            if api is None:
                api = LocalLedger(binding, code_root)
            api.main_root(None)
            value = tools[name][1](api, **arguments)
            # Keep the text fallback for clients that predate structured content.
            return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(value, ensure_ascii=False))],
                                        structuredContent=value if isinstance(value, dict) else None)
        except (LedgerToolError, CorrectionError, ValueError) as exc:
            error = {"message": str(exc), "code": getattr(exc, "code", "invalid_argument")}
            return types.CallToolResult(isError=True, content=[types.TextContent(type="text", text=json.dumps(error, ensure_ascii=False))])
        except Exception:
            return types.CallToolResult(isError=True, content=[types.TextContent(type="text", text="Ledger 暂时无法完成本次操作，请在本机核实状态。")])

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())
