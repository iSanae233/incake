# incake

把银行、钱包和投资账户的账单整理成复式账簿。每月逐户核对余额，再出报表。

Local double-entry bookkeeping for personal finances. Import statements, reconcile balances and close the month.

[下载 Mac 测试版 · Download](https://github.com/leslieeeth/incake/releases/tag/v0.1.0-beta.2) · [English](#english) · [官网](https://incake.app/) · [社区适配器](https://github.com/leslieeeth/incake-connectors)

## Mac 安装

首版 **0.1.0-beta.2** 支持 Apple 芯片 Mac。尚未提供 Intel Mac 或 Windows 安装包。应用内置运行环境，无需自行安装 Python 或 Node。

1. 从上方发布页下载 `incake-0.1.0-beta.2-macos-arm64.zip` 和 `SHA256SUMS`。在下载目录运行下方命令，将输出与校验文件中同名文件的摘要逐字比对。
2. 一致后解压，将 `incake.app` 移入「应用程序」再打开。已有同名应用时请先保留旧版及其数据备份。
3. 本版仅有本地临时签名，没有 Apple Developer ID 签名，也未经 Apple 公证。若 macOS 无法验证开发者，请先核实下载来源和文件。确认可信后，可按 [Apple 官方说明](https://support.apple.com/zh-cn/102445) 在「系统设置 → 隐私与安全性」中选择「仍要打开」。若提示文件损坏、有害或摘要不符，请停止安装。

~~~sh
shasum -a 256 incake-0.1.0-beta.2-macos-arm64.zip
~~~

首次启动会请你确认创建独立账本。数据保存在 `~/Library/Application Support/incake`，不会自动导入其他版本的账本。测试版请先试用演示账本。升级前先退出应用，完整备份数据目录。回退时保留新版数据，恢复原版本及其配套备份，勿让旧程序直接写入升级后的账本。

## 第一次记账

- **先建账户。** 创建账本时添加账户，已有账本从「账户 → 添加账户」进入。找不到机构时，选择「添加其他银行或机构」。
- **记录收支。** 没有适配器也能手记。批量补记从「收支 → 批量补记 → 下载标准表」开始。每份表只填一个账户、一个币种、一个月份，最多 100 行。
- **月末核对。** 逐个账户确认实际余额。格式变化时可当月手动核对。已结月份补记会生成更正草稿，确认影响后再重出。

账本保存在本机。使用在线账户、行情或汇率功能时，应用会请求相应服务。反馈问题请只用虚构样例，勿上传账单、账本、个人规则或凭据。见[隐私与反馈](SECURITY.md)。

## 社区账单格式

在「账户 → 账单格式」检查更新或导入已签名的离线目录。首批支持存款和信用卡的 CSV。目录上线前只能使用内置来源、手动记账或标准表。展开已有存款或信用卡账户，点「查找账单格式」，在本机试读 CSV 后确认首期。安装不会自动关联其他账户。更新仅对选定账户和月份生效。没有适配格式时可继续手动记录。

## English

[Download the Apple Silicon beta](https://github.com/leslieeeth/incake/releases/tag/v0.1.0-beta.2). Choose `incake-0.1.0-beta.2-macos-arm64.zip` and compare its SHA-256 with the matching line in `SHA256SUMS` using the command above. Extract the app and move it to Applications before opening. No separate Python or Node installation is needed.

This build has an ad hoc signature only. It has no Apple Developer ID signature or Apple notarization. If macOS cannot verify the developer, check the source and checksum before following [Apple’s instructions](https://support.apple.com/en-us/102445). Stop if the checksum differs or macOS reports damage or malware.

Try the demo first. Books stay in `~/Library/Application Support/incake`. Existing books are not migrated automatically. Quit and back up the full data folder before upgrading. Keep newer data separate when restoring the matching pre-upgrade backup and previous app.

Register accounts before closing a month. If an institution is missing, add it manually. Use **Cash activity → Add from CSV → Download template** for one account, currency and month at a time. Check each closing balance. An entry for an issued month starts a correction draft.

Connected accounts, quotes and exchange rates contact external services when used. Only share invented data in [bug reports](SECURITY.md).

## Community

Use **Accounts → Statement formats** to check for updates or import a signed offline directory. The first formats support deposit and credit card CSV files. Until a catalog is available, use built-in readers, manual entry or the standard CSV template. Choose an existing account and preview a local CSV before linking. Only the chosen account changes. New format versions apply from a selected month. Search runs locally. Refresh and download requests contact the format repository and do not upload your statement.

[incake-connectors](https://github.com/leslieeeth/incake-connectors) accepts synthetic fixtures and format definitions. Embedded demo formats are developer examples. Built-in readers are separate. To contribute, see the [format guide](incake_connectors/GUIDE.md). Never send real statements.

## License

Copyright © 2026 leslieeeth. Original incake application code is licensed under [AGPL-3.0-only](LICENSE). The [connectors](incake_connectors/LICENSE) remain under MIT. See [third-party notices](THIRD_PARTY_NOTICES.txt), [license details](NOTICE.md) and [brand guidance](BRANDING.md). The matching source archive is available alongside the Mac app on the same release page.

## Build from source

Use a new working copy with Python 3.12, uv, Node 24.18.1 or newer and macOS
developer tools. Run in a disposable environment without personal data.
Use the stripped arm64 CPython 3.12.16 archive from the 20261026 release
listed in packaging/notice_sources/SOURCE-LOCATIONS.txt. Verify its SHA-256
before extracting. Set ARCHIVE to its absolute file path. The commands use bash.

~~~sh
set -eu
work=$(mktemp -d)
mkdir "$work/python"
echo "353d5f1b4fd2715e7053f12f068435d5bbad16b91e057006b5d01e0925709a7e  $ARCHIVE" | shasum -a 256 -c -
tar -xf "$ARCHIVE" --strip-components 1 -C "$work/python"
(cd web && npm ci --ignore-scripts && npm run build)
uv venv --python 3.12 "$work/env"
py="$work/env/bin/python"
uv pip install --python "$py" --only-binary :all: PyYAML==6.0.3
uv build --python "$py" --wheel --out-dir "$work/wheel" vendor/china_bean_importers
uv pip install --python "$py" --link-mode copy --target "$work/site" --only-binary :all: --no-binary proxy-tools --python-platform aarch64-apple-darwin --python-version 3.12 -r packaging/runtime.txt "$work/wheel/"*.whl
"$py" -IB packaging/mac_release.py stage "$work/site" "$work/selected"
"$py" -B packaging/_macos_runtime.py --python-prefix "$work/python" --site-packages "$work/selected" --output "$work/runtime" --check-native
"$py" -IB tools/check_distribution_deps.py --root . --site-packages "$work/runtime/lib/python3.12/site-packages"
"$py" -B packaging/mac_release.py build "$work/runtime" "$work/incake.app" 0.1.0-beta.2
~~~

The source inventory pins application inputs before building. Recreate the
inventory for intentionally modified code. The default build uses ad hoc signing and a separate incake Development folder.
The distributed build adds `--release` to the last command to select the release data directory.
The original app, source tree and runtime are separate from the user data
directory. Keep the exact pre-upgrade backup and newer data separately.
Recover the complete old snapshot to its original location before reverting.
Never point the previous application at a partially processed batch.

## Synthetic checks

In a separate clean source copy, set up a Python 3.12 environment and run
these commands. The production runtime uses the spreadsheet fallback directly.
Pandas is used only in the test environment for comparisons.

~~~sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements-test.txt ./vendor/china_bean_importers pandas==2.3.3
.venv/bin/python -B -m tests.fixtures.build_pdfs
.venv/bin/python -B -m pytest -q tests
~~~
