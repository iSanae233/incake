# incake connectors

Read bank and credit card statements locally. Each connector describes how to read one CSV format.

[incake](https://leslieeeth.github.io/incake/) · [Manual entries](GUIDE.md#manual) · [Add a format](GUIDE.md) · [Convert a configuration](GUIDE.md#convert) · [中文](#中文)

## Try it

Use Python 3.12 or newer. The examples use only the standard library.

```sh
python3 -ISB check.py check connectors/north-demo
python3 -ISB check.py preview connectors/harbor-card --file connectors/harbor-card/fixtures/sample.csv --currency USD
```

The second example reads a purchase, a refund and a payment. The export has no currency column, so you supply the card’s billing currency. [Explore the examples](connectors/) or [contribute a format](CONTRIBUTING.md).

Desktop download links will be announced here when available.

## 中文

在本机读取银行和信用卡 CSV 账单。每种导出格式对应一份配置。

用 Python 3.12 或更新版本运行上面的命令。第一条核对样本，第二条读取一笔消费、一笔退款和一笔还款。示例没有币种列，因此需要指定信用卡的结算币种。

[了解 incake](https://leslieeeth.github.io/incake/) · [手记模板](GUIDE.md#manual) · [新建格式](GUIDE.md) · [转换已有配置](GUIDE.md#convert) · [参与贡献](CONTRIBUTING.md)

桌面版开放下载后，链接会发布在这里。
