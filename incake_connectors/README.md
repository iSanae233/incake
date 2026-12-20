# incake connectors

Read bank and credit card statements locally. Each connector describes how to read one CSV format.

[Import statements in incake](../docs/README.en.md#imports) · [Manual entries](GUIDE.md#manual) · [Add a format](GUIDE.md) · [Convert a configuration](GUIDE.md#convert) · [中文](#中文)

## Try it

Use Python 3.12 or newer. The examples use only the standard library.

```sh
python3 -ISB check.py check connectors/north-demo
python3 -ISB check.py preview connectors/harbor-card --file connectors/harbor-card/fixtures/sample.csv --currency USD
```

The second command checks a purchase, a refund and a payment. It reports three transactions. The export has no currency column, so you supply the card’s billing currency. [Explore the examples](connectors/) or [contribute a format](CONTRIBUTING.md).

The folders in this package contain fictional examples for testing. See [incake connectors](https://github.com/leslieeeth/incake-connectors#directory) for supported bank exports and the [offline format editor](https://github.com/leslieeeth/incake-connectors#contribute) for contributions.

## 中文

在本机读取银行和信用卡 CSV 账单。每种导出格式对应一份配置。

用 Python 3.12 或更新版本运行上面的命令。第一条核对样本，第二条读取一笔消费、一笔退款和一笔还款，输出交易笔数。示例没有币种列，因此需要指定信用卡的结算币种。

[在 incake 中导入账单](../README.md#imports) · [批量补记模板](GUIDE.md#manual) · [新建格式](GUIDE.md) · [转换已有配置](GUIDE.md#convert) · [参与贡献](CONTRIBUTING.md)

这里的格式使用虚构数据，供开发测试。请在 [incake connectors](https://github.com/leslieeeth/incake-connectors#directory) 查找支持的银行导出格式，或用[离线编辑器](https://github.com/leslieeeth/incake-connectors#contribute)贡献格式。
