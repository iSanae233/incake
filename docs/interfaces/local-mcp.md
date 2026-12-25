# incake MCP for Apple Silicon

[English](#english)

## 安装

如果正式版应用的 `Contents/Resources` 中有 `incake-版本号-mcp-macos-arm64.zip`，可直接解压这份随应用签名的配套包，按下文第 2 步安装。仅安装桌面应用不会启用 MCP。开发版不支持绑定正式版入口。

1. 如果应用未内置配套包，在 [incake 发行页](https://github.com/leslieeeth/incake/releases) 下载**同一版本**的 Mac 应用和可选 MCP 包。核对两个 ZIP 的 SHA-256。主程序不会自动开放 AI 访问。
2. 将应用安装到 `/Applications/incake.app`，打开应用完成建账或使用已有主账本，再退出应用。解压 MCP 包，在终端进入 LedgerMCP 文件夹，运行下方命令。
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

**升级与回退**　断开客户端并退出应用，备份数据，原位替换应用。即使 SDK 版本没变，也要从同版本的 MCP 包重新运行上面的安装和检查命令。确认 `version` 和 `launcher` 都是目标版本后再重连。不要复制旧 server 文件。回退时同时恢复匹配的应用、MCP 和数据备份。停止使用可在客户端移除连接，例如运行 codex mcp remove ledger-local。

## English

If the release app contains `Contents/Resources/incake-<version>-mcp-macos-arm64.zip`, extract that ZIP to install MCP offline. Installing the desktop app alone does not enable MCP. The installer requires a release app.

Otherwise, download the Apple Silicon app and optional MCP package from the same [release](https://github.com/leslieeeth/incake/releases). Verify both checksums. Open incake once to set up the main ledger, quit, then run the two installation commands above from the extracted LedgerMCP folder. Use the actual path of your app. The installer is offline and uses the embedded Python runtime.

Register the stdio command shown above in your client only if you want to enable access. The default, read, is read-only. The daily and monthly modes add operations and require separate authorization. Review entries before confirming. The connection stays on the registered main ledger even when the desktop changes ledgers. A remote model may receive tool results. Do not share credentials.

Before updating, disconnect clients, quit the app and back up your data. Replace the app at the same path. Run the install and check commands above from the matching MCP package even if the SDK version is unchanged. Reconnect only after both `version` and `launcher` show the expected version. Never copy an old server into the app. To roll back, restore the matching app, companion and data backup. Remove the server from the client to revoke access.

The companion contains the installer source and Python SDK dependencies. See LICENSE, sdk/SDK-NOTICES.txt and sdk/NATIVE-NOTICES.txt for licensing and corresponding sources. The app’s source is distributed with the same release. The macOS build is ad hoc signed and has not been notarized by Apple.
