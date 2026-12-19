# 导入银行 CSV

[English](#english)　[返回首页](../README.md)

## 关联账户并导入账单

1. 首次导入时，打开“账户 → 账单格式 → 社区 CSV 格式”。按银行、地区或产品搜索，例如 `SG HSBC`。储蓄账户选 Savings Account，信用卡选 Credit Card。
2. 选择单账户、单币种的 CSV，最大 4 MB。选择目标账户，核对账单月份、币种、日期和收支列。
3. 点“预览”，核对本月明细和合计。跨月文件只采用所选月份的交易。点“确认导入”保存原件和格式关联。
4. 在月结中核对分类、退款、转账和期末余额，确认后入账。后续月份在“月结 → 账单与取数”找到已关联的账户，点“选择文件”。银行改版时，从账户详情停用旧格式，选择新格式及生效月份。

180 种内置格式中，178 种可确认导入。德国 Commerzbank 的 Firefly III CSV Giro 和挪威 SpareBank 1 的 Firefly III default 各有两列可能属于本方的账号，暂时只能预览。另两种 bank2ynab 格式 DE Commerzbank checking、NO Sparebank 1 VISA 可以导入。

## 找不到对应格式

在“账户 → 添加账户”添加其他银行或机构。从“收支 → 批量补记”下载标准表，填写日期、摘要和金额。每份限一个账户、一个币种、一个月份，最多 100 笔。存款账户到账填正数，扣款填负数。

“检查更新”下载另行审核的格式目录。也可导入已签名的离线目录。搜索与文件解析在本机完成。[贡献格式](https://github.com/leslieeeth/incake-connectors)时只使用虚构数据。

## English

1. For the first statement, open **Accounts → Statement formats → Community CSV formats**. Search by bank, region or product. For example, search for `SG HSBC` and select Savings Account or Credit Card.
2. Choose a CSV for one account in one currency, up to 4 MB. Select the destination account and check the month, currency, date and amount columns.
3. Select **Preview** and compare the transactions and totals with the original. Only entries for the selected month count. **Confirm import** saves the original and links the layout.
4. Review categories, refunds, transfers and closing balances before posting. For later statements, select **Choose file** next to the linked account under **Month-end close → Statements and sources**. If the export changes, stop the previous format in account details, then select the new layout and effective month.

178 of 180 built-in layouts allow confirmed import. Two Firefly III layouts remain preview only due to ambiguous account columns, Commerzbank CSV Giro (Germany) and SpareBank 1 default (Norway). The separate bank2ynab layouts DE Commerzbank checking and NO Sparebank 1 VISA remain available for import.

If your export differs, use **Cash activity → Add from CSV**. Enter Date, Description and Amount for one account, currency and month per file, up to 100 entries. For deposits, use positive amounts for money in and negative amounts for money out.

**Check for updates** downloads the separately reviewed catalog. You can also import a signed offline catalog. Searches and statement parsing run locally. Use fictional data when [contributing a format](https://github.com/leslieeeth/incake-connectors).
