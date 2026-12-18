# Privacy and reporting · 隐私与反馈

Use invented examples for all reports, screenshots, tests and pull requests.
Never attach a statement, a book, an account number, a transaction description,
a credential, a local path or an unedited log. A masked number can still identify someone.

For ordinary bugs, include the incake version, macOS version, steps with a
fictional account, expected result and actual result. If a problem may expose
data or allow unauthorized access, use GitHub’s private vulnerability reporting
option when available. Otherwise request a private contact without posting
technical details in public.

请只用虚构账户复现问题。不要提交账单、账本、账号、交易明细、凭据、文件路径或原始日志。
普通问题请注明软件版本、系统版本、复现步骤、预期和实际结果。涉及隐私或安全问题时，
优先使用 GitHub 的私密漏洞报告入口。入口不可用时，请先索取私下联系方式，勿公开细节。

## macOS CSV reader

The signed XPC service runs the CSV parser in JavaScriptCore as a pinned
WebAssembly module. The loader rejects every external import. The parser
receives the request bytes and returns structured data. It has no file,
network or Keychain calls. The application validates the reply before use.

The native XPC host and JavaScriptCore are trusted components. App Sandbox
alone does not hide all file metadata or guarantee that a compromised native
process cannot delete a known Keychain item. Isolation tests report native
metadata visibility separately from parser access.

macOS 版把 CSV 解析器放入不允许导入外部接口的 WebAssembly 模块。解析器只能处理请求字节并返回结构化结果。应用会复核返回的数据。原生 XPC 服务和 JavaScriptCore 仍须可信。仅靠 App Sandbox 无法隐藏所有文件元数据，也无法保证受攻击的原生进程不能删除已知的钥匙串条目。
