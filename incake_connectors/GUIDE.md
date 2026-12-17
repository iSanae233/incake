# Add a CSV format · 新增 CSV 格式

Use a disposable copy of the complete folder containing `check.py`. Steps 1–3 work offline without the app. The fictional Harbor example below is a tutorial only.

先把`check.py` 所在的整个目录复制到临时位置。第 1–3 步可独立离线验证。下文的 Harbor 仅作教学示例，与内置 Harbor 样本分开。

## 1. Create four files · 创建四个文件

From the copy, create `connectors/harbor-demo/fixtures/`. Save each block at the path shown, using UTF-8. For another export, substitute your own format ID, headings and invented values.

在副本中建立 `connectors/harbor-demo/fixtures/`。按下面路径把四段内容分别保存为 UTF-8 文件。适配其他格式时，换成对应的编号、列名和自编数据。

### `connectors/harbor-demo/manifest.json`

```json
{"name":"港湾示例（CSV）","name_en":"Harbor Demo (CSV)"}
```

### `connectors/harbor-demo/mapping.json`

```json
{
  "id": "harbor-demo", "revision": 1,
  "encoding": "utf-8", "delimiter": ",", "decimal": ".", "date": "YMD",
  "columns": {
    "identity": "Account", "currency": "Unit",
    "start": "From", "end": "Through",
    "booking_date": "Posted", "description": "Details", "delta": "Change",
    "opening": "StartBalance", "closing": "EndBalance"
  }
}
```

### `connectors/harbor-demo/fixtures/sample.csv`

```csv
Account,Unit,From,Through,Posted,Details,Change,StartBalance,EndBalance
DEMO-H,EUR,2026-01-01,2026-01-31,,,,100.00,92.50
DEMO-H,EUR,,,2026-01-11,Pens,-12.50,,
DEMO-H,EUR,,,2026-01-12,Return,5.00,,
```

### `connectors/harbor-demo/fixtures/expected.json`

Check the arithmetic by hand. The opening balance of 100.00 falls by 12.50 and rises by 5.00 to 92.50. There are three data records and two transactions. Record 2 explicitly covers January. Rows 3–4 alone would establish only two booking dates.

先手算预期值。期初 100.00，支出 12.50，入账 5.00，期末 92.50。三条记录中有两笔交易。只有第 2 行明确声明覆盖整月，第 3–4 行只能说明交易日期。

```json
{
  "schema_version": "1.0-draft.1", "source_ref": "source-1",
  "identity_evidence": "DEMO-H", "currency": "EUR",
  "coverage": {
    "declared": [
      {"row": 2, "start": "2026-01-01", "end": "2026-01-31", "opening": "100.00", "closing": "92.50"}
    ],
    "observed": {"start": "2026-01-11", "end": "2026-01-12"}
  },
  "transactions": [
    {"row": 3, "booking_date": "2026-01-11", "native_id": null, "description": "Pens", "account_delta": "-12.50"},
    {"row": 4, "booking_date": "2026-01-12", "native_id": null, "description": "Return", "account_delta": "5.00"}
  ],
  "record_count": 3
}
```

## 2. Check the result · 验证结果

```sh
python3 -ISB check.py check connectors/harbor-demo
python3 -ISB check.py preview connectors/harbor-demo --file connectors/harbor-demo/fixtures/sample.csv
python3 -ISB verify.py
```

Expect `records=3`, `periods=1`, `transactions=2` in the JSON summaries. In the disposable sample, change 92.50 to 92.51 and run `check` again. Expect `balance (row 2)`. Restore 92.50 before continuing. Never copy a parser's output into the expectation without independently verifying every field.

核对两次摘要中的记录数 3、账期数 1 和交易数 2。把副本样本的 92.50 改为 92.51，再运行 `check`，应报 `balance (row 2)`。还原后继续。预期值须逐字段独立核对，避免让解析器验证自身错误。

### Mapping rules · 映射规则

| Field · 字段 | Rule · 规则 |
|---|---|
| `id`, `revision` | Match the directory name. Start with a lowercase ASCII letter, then use lowercase letters, digits or hyphens, up to 64 characters. Avoid Windows device names. 编号与文件夹同名，避开系统保留名。版本从 1 起，最大 2147483647。 |
| `encoding`, `delimiter`, `decimal`, `date` | `utf-8`, `utf-8-sig` or `cp1252`. Comma, semicolon or tab (`\t`). Decimal point or comma. Dates / 日期见下方。 |
| `columns` | Use exact names, or zero-based positions with `layout`. 名称模式逐列匹配，位置模式按完整列序读取。 |
| `identity`, `currency` | Mapped columns must be present and consistent on every row. 缺币种列时用 `--currency` 指定结算币种。缺账号列时证据为空。已映射的列不能留空。 |
| `delta` or `debit` + `credit` | Use a signed change or two unsigned columns with exactly one filled per transaction. 金额正增负减，正数不写加号。收支分列时只填一列。无千位分隔符，最多 24 位整数和 12 位小数。 |
| `native_id`, `description` | Literal source fields. No automatic deduplication. 原流水号可缺失，摘要按原意保留。同号或同额不代表同一笔。 |
| `start`, `end`, `opening`, `closing` | Inclusive dates come in pairs on a separate period row. Balances are optional. 账期行不填交易字段。区间不可重叠，有声明时流水须位于区间内。相邻期间有对应余额时必须衔接。 |
| `row`, `record_count` | Count logical records. A quoted multiline value remains one record. 从文件首条逻辑记录开始编号，首条为 1。记录总数仅统计数据行。空白行、坏行、账户或币种混用导致整份拒绝。 |

Limits · 上限为 CSV 4 MiB、50,000 条记录、512 段期间，映射文件 16 KiB，清单 2 KiB。The app also rejects amounts beyond its 28-digit precision. 主程序还会核对账本精度上限。

<a id="convert"></a>

### Convert an existing configuration · 转换已有配置

Use a local Firefly III v3 JSON or a bank2ynab configuration. Choose the product yourself. For a file with column headings, pass the exact headings, in order, as a JSON array in a local file. For a headerless export, omit the header option. The following commands assume you have the named files and an empty working directory called `draft`.

选择本机的配置及账户类型。若导出有表头，将全部列名按原顺序写成 JSON 数组存到本地文件。无表头则省略该参数。先准备空目录 `draft`。下面两种方式任选一种，输出到新文件。

~~~sh
python3 -ISB convert.py --source firefly --config local.json --format-id my-bank --product deposit --header-file headings.json --output draft/mapping.json
python3 -ISB convert.py --source bank2ynab --config bank2ynab.conf --section "SG HSBC Savings Account" --format-id my-bank --product deposit --output draft/mapping.json
~~~

~~~sh
python3 -ISB check.py preview draft --file statement.csv --currency SGD
~~~

Choose the actual settlement currency. Preview returns counts and a mapping digest. Use `--show-facts` with invented examples to inspect values. Keep statements and local configurations outside your contribution.

请把 SGD 换成实际结算币种。预览只显示计数和映射摘要。用虚构数据加 `--show-facts` 核对具体数值。分享格式时只提交自编示例和通用映射。

- `product` is `deposit` or `credit_card`. Select it explicitly when building a draft. 在映射中明确选定存款或信用卡。消费为负，退款和还款为正。
- `layout` fixes the column count, exact header or null, leading and trailing rows, and sign reversal for a single amount. 位置模式从 0 起计列号。先跳过声明的说明行，再核对表头。无表头时，请特别核对列序和收支方向。
- For two identifiers, `--identity-index` selects the verified account column. The second identifier must also stay consistent. 有两个本方标识时核对主列，另一列也必须一致。只有确认币种名称列实际存放三位大写代码时才使用 `--currency-name-is-code`。

### Dates · 日期

Use one pattern per mapping. Firefly's booking date takes precedence over its transaction date. The reader validates the entire timestamp and keeps the printed day without timezone conversion. An invalid date or missing year stops the preview.

每份映射使用一种日期格式。优先使用记账日，选定列缺失时不切换到交易日。时间必须完整有效，按原件日期归月，不换算时区。缺少年份时停止预览。

| Mapping ID · 映射名称 | Example · 示例 |
|---|---|
| `YMD`, `YMD_SLASH`, `YMD_COMPACT` | 2026-03-04 · 2026/03/04 · 20260304 |
| `DMY`, `DMY_DOT`, `DMY_DASH`, `MDY` | 04/03/2026 · 04.03.2026 · 04-03-2026 · 03/04/2026 |
| `YMD_DOT`, `YMD_DOT_END` | 2026.03.04 · 2026.03.04. |
| `DMY_FLEX_MONTH`, `DMY_FLEX_DAY`, `MDY_FLEX` | 04/3/2026 · 4/03/2026 · 3/4/2026 |
| `MDY_SEP` | 03/04/2026 · 03-04-2026 (Firefly `m#d#Y`) |
| `D_MON_Y`, `D_MON_Y_DASH` | 04 Mar 2026 · 04-Mar-2026 |
| `D_MON_COMMA_Y`, `MON_D_COMMA_Y` | 04 Mar, 2026 · Mar 04, 2026 |
| `DMY_YY_70`, `DMY_DOT_YY_70`, `D_MON_YY_70` | 04/03/26 · 04.03.26 · 04 Mar 26 (1970–2069) |
| `DMY_YY_69`, `DMY_DOT_YY_69`, `D_MON_YY_69` | 04/03/26 · 04.03.26 · 04 Mar 26 (1969–2068) |
| `YMD_HMS`, `YMD_HMS_MS`, `YMD_HMS_UTC` | 2026-03-04 13:25:00 · 2026-03-04 13:25:00.001 · 2026-03-04 13:25:00 +0000 |
| `DMY_HM`, `HM_DMY`, `DMY_DASH_HM` | 04/03/2026 13:25 · 13:25, 04/03/2026 · 04-03-2026 / 13:25 |
| `MDY_HMS_12` | 03/04/2026 1:25:00 pm |

For two-digit years, the converter selects the 1970 window for Firefly and the 1969 window for bank2ynab. Month names use English three-letter abbreviations. If bank2ynab omits the date format, verify it locally before adding an option such as `--missing-date-format '%d/%m/%Y'`. This option cannot replace a declared format.

两位年份按来源确定范围，Firefly 用 1970–2069，bank2ynab 用 1969–2068。月份名称使用英文三字母缩写。若 bank2ynab 未声明日期格式，先核对原件。例如确认是日/月/四位年后，加上 `--missing-date-format '%d/%m/%Y'`。该参数无法覆盖已有声明。

## 3. Review the catalog · 审阅目录

Follow [CONTRIBUTING.md](CONTRIBUTING.md). In a trusted, disposable review copy containing only approved definitions and the candidate under review, run the following commands.

按[贡献审查流程](CONTRIBUTING.md)，在可信的临时审查副本中只保留已批准的格式和本次候选，然后执行以下命令。

```sh
python3 -ISB verify.py
python3 -ISB build_catalog.py
python3 -ISB review.py catalog
```

Inspect the generated `catalog.json`. Only Harbor should be new. Check both names, revision and the digest of the exact mapping bytes. This updates the local copy only. A maintainer must review and bundle the change before the app can offer it.

检查生成的 `catalog.json`，应只增加 Harbor。核对双语名称、版本和映射原始字节的摘要。生成目录只影响本地副本。主程序需要纳入经审核的格式并重新构建，才会出现新选项。

## 4. Use a bundled format · 在主程序试用

Use a synthetic ledger in a build that includes the format. To try the existing South sample, use EUR, January 2026 and `DEMO-S`. Its intentional gap provides a useful check.

在含该格式的构建中使用合成账本。现有 South 样本可直接选择 EUR、2026 年 1 月、标识 `DEMO-S`，用来检查缺口提示。

1. Choose the matching format, account and settlement currency. For a file with an account column, match the complete identifier. When there is no account column, confirm the destination for this file.
2. Compare the preview with the original. Check signs, dates, totals and any gaps. Confirm to save. A change to the file or selection requires a new preview.
3. Review the resulting transactions before posting. Transaction dates alone do not establish full coverage of a month.

1. 选择格式、目标账户和结算币种。原件有账号时核对完整标识，没有账号时逐份确认目标账户。
2. 对照原件检查收支方向、日期、合计及缺口，确认后保存。更换文件或选择后要重新预览。
3. 记账前核对提取的流水。只有交易日期时，无法确认整月账单齐全。

<a id="manual"></a>

## Manual entries · 手记模板

Choose one account and one currency. Save a UTF-8 CSV with either of these headers. Dates use YYYY-MM-DD. Purchases and withdrawals are negative. Deposits, card refunds and repayments received are positive.

一张表只记一个账户的一种币种。按下面任一种表头填写并保存为 UTF-8 CSV。消费和扣款填负数，到账、信用卡退款和收到还款填正数。

~~~csv
日期,摘要,金额
2026-04-05,午餐,-20.00
2026-04-05,午餐,-20.00
~~~

~~~csv
Date,Description,Amount
2026-04-05,"Lunch, city centre",-20.00
2026-04-06,Refund,5.00
~~~

From the unpacked connector directory, run this Python example with a fictional file named `entries.csv`. The currency and product come from the caller. Choose `deposit` or `credit_card`.

在解压后的工具目录用虚构的 `entries.csv` 试读。调用方提供币种和产品，存款用 `deposit`，信用卡用 `credit_card`。

~~~python
from pathlib import Path
from manual_csv import parse, template

empty_table = template("en")  # "zh" for Chinese
facts = parse(Path("entries.csv").read_bytes(), currency="USD", product="credit_card")
print(facts["record_count"])
~~~

Include a nonempty description and a nonzero amount with a decimal point if needed. Use at most 15 whole digits and 8 decimal places. A logical row starts at 1 for the header. Quoted commas and line breaks stay in the description. Invalid input raises `Invalid` with a fixed `code` and optional `row`.

摘要不能为空。金额使用十进制数，最多 15 位整数、8 位小数。不加千位分隔符或币种符号。表头计为第 1 行，带引号的换行仍属同一条记录。空表或零金额不能代替无交易确认。

Rows stay in source order, including identical movements and dates outside the selected month. The host handles account selection, month checks, posting and corrections. Manual entries provide no bank identifier, statement period or balance evidence.

同日同额的记录逐行保留。解析器返回全部日期，主程序负责检查月份、账户、入账和更正。手记不会创建银行关联，也不声明账单覆盖期或余额。

## Institution directory · 机构目录

`institutions.available(region=None, product=None)` lists reviewed exports. Use the two-letter region code and the product to narrow the list. `examples()` is for development. One institution can offer several products and export versions.

`available()` 仅返回可供新用户采用的已审核格式。可以按地区和产品筛选。开发样例由 `examples()` 单独提供。一个机构可以有多种产品和导出方式。

For a new selection, `lookup(format_id, revision=..., mapping_sha256=...)` returns the exact mapping bytes. Historical replay uses `read_pinned(raw, format_id=..., revision=..., mapping_sha256=..., product=...)` with the original receipt. A missing or broken format raises `Unavailable`. Other valid formats remain available.

新选择用 `lookup` 核对版本和摘要。回看历史时，主程序把当时保存的映射和回执交给 `read_pinned`，不从当前目录猜测旧版本。无法读取的格式暂停新采用，其他有效格式继续使用。
