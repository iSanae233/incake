# <img src="../web/src/assets/incake-mark.svg" width="38" alt=""> incake

**Track cash, securities and crypto in one ledger.**

incake is an open-source personal finance app that runs on your Mac. Reconcile each account in its own currency, see your net worth in one currency and separate spending from investment returns and exchange rate changes.

[**Download for Mac**](https://github.com/leslieeeth/incake/releases/download/v0.1.0-beta.4.2/incake-0.1.0-beta.4.2-macos-arm64.zip)　[Installation](install.md#english)　[Import and preview](#imports)　[User guide](https://guide.incake.app/en)　[中文](../README.md)

Beta 4.2 requires Apple Silicon. This build has an ad hoc signature and has not been notarized by Apple.

![July overview in the demo ledger showing book net worth, daily valuations and cash activity](screenshots/overview-en.png)

## Why did my net worth grow by more than I saved in cash?

In the demo ledger, July’s net cash inflow was **CNY 4,664.25**. Book net worth rose by **CNY 11,581.69**. Open **Reports** for July. Employment income, fair value gains and currency gains total CNY 19,194.42. Subtract CNY 7,612.73 in expenses and you get the change in net worth shown above.

For example, transferring $3,800 to your brokerage account reduces your bank balance but leaves net worth unchanged. Pay $1,200 up front for an annual subscription and spread it over 12 months. You’ll see a $1,200 payment and a $100 expense in the first month. incake tracks both with double-entry bookkeeping and accrual accounting.

<details>
<summary>See holdings and investment returns</summary>

![Demo BTC and QQQM holdings with costs in their original currencies and market values in CNY](screenshots/investments-en.png)

</details>

<a id="imports"></a>

## Which statements can I import?

**Import 178 community CSV layouts after review**, including HSBC Singapore, Chase and N26 Germany. Dedicated readers also accept specific PDF statements such as HSBC One from Hong Kong.

### Import, review and post

Select a file or online source for each account under **Month-end close → Statements and sources**.

| Source | File or connection |
| --- | --- |
| Bank of China | Debit card transaction PDF requested through mobile banking |
| HSBC Hong Kong | HSBC One monthly PDF |
| ZA Bank | Consolidated monthly PDF for a bank account or the separate investment account monthly PDF |
| N26 | Italian-language EUR monthly PDF for a linked main account |
| Alipay, WeChat Pay, AlipayHK | Alipay transaction CSV, WeChat Pay XLSX or AlipayHK Transaction Record Certificate PDF |
| Wise | English statement CSV or the original Wise multi-currency ZIP. Keep the original filenames. You can also connect your account to sync activity |
| Interactive Brokers (IBKR), Kraken | Connect via IBKR Flex or Kraken to retrieve trades and holdings |

Wise transaction history CSVs provide additional funding details only. They cannot replace a statement.

### Community CSV files

For the first statement, open **Accounts → Statement formats → Community CSV formats**, [find your bank](https://github.com/leslieeeth/incake-connectors#directory) and preview a sample layout. Select the file and destination account. If several layouts can read the same file, check the dates, descriptions and signs before confirming the monthly entries and totals. Choose **Confirm import**, then review and post at month-end. For later statements, select **Choose file** next to the linked account under **Month-end close → Statements and sources**. Two of the 180 layouts remain preview only due to ambiguous account columns, Commerzbank CSV Giro (Germany) and SpareBank 1 default (Norway) from Firefly III.

### What if my export is different?

Download the [CSV template](statements.md#english) under **Cash activity → Add from CSV**. Fill in **Date, Description, Amount** for up to 100 entries per account, currency and month per file. [Request a format](https://github.com/leslieeeth/incake-connectors/issues/new?template=format.yml)

## Query your ledger with AI

[Download the optional MCP companion](https://github.com/leslieeeth/incake/releases/download/v0.1.0-beta.4.2/incake-0.1.0-beta.4.2-mcp-macos-arm64.zip)　[Setup and access](interfaces/local-mcp.md#english)　[Checksum](https://github.com/leslieeeth/incake/releases/download/v0.1.0-beta.4.2/MCP-SHA256SUMS)

The local MCP server uses the desktop engine and defaults to read-only access to your main ledger. A remote model may receive tool results. Reconnect after updating the app.

## Quick start

After installation, select **Try the demo ledger** on the **Create a ledger** screen. Choose **July 2026** to explore the overview and reports.

1. **Set up your ledger.** Add accounts and opening balances. Choose CNY, HKD, USD or EUR as the functional currency. This choice is fixed after setup. Reconcile each account in its original currency.
2. **Reconcile.** Record payments in **Cash activity** or import files under **Month-end close → Statements and sources**. Review transfers, refunds and possible duplicates. Check each closing balance before posting.
3. **Explore reports.** Close the month to issue a balance sheet, income statement, cash flow statement, statement of changes in equity and notes. Trace amounts to journal entries or export reports to Excel.

Your ledger and statements stay on your Mac. Connecting online accounts or checking for format updates contacts the relevant service. [Data and privacy](../SECURITY.md)

[Website](https://incake.app/en)　[Contribute a format](https://github.com/leslieeeth/incake-connectors#contribute)　[Report an issue](https://github.com/leslieeeth/incake/issues)　[Build from source](build.md)

[AGPL-3.0-only](../LICENSE)　[MIT connectors](../incake_connectors/LICENSE)　[Third-party notices](../THIRD_PARTY_NOTICES.txt)　[Branding](../BRANDING.md)
