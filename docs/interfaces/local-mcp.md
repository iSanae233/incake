# Local MCP · 本地 MCP

The Mac download does not install an MCP server. The optional source entry
point is `scripts/ledger_mcp.py`. Supply the Python MCP SDK separately
(`mcp==1.30.0`). Start with read-only access on an invented book.
The server uses standard input and output. Results passed to a remote model
may leave your device. Do not assume your normal desktop data is connected.

Mac 下载包不会自动安装或启用 MCP。源码入口为 `scripts/ledger_mcp.py`，
需另装 Python MCP SDK。使用独立的合成账本，先选只读权限。
向云端模型发送工具结果时，结果可能离开本机。

~~~sh
python scripts/ledger_mcp.py --help
~~~

Specify the registered data home, ledger ID and matching physical root.
The access default is `read`. Use `daily` or `monthly` only when you intend
to prepare changes. Verify the book, entries and period before confirmation.
