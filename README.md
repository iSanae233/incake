# incake

把银行、钱包和投资账户的账单整理成复式账簿。月底逐户核对余额，结账后查看资产负债表、损益表和现金流量表。

[下载 Mac 测试版](https://github.com/leslieeeth/incake/releases/tag/v0.1.0-beta.2)　[安装指南](docs/install.md)　[官网](https://incake.app/)　[English](docs/README.en.md)

当前版本 **0.1.0-beta.2** 仅支持 Apple 芯片 Mac，未经 Apple 公证。下载 `macos-arm64.zip` 结尾的文件，无需安装 Python 或 Node。

## 第一次记账

想先看看效果？打开 incake，选择「体验演示账本」。

1. **建账**　填写账本名称，添加账户，选择开始月份。本版本位币为人民币，可以添加外币账户。
2. **记账**　从「月结」导入支持的账单，或在「收支」里点「记一笔」。有多笔记录时可用「批量补记」。
3. **月结**　逐户核对期末余额，确认分录后结账。已结月份有漏记时，先预览更正对后续月份的影响，再确认重出报表。

找不到自己的银行？选择「添加其他银行或机构」，先手动记账。社区格式目录尚未上线。以后有适配格式时，可以[关联到原账户](docs/statements.md)，无需重建。

## 数据与反馈

账本保存在本机。在线账户、行情、汇率和格式更新需要联网。[反馈问题](https://github.com/leslieeeth/incake/issues)请只用虚构样例，勿附真实账单、账本或凭据。详见[隐私与反馈](SECURITY.md)。

## 参与开发

- [贡献账单格式](https://github.com/leslieeeth/incake-connectors)　用合成数据描述一家机构的导出格式。
- [从源码构建及测试](docs/build.md)　复现桌面版或修改主程序。

主程序采用 [AGPL-3.0-only](LICENSE)，适配器采用 [MIT](incake_connectors/LICENSE)。另见[第三方声明](THIRD_PARTY_NOTICES.txt)、[许可范围](NOTICE.md)与[品牌使用](BRANDING.md)。
