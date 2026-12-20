# 在 Mac 上安装 incake

Beta 4.2 修订包 r1 沿用应用版本号。请按完整文件名和修订校验表核对，保留旧版备份。
Beta 4.2 revision r1 keeps the same app version. Check the full file name and revision checksums and retain a backup of the earlier build.

[English](#english)　[返回首页](../README.md)

仅支持 Apple 芯片 Mac。在苹果菜单的「关于本机」查看芯片型号。

1. 在[发布页](https://github.com/leslieeeth/incake/releases/tag/v0.1.0-beta.4.2)下载 `incake-0.1.0-beta.4.2-r1-macos-arm64.zip` 和 `incake-0.1.0-beta.4.2-r1-SHA256SUMS`。
2. 在下载目录运行下方命令，将结果与清单中的同名文件核对。摘要不一致时请勿打开。
3. 解压，将 `incake.app` 移到系统「应用程序」文件夹（`/Applications/incake.app`）。升级前先退出应用、备份账本并保留旧版 ZIP，在原位置替换应用。请将账本存放在应用包之外。

~~~sh
shasum -a 256 incake-0.1.0-beta.4.2-r1-macos-arm64.zip
~~~

若后续版本提供 DMG，可用它代替应用 ZIP。先用 `shasum -a 256` 核对 DMG 与该版本校验清单中的同名记录，再打开磁盘映像，将 `incake.app` 拖入“应用程序”，推出磁盘映像。Beta 4.2 r1 仅提供 ZIP。

本版只有本地临时签名，没有 Developer ID 签名，未经 Apple 公证。若 macOS 无法验证开发者，请先确认来源并参阅 [Apple 的说明](https://support.apple.com/zh-cn/102445)。若提示文件有害或损坏，请停止安装。

账本目录为 `~/Library/Application Support/incake`。首次运行不会自动迁移其他版本的账本。升级前退出应用，备份整个目录。回退时保留新版数据，使用旧版程序和与之配套的备份。

已启用 MCP 的用户升级后，请先[安装与主程序同版本的 MCP 包并检查连接](interfaces/local-mcp.md)，再重连客户端。

## English

1. On an Apple Silicon Mac, download `incake-0.1.0-beta.4.2-r1-macos-arm64.zip` and `incake-0.1.0-beta.4.2-r1-SHA256SUMS` from the [release page](https://github.com/leslieeeth/incake/releases/tag/v0.1.0-beta.4.2).
2. Run the command above in the download folder. Check the digest against the entry for the Mac ZIP. Stop if they differ.
3. Unzip and move the app to `/Applications/incake.app`. Before upgrading, quit incake, back up your books and keep the previous ZIP. Replace the app in place. Keep your books outside the app bundle.

If a future release offers a DMG, you can use it instead of the app ZIP. Run `shasum -a 256` on the DMG and compare it with the matching entry in that release’s checksum list. Open the image, drag `incake.app` to Applications, then eject the image. Beta 4.2 r1 provides only the ZIP.

This build has an ad hoc signature only. It has no Developer ID signature or Apple notarization. If macOS cannot verify the developer, confirm the source and read [Apple’s guidance](https://support.apple.com/en-us/102445). Stop if macOS reports damage or malware.

Books are stored in `~/Library/Application Support/incake`. Other versions’ books are not migrated automatically. Quit before backing up the entire folder. To roll back, keep the newer data separate and restore the previous app with its matching backup.

If you use MCP, [install and check the companion for the same app version](interfaces/local-mcp.md#english) before reconnecting your client after an upgrade.
