# Contributing a format · 贡献格式

Start with the [four-file example](GUIDE.md). The app is optional. Use a trusted copy of these tools in a separate working directory.

从[四个文件的示例](GUIDE.md)开始。只需可信的本地工具副本，开发格式时不用安装主程序。

## What to send · 提交内容

Add one directory under `connectors/` with four files. See the [examples](connectors/).

每个格式建一个目录，放入四个文件。可参考[已有样例](connectors/)。

| File | Purpose |
|---|---|
| `manifest.json` | Display names in Chinese and English · 中英文名称 |
| `mapping.json` | CSV columns, date, amount and product · 列名、日期、金额与账户类型 |
| `fixtures/sample.csv` | A few invented transactions · 几笔虚构流水 |
| `fixtures/expected.json` | Results calculated by hand · 手算的预期结果 |

Use fictional values throughout. Where the format includes account identifiers, start them with `DEMO-`. Where it omits the account column, set `identity_evidence` to `null`. If the currency column is missing, the example uses the currency from the expected result.

样本全部使用自编数据。有账号列时用 `DEMO-` 开头的标识。没有账号列时将 `identity_evidence` 设为 `null`。没有币种列时，样本测试从预期结果中读取币种。

## Check your example · 本地验证

Replace `harbor-card` with your directory name. Use a new ID for an incompatible export. For a revision of the same format, increase `revision`.

把以下命令中的目录名换成自己的。兼容修订递增 `revision`，不兼容的导出格式使用新编号。

~~~sh
python3 -ISB check.py check connectors/harbor-card
python3 -ISB verify.py
~~~

In the pull request, describe the export version and what you checked. Maintainers rebuild the catalog. For questions, open an issue with an invented example. [Security reports](SECURITY.md)

在拉取请求中说明导出版本和验证方法。维护者会重建格式目录。遇到问题可以用虚构示例提问。[安全问题反馈](SECURITY.md)
