# incake-connectors 1.0.0-rc.5

Local release candidate · 本地候选版

- Read [additional date formats](GUIDE.md#dates--日期), including timestamps and abbreviated English months. 新增时间戳、英文月份缩写和两位年份等格式，按原件日期归月。
- Supply a verified date pattern for a bank2ynab section that omits it. 可为未声明日期格式的 bank2ynab 配置补充已核实的规则。

## 1.0.0-rc.3

- Record manual entries from a [three-column table](GUIDE.md#manual). 用中英文三列模板补记交易。
- Keep developer examples separate from reviewed bank formats. The live directory starts empty. 开发样本与正式格式分列，当前没有经审核上线的银行格式。
- Verify an adopted mapping against its original revision and digest, even after a directory change. 目录变化后，仍可按原版本与摘要校验已采用的映射。

## 1.0.0-rc.2

- Convert selected Firefly III v3 and bank2ynab CSV configurations into local drafts. 将部分已有配置转为本地映射草稿。
- Read seven date patterns and headerless files. Keep the original record number. 支持七种日期格式和无表头文件，保留原始逻辑行号。
- Try four new Harbor examples, including a card statement. 新增四份虚构样本，包含信用卡、缺账号列和缺币种列的情形。

[Try the examples](README.md) · [Conversion guide](GUIDE.md#convert)

## 1.0.0-rc.1

Initial CSV reader with two fictional bank exports, an offline preview and a format guide.

首版提供两个虚构银行示例、离线预览及格式教程。
