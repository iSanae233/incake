# 银行没有适配器时怎么记账

[English](#english)　[返回首页](../README.md)

1. 在「账户 → 添加账户」中选择「添加其他银行或机构」，填写账户名和币种。
2. 打开「收支 → 批量补记 → 下载标准表」。每份表只填一个账户、一个币种、一个月份，最多 100 行。存款账户到账填正数，扣款填负数。
3. 选择填好的 CSV，预览记录，确认用途与重复项。月底用实际余额核对。

## 已有账户如何关联格式

社区目录尚未上线。首批支持存款账户和信用卡的声明式 CSV 格式。

- **查找**　在「账户」展开目标账户，选择「查找账单格式」。按银行名称搜索，核对地区、产品和导出格式。
- **关联**　选择首期账单月份，用本机账单试读，核对账户、币种、笔数和金额。确认关联后再导入账单。只安装格式不会自动记账。
- **更新**　在「账户 → 账单格式」检查更新，或导入已签名的离线目录。新版先试读，再选择生效月份。旧月份保留当时的格式。
- **银行改版**　如果读不了本月文件，可在月结选择「本月手动核对」，用标准表补齐缺失记录。下月仍可继续使用原账户。

搜索在本机进行。下载目录和格式包会连接格式仓库，不会向仓库发送账单。贡献格式请使用[虚构样例](https://github.com/leslieeeth/incake-connectors)。

## English

Choose **Accounts → Add account → Add another bank or institution**. Under **Cash activity → Add from CSV**, download the template. Use one account, currency and month per file, with up to 100 rows. For deposits, use positive amounts for money in and negative amounts for money out. Review duplicates before saving, then reconcile against the actual closing balance.

The community catalog is not live yet. The first formats cover deposit and credit card CSV files. Once available, expand an existing account and select **Find a statement format**. Select the first month, preview a local file and verify the account, currency, count and amounts. Link the format, then import the statement.

Use **Accounts → Statement formats** to check for updates or import a signed offline catalog. Preview a new version before choosing its effective month. Earlier months retain their original format. If a bank changes its export, use **Check manually this month** and fill in only missing entries.

Search runs locally. Checking for updates and downloading formats contact the repository without uploading statements.
