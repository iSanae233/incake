# incake

Local double-entry bookkeeping for personal finances. Import bank, wallet and investment statements, reconcile balances, then close the month and review your financial statements.

[Download the Mac beta](https://github.com/leslieeeth/incake/releases/tag/v0.1.0-beta.2) · [Installation](install.md#english) · [Website](https://incake.app/) · [中文](../README.md)

**0.1.0-beta.2** runs on Apple Silicon Macs. The app is not notarized by Apple. Choose the file ending in `macos-arm64.zip`. No separate Python or Node installation is required.

## Your first month

Select **Try the demo ledger** to explore with sample data.

1. Create a ledger, add your accounts and choose a starting month. You can hold foreign currencies. The reporting currency is CNY.
2. Import supported statements under **Month-end close** or choose **Cash activity → Add transaction**. Use **Add from CSV** for a batch.
3. Check each closing balance, confirm the entries and close the month. For a missed transaction in a closed month, review the affected reports before reissuing them.

If your bank is missing, choose **Add another bank or institution** and start manually. The community catalog is not live yet. Once a compatible format is available, [link it to your existing account](statements.md#english).

## Privacy and contributions

Books stay on your Mac. Connected accounts, prices, exchange rates and format updates use the network. Use invented examples in [issues](https://github.com/leslieeeth/incake/issues). Never attach personal statements, books or credentials. See [privacy and reporting](../SECURITY.md).

[Contribute a statement format](https://github.com/leslieeeth/incake-connectors) or [build and test the app](build.md).

The app uses [AGPL-3.0-only](../LICENSE) and the connectors use [MIT](../incake_connectors/LICENSE). See [third-party notices](../THIRD_PARTY_NOTICES.txt), [license details](../NOTICE.md) and [brand guidance](../BRANDING.md).
