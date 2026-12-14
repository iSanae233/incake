# <img src="../web/src/assets/incake-mark.svg" width="38" alt=""> incake

**One ledger for your bank accounts, wallets and investments on Mac.**

incake is an open-source, local-first double-entry bookkeeping app. Import statements, reconcile each account and see how your spending and investment returns changed your net worth.

[**Download for Mac**](https://github.com/leslieeeth/incake/releases/download/v0.1.0-beta.3/incake-0.1.0-beta.3-macos-arm64.zip)　[Installation](install.md#english)　[Website](https://incake.app/)　[中文](../README.md)

Apple Silicon　0.1.0-beta.3

## How much did you spend?

Suppose you move $5,000 to your brokerage account and buy shares. Here’s how the month adds up.

| Activity | Net everyday cash flow | Change in net worth |
| --- | ---: | ---: |
| Transfer $5,000 from your bank to your brokerage | $0 | $0 |
| Buy $5,000 in shares and pay a $5 fee | −$5 | −$5 |
| Shares rise to $5,300 at month-end | $0 | +$300 |
| Pay $80 for dinner from your wallet | −$80 | −$80 |
| **Total** | **−$85** | **+$215** |

Open **Cash activity** for payments and receipts, or **Investments** for holdings and returns. After closing the month, trace amounts on your balance sheet, income statement and cash flow statement back to journal entries.

## Your first month

1. **Create a ledger.** Choose CNY, HKD, USD or EUR for reporting. Each account keeps its original currency. To explore first, choose **Try the demo ledger**.
2. **Import statements.** Open **Month-end close** or [add transactions from CSV](statements.md#english). Select **Accounts → Statement formats → Check for updates** to download the community catalog. Search runs locally.
3. **Reconcile balances.** Review entries and close the month. If you find a missing payment later, preview its effect on subsequent months before reissuing reports.

Your books and statements stay on your Mac. [Data and privacy](../SECURITY.md)

## Contribute

[Add a statement format](https://github.com/leslieeeth/incake-connectors)　[Report an issue](https://github.com/leslieeeth/incake/issues)　[Build from source](build.md)

[AGPL-3.0-only](../LICENSE)　[MIT connectors](../incake_connectors/LICENSE)　[Third-party notices](../THIRD_PARTY_NOTICES.txt)　[Branding](../BRANDING.md)
