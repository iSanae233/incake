# <img src="web/src/assets/incake-mark.svg" width="38" alt=""> incake

**在 Mac 上，把银行、钱包和投资账户记进同一本账。**

incake 是一款本地运行的开源复式记账应用。导入账单，逐户核对余额，看清这个月花了多少钱，净资产又为什么变化。

[**下载 Mac 版**](https://github.com/leslieeeth/incake/releases/download/v0.1.0-beta.3/incake-0.1.0-beta.3-macos-arm64.zip)　[安装指南](docs/install.md)　[官网](https://incake.app/)　[English](docs/README.en.md)

Apple 芯片 Mac　0.1.0-beta.3

## 账户里的钱少了，花掉了多少？

假设你从银行卡转出 5,000 元到自己的证券账户，接着买了股票。月底再看这几笔记录：

| 发生了什么 | 日常收支净额 | 净资产变动 |
| --- | ---: | ---: |
| 从银行卡转入证券账户 5,000 元 | 0 | 0 |
| 买入 5,000 元股票，另付 5 元手续费 | −5 | −5 |
| 月末持仓市值涨到 5,300 元 | 0 | +300 |
| 用钱包支付晚餐 80 元 | −80 | −80 |
| **合计** | **−85** | **+215** |

在「收支」看实际收付，在「投资」看持仓和收益。月结后，资产负债表、损益表和现金流量表都可以追到原始分录。

## 记第一个月

1. **建账**　选人民币、港币、美元或欧元作为本位币。每个账户保留原币余额，报表统一折算。想先逛一圈，打开「体验演示账本」。
2. **导入**　在「月结」读入账单。也可以[用标准 CSV 批量补记](docs/statements.md)。在「账户 → 账单格式」点「检查更新」下载社区目录，之后就能在本机搜索。
3. **核对**　对照每个账户的期末余额，确认分录后结账。发现漏记时，可以预览更正对后续月份的影响，再重出报表。

账本和账单保存在本机。[数据与隐私](SECURITY.md)

## 参与项目

[贡献账单格式](https://github.com/leslieeeth/incake-connectors)　[反馈问题](https://github.com/leslieeeth/incake/issues)　[从源码构建](docs/build.md)

[AGPL-3.0-only](LICENSE)　[适配器 MIT 许可](incake_connectors/LICENSE)　[第三方声明](THIRD_PARTY_NOTICES.txt)　[品牌使用](BRANDING.md)
