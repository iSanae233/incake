# Privacy and security · 隐私与安全

## Keep statements local · 原件只留本地

- For private checks, use `preview --file` with an explicit local path outside the project. Default output includes record counts and a mapping digest. Use `--show-facts` only on synthetic fixtures. The command line can leave paths in shell history.

  私下验证时，用 `preview --file` 指向项目外的本地文件。默认输出包含记录数和映射摘要。`--show-facts` 仅用于合成样本。注意命令历史也可能保存文件路径。

- Keep original files, account identifiers, transaction descriptions, paths, screenshots, logs, preview tokens and full fact output out of commits, public reports and CI. A digest or a masked number may still identify a record.

  提交、公开反馈和自动测试中不得包含原件、账户标识、交易摘要、路径、截图、日志、预览令牌或完整的私人解析结果。摘要和掩码也可能关联到具体记录。

## Review safely · 安全审查

Use an isolated environment with no credentials, network or access to personal files. Review proposed data before opening it. Treat cell text as untrusted, including spreadsheet formulas. Run trusted tools from a known revision. Never run a contributor's scripts or a modified reader merely to check their sample.

在隔离环境中审查，禁用凭据、网络和个人文件访问。先按纯文本查看提案，警惕表格公式。使用已核验版本的工具，不要为验证样本运行贡献者交来的脚本或修改版读取器。

## Report a problem · 问题反馈

If the repository offers **Security → Report a vulnerability**, use that private form. Otherwise ask the maintainers for a private contact in a public issue without describing the vulnerability. See [GitHub’s private reporting instructions](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/report-a-vulnerability/privately-reporting-a-security-vulnerability).

如果仓库提供 **Security → Report a vulnerability**，请使用私密表单。否则在公开议题中只请求私下联系方式，不描述漏洞细节。参阅 [GitHub 私密报告说明](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/report-a-vulnerability/privately-reporting-a-security-vulnerability)。

Include tool and mapping versions, logical row, error code, impact and a minimal invented reproduction. If real data was shared, restrict access, notify maintainers privately and replace exposed credentials. Avoid quoting the data again.

请说明工具和映射版本、逻辑行号、错误码、影响及最小合成复现。若误传真实数据，请尽快限制访问、私下通知维护者，并更换已暴露的凭据。避免再次引用敏感内容。

The pull request check reads the proposed connector data with the base revision’s tools. Inspect workflow changes and any changes outside that directory separately. A DEMO- identifier cannot prove an example is fictional. Automated checks do not replace manual privacy review.

拉取请求检查使用目标分支的工具读取候选格式数据。工作流及格式目录之外的变更须独立审阅。DEMO- 标识不能证明样本是虚构的，仍需人工检查隐私。
