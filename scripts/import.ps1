param([string]$Month = (Get-Date -Format "yyyy-MM"))

# 中文 Windows 默认 GBK，会把导出文件写坏；beancount 只认 UTF-8
$env:PYTHONUTF8 = "1"

$root = Split-Path $PSScriptRoot -Parent
$py = Join-Path $root ".venv\Scripts\python.exe"
$src = Join-Path $root "imports\$Month"
$out = Join-Path $root "ledger\extracted-$Month.bean"

if (-not (Test-Path $src)) {
    Write-Error "账单目录不存在: $src"
    exit 1
}

Write-Host "== 识别账单文件 =="
& $py (Join-Path $root "import.py") identify $src

Write-Host "`n== 提取到 $out =="
& $py (Join-Path $root "import.py") extract $src -o $out
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "`n== 计提折旧 =="
& $py (Join-Path $root "scripts\depreciate.py")

Write-Host "`n== 校验主账本 =="
& (Join-Path $root ".venv\Scripts\bean-check.exe") (Join-Path $root "main.bean")

Write-Host "`n完成。推荐改用一键结账：scripts\close.ps1 -Month $Month -Stage all"
Write-Host "（extract → 审核 review\$Month.yaml → apply 并账 → close 月末计量与出表）"
