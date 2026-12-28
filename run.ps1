$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$python = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $python) {
    Write-Host "没有找到 python，请先安装 Python 3.9+ 并勾选 Add to PATH" -ForegroundColor Red
    exit 1
}
& $python (Join-Path $PSScriptRoot "main.py") @args
exit $LASTEXITCODE
