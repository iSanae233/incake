# <img src="../web/src/assets/incake-mark.svg" width="38" alt=""> incake

**Good accounting isn’t just for businesses.**

incake is an open-source personal finance app that runs locally on your Mac. Track cash, securities and crypto across currencies, reconcile accounts each month and prepare financial statements from one ledger.

[**Download for Mac**](https://github.com/leslieeeth/incake/releases/download/v0.1.0-beta.4/incake-0.1.0-beta.4-macos-arm64.zip)　[Installation](install.md#english)　[Quick start](#quick-start)　[Module guide](#module-guide)　[Website](https://incake.app/)　[中文](../README.md)

Apple Silicon　0.1.0-beta.4

**Try a bank export.** Open Accounts → Statement formats → Try other bank formats to search 180 CSV layouts. Use a file for one account and one currency. Check dates, signs and totals against your statement. Trials do not link accounts or post entries.

## Accounts and data sources

Choose CNY, HKD, USD or EUR as the functional currency for your ledger. Accounts retain their original balances and holdings retain their quantities and cost currencies. For example, you can reconcile a bank statement in HKD and check the cost of US stocks in USD while reporting in CNY.

| Account | How to connect or import | What you can review |
| --- | --- | --- |
| Brokerage | Connect Interactive Brokers (IBKR) via Flex | Trades, positions, commissions, dividends and withholding tax |
| Crypto | Connect Kraken | Spot and Earn balances, purchase costs and staking rewards |
| Banks | Import supported PDF statements from Bank of China, HSBC Hong Kong and N26 | Transactions and balances |
| Payment apps | Import Alipay CSV files or WeChat Pay spreadsheets | Merchants and payments. A payment matched to a bank charge counts once |
| Wise | Import statements for the period and optionally connect your account to sync activity | Payments, receipts, currency conversions and fees |

If your bank’s format isn’t supported, [use the CSV template or check for community formats](statements.md#english).

## Quick start

After [installing incake](install.md#english), select **Try the demo ledger** on the **Create a ledger** screen to explore sample data.

1. **Create a ledger.** Add your accounts under **Accounts**. In **Settings**, choose the first month and functional currency, then enter opening balances. Review the details and select **Create ledger**. The functional currency is fixed after setup.
2. **Record transactions.** Use **Cash activity → Add transaction** as you go, or import statements at month-end.
3. **Import statements.** Open **Month-end close → Statements and sources**. Upload statements by account. Choose **Select and read statements** to pick files or connected sources.
4. **Reconcile and post.** Review categories, transfers and refunds. Check for matches between manual entries and imported transactions. Reconcile each closing balance and resolve differences before selecting **Confirm and post**.
5. **View reports.** Once the month has ended and reconciliation is complete, select **Close month and issue reports**. Open **Reports** for the balance sheet, income statement, cash flow statement, statement of changes in equity and notes. Export the reports you need to Excel.

If you find a missing transaction after closing, enter its original date and save a correction draft. Preview the changes for each affected month before issuing revised reports.

## How to record and check an annual subscription

Suppose your bank account has just two transactions this month. You transfer $3,800 to your brokerage account and pay $1,200 for a year of service starting this month.

- **Double-entry bookkeeping.** Open **Books → Journal** to inspect the transfer. Bank cash falls by $3,800 and brokerage cash rises by the same amount. Your net worth stays the same.
- **Accrual accounting.** Open **Cash activity → Add transaction** and enter the payment date, account and amount. Select **Payment purpose → Spread over months**. Choose an expense category and the first month of service. Set **Number of months** to 12, check the preview and select **Save monthly allocation**.

After closing the first month, check the subscription in three places.

| Where to look | Amount | What it represents |
| --- | ---: | --- |
| Cash activity | $1,200 | The full payment from your bank account |
| Reports → Income statement | $100 | The first month’s expense |
| Reports → Balance sheet → Prepayments | $1,100 | The remaining 11 months of service |

Your bank balance fell by $5,000. Your net worth fell by $100.

## Dinner in March, repayment in April. Which month gets the expense?

On March 30, a friend pays your $120 share of dinner. On April 2, you pay them back from your bank account. Assume neither of you owed the other anything before dinner.

Open **Cash activity → Add transaction → Counterparty**. Enter each transaction on its actual date and select the same friend both times.

| Date and action | Debit | Credit | Still owed |
| --- | --- | --- | ---: |
| March 30, **They paid on my behalf** | Meal expense rises by $120 | Debt to your friend rises by $120 | $120 |
| April 2, **I paid them** | Debt to your friend falls by $120 | Bank balance falls by $120 | $0 |

**What changed?** Double-entry bookkeeping records both sides of each transaction. In March, you paid nothing out of pocket, but you owed your friend $120. Your net worth fell by $120. In April, cash and debt fell by the same amount, leaving net worth unchanged.

**Which month gets the expense?** Under accrual accounting, the $120 meal belongs on March’s income statement because that’s when you ate dinner. April’s **Cash activity** shows the $120 repayment. There’s no second meal expense in April.

## Module guide

### Daily

| Module | What you can do |
| --- | --- |
| Overview | Check book net worth, asset allocation, recent transactions and balances that need review |
| Cash activity | Search by date, account or keyword. Record payments, receipts, transfers and payments made on someone’s behalf, or add transactions from CSV |
| Month-end close | Import statements, match manual entries and transfers, reconcile balances, post entries and close the month |
| Reports | Compare months, view previous versions, trace line items to journal entries and export to Excel |
| Books | Inspect debits and credits in the journal. Check opening balances, activity and closing balances by account |
| Investments | Review cost, market value, gains and returns. See the effects of price and exchange rate changes separately |

### Advanced

| Module | What you can do |
| --- | --- |
| Accounts | Add or deactivate accounts, configure connections and link statement formats to existing accounts |
| Fixed assets | Check cost, monthly and accumulated depreciation and net book value. Preview changes to depreciation |
| Accounting policies | Check depreciation, investment costing and crypto valuation methods for a given month and review changes |
| Rules | Review category keywords, priorities and effective dates. Remove rules you no longer use |
| Ledger setup | Register ledger accounts and counterparties, then enter opening balances and their supporting details |

Your books and statements stay on your Mac. [Data and privacy](../SECURITY.md)

## Contribute

[Add a statement format](https://github.com/leslieeeth/incake-connectors)　[Report an issue](https://github.com/leslieeeth/incake/issues)　[Build from source](build.md)

[AGPL-3.0-only](../LICENSE)　[MIT connectors](../incake_connectors/LICENSE)　[Third-party notices](../THIRD_PARTY_NOTICES.txt)　[Branding](../BRANDING.md)
