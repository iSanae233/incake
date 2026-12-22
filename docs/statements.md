# 导入银行 CSV

[English](#english)　[返回首页](../README.md)

## 关联账户并导入账单

1. 在“账户 → 添加账户”搜索银行或机构，选择相应账户和首份账单。每份 CSV 限一个账户，最大 4 MB。
2. 核对账户名、交易方向、金额与月份。账单缺少币种时，从账本支持的币种中选择。能识别多个结算币种时，系统按币种列示，外币消费原价不会自动新增账户币种。
3. 点“添加账户并导入”后，按月结流程核对并入账。后续月份将文件直接拖到对应账户行。

支持 177 种社区格式。加拿大 TD 的两份相同格式共用一个入口。Wise 使用内置渠道。支票账户和信用卡共用同一格式时，按实际账户选择类型。两种账号归属不明的格式不提供导入。Commerzbank 往来账户和 SpareBank 1 Visa 的其他适用格式仍可使用。

## 找不到对应格式

在“账户 → 添加账户”添加其他银行或机构。从“收支 → 批量补记”下载标准表，填写日期、摘要和金额。每份限一个账户、一个币种、一个月份，最多 100 笔。存款账户到账填正数，扣款填负数。

“检查更新”下载另行审核的格式目录。也可导入已签名的离线目录。搜索与文件解析在本机完成。[贡献格式](https://github.com/leslieeeth/incake-connectors)时只使用虚构数据。

## English

1. Go to **Accounts → Add account**, find your bank and choose your first statement. Each CSV must cover one account and be at most 4 MB.
2. Check the name, month, amounts and signs. If a currency is missing, choose one supported by the ledger. Verified settlement currencies appear separately. Foreign purchase prices alone do not create new balances.
3. Choose **Add account and import**. Review and post at month-end. Drop later statements on the matching account row.

incake supports 177 community layouts. The two identical TD Canada Trust layouts share one listing. Use the built-in Wise option for Wise statements. If a layout covers both checking accounts and credit cards, choose the type of the account on your statement. Two ambiguous layouts are excluded. Separate Commerzbank checking and SpareBank 1 Visa layouts remain available.

If your export differs, use **Cash activity → Add from CSV**. Enter Date, Description and Amount for one account, currency and month per file, up to 100 entries. For deposits, use positive amounts for money in and negative amounts for money out.

**Check for updates** downloads the separately reviewed catalog. You can also import a signed offline catalog. Searches and statement parsing run locally. Use fictional data when [contributing a format](https://github.com/leslieeeth/incake-connectors).
