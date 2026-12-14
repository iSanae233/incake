param(
    [string]$Month = (Get-Date -Format "yyyy-MM"),
    [ValidateSet("extract", "apply", "close", "book", "all")]
    [string]$Stage = "all"
)

# 中文 Windows 默认 GBK 会写坏导出文件；beancount 只认 UTF-8
$env:PYTHONUTF8 = "1"

$root = Split-Path $PSScriptRoot -Parent
& (Join-Path $root ".venv\Scripts\python.exe") (Join-Path $root "scripts\close_month.py") $Month $Stage
exit $LASTEXITCODE
