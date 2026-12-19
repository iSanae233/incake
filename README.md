# <img src="web/src/assets/incake-mark.svg" width="38" alt=""> incake

**把存款、证券和加密资产记在同一本账里。**

incake 是一款在 Mac 上本地运行的开源个人财务软件。按原币核对不同账户，用一种货币看清净资产。每个月，你都可以分开查看日常收支、投资盈亏和汇率变动的影响。

[**下载 Mac 版**](https://github.com/leslieeeth/incake/releases/download/v0.1.0-beta.4.2/incake-0.1.0-beta.4.2-macos-arm64.zip)　[安装指南](docs/install.md)　[账单导入与预览](#imports)　[使用指南](https://guide.incake.app/)　[English](docs/README.en.md)

Beta 4.2 适用于 Apple 芯片 Mac，采用本地临时签名，未经 Apple 公证。

![演示账本的七月总览，显示账面净资产、每日估值和实际收付](docs/screenshots/overview-zh.png)

## 为什么净资产的变化和收付净额不同？

演示账本里，7 月的日常收付净额是 **4,664.25 元**。打开“报表”看同一个月，工资、投资估值变动和汇兑收益合计 19,194.42 元，扣除 7,612.73 元费用，正好是总览里的 **11,581.69 元**。

例如，把 3,800 元转进自己的证券账户，银行余额会减少，净资产不变。一次付清 1,200 元的年费，选择按 12 个月分摊，当月现金支出是 1,200 元，当月费用是 100 元。incake 用复式记账和权责发生制把这两件事分开记录。

<details>
<summary>查看投资持仓和收益率</summary>

![演示账本中的 BTC 和 QQQM 持仓，按原币保留成本，按人民币汇总市值](docs/screenshots/investments-zh.png)

</details>

<a id="imports"></a>

## 哪些账单可以导入？

**178 种社区 CSV 格式可在核对后导入**，包括汇丰新加坡、Chase 和德国 N26。汇丰香港 One 等账户也可以直接使用指定的 PDF 结单。

### 可以导入，核对后入账

在“月结 → 账单与取数”按账户选择文件或在线来源。

| 来源 | 选择哪种文件或连接 |
| --- | --- |
| 中国银行 | 手机银行申请的借记卡交易流水 PDF |
| 汇丰香港 | HSBC One 月结单 PDF |
| 众安银行（ZA Bank） | 银行账户用综合月结单 PDF，投资账户用投资月结单 PDF |
| N26 | 主账户意大利语欧元月结单 PDF，需先关联账户 |
| 支付宝、微信支付、AlipayHK | 支付宝交易记录 CSV、微信支付账单 XLSX、AlipayHK 交易记录证明 PDF |
| Wise | 英文期间结单 CSV 或 Wise 原始多币种 ZIP，保留原文件名。也可连接账户同步明细 |
| 盈透证券（IBKR）、Kraken | 分别通过 IBKR Flex 和 Kraken 账户连接获取交易及持仓 |

Wise 的“交易明细”CSV 只用于补充出资信息，不能替代期间结单。

### 社区 CSV

在“账户 → 账单格式 → 社区 CSV 格式”[查找银行](https://github.com/leslieeeth/incake-connectors#directory)。先看格式示例，再选择文件和目标账户。若同一文件有多种读法，先核对日期、摘要及收支方向。确认本月流水与合计后，点“确认导入”，再按月结流程入账。后续月份在“月结 → 账单与取数”找到已关联的账户，点“选择文件”。180 种格式中，德国 Commerzbank CSV Giro 和挪威 SpareBank 1 default 两种 Firefly III 格式因账号列有歧义，仅供预览。

### 其他格式如何补记？

在“收支 → 批量补记”下载[标准 CSV 模板](docs/statements.md)，填写日期、摘要、金额。每份限一个账户、一个币种、一个月份，最多 100 笔。[申请新格式](https://github.com/leslieeeth/incake-connectors/issues/new?template=format.yml)

## 用 AI 查询账本

[下载可选的 MCP 包](https://github.com/leslieeeth/incake/releases/download/v0.1.0-beta.4.2/incake-0.1.0-beta.4.2-mcp-macos-arm64.zip)　[安装与权限](docs/interfaces/local-mcp.md)　[校验值](https://github.com/leslieeeth/incake/releases/download/v0.1.0-beta.4.2/MCP-SHA256SUMS)

本地 MCP 与桌面应用共用财务引擎，默认只读主账本。使用云端模型时，查询结果可能发送到模型服务商。更新应用后，请重新连接客户端。

## 快速上手

安装后，在“创建账本”选择“试用演示账本”，切到 **2026 年 7 月**，就能查看总览和报表中的示例数据。

1. **建账**　添加账户，填写期初余额。建账时选定人民币、港币、美元或欧元作为记账本位币，确认后固定。账户仍按原币对账。
2. **核对**　平时在“收支”记一笔，月底在“月结 → 账单与取数”导入账单。核对转账、退款和重复记录，逐户确认期末余额后入账。
3. **查看报表**　结账后可以查看资产负债表、利润表、现金流量表、所有者权益变动表及附注，追溯原始凭证，或导出 Excel。

账本和账单保存在本机。连接在线账户和检查社区格式更新时会访问相应服务。[数据与隐私](SECURITY.md)

[官网](https://incake.app/)　[贡献账单格式](https://github.com/leslieeeth/incake-connectors#contribute)　[反馈问题](https://github.com/leslieeeth/incake/issues)　[从源码构建](docs/build.md)

[AGPL-3.0-only](LICENSE)　[适配器 MIT 许可](incake_connectors/LICENSE)　[第三方声明](THIRD_PARTY_NOTICES.txt)　[品牌使用](BRANDING.md)
