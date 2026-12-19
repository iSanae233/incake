# incake MCP for Apple Silicon

[English](#english)

## 安装

1. 在 [incake 发行页](https://github.com/leslieeeth/incake/releases) 下载**同一版本**的 Mac 应用和可选 MCP 包。核对两个 ZIP 的 SHA-256。主程序不会自动开放 AI 访问。
2. 安装 incake.app，先打开应用完成建账或使用已有主账本，再退出应用。解压 MCP 包，在终端进入 LedgerMCP 文件夹，运行下方命令。个人应用目录下的安装请把路径改为 "$HOME/Applications/incake.app"。
3. 安装器会检查应用签名、版本及 SDK。只安装到当前用户目录，不会写账、读取应用密码或修改 AI 客户端配置。

~~~sh
/bin/sh install.sh "/Applications/incake.app"
"$HOME/Library/Application Support/LedgerMCP/ledger-mcp" --check
~~~

如使用 Codex，可按需登记一次只读连接。其他客户端使用同一个 stdio 命令的绝对路径。不要把尖括号、引号或文件名后的参数写进可执行文件路径。

~~~sh
codex mcp add ledger-local -- "$HOME/Library/Application Support/LedgerMCP/ledger-mcp" --access read
~~~

默认 read 为只读。daily 可准备日常记账和备注操作，monthly 还可处理月度草稿与预览。写入仍须核对目标并按提示确认。MCP 只绑定主账本，不跟随桌面切换到其他账本。使用远程模型时，工具结果可能离开本机。不要向模型提供应用密码或密钥。

**升级与回退**　保留应用安装位置。退出客户端连接和应用，备份数据，原位替换应用，再重新连接。新连接直接使用该应用的解释器、接口和财务引擎。旧连接提示版本变化时请重新连接。SDK 或接口不兼容时，安装对应版本的 MCP 包再试。不要复制旧 server 文件。回退应同时恢复匹配的应用、MCP 和数据备份。停止使用可在客户端移除连接，例如运行 codex mcp remove ledger-local。

## English

Download the Apple Silicon app and optional MCP package from the same [release](https://github.com/leslieeeth/incake/releases). Verify both checksums. Open incake once to set up the main ledger, quit, then run the two installation commands above from the extracted LedgerMCP folder. Use the actual path of your app. The installer is offline and uses the embedded Python runtime.

Register the stdio command shown above in your client only if you want to enable access. The default, read, is read-only. The daily and monthly modes add operations and require separate authorization. Review entries before confirming. The connection stays on the registered main ledger even when the desktop changes ledgers. A remote model may receive tool results. Do not share credentials.

Before updating, back up the data, disconnect clients, and quit the app. Replace the app at the same path and reconnect. The launcher uses the installed app’s own server and engine. If the runtime or SDK contract changes, reinstall the matching companion. Never copy an old server into the app. To roll back, restore the matching app, companion and data backup. Remove the server from the client to revoke access.

The companion contains the installer source and Python SDK dependencies. See LICENSE, sdk/SDK-NOTICES.txt and sdk/NATIVE-NOTICES.txt for licensing and corresponding sources. The app’s source is distributed with the same release. The macOS build is ad hoc signed and has not been notarized by Apple.
