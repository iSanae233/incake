# 本地报表前端：http://127.0.0.1:5001
$env:PYTHONUTF8 = "1"
$root = Split-Path $PSScriptRoot -Parent
& (Join-Path $root ".venv\Scripts\python.exe") (Join-Path $root "scripts\webapp.py")
