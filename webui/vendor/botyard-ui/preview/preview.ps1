#requires -Version 5.1
<#
.SYNOPSIS
  Botyard UI Common - 离线预览启动脚本（Windows PowerShell 5.1+ / PowerShell 7+）。

.DESCRIPTION
  一键用默认浏览器打开 preview/preview.html（file:// 直接打开，无需服务器/后端/构建）。
  可选 -Check 先运行共享静态检查 tools/check_ui.py，通过后再打开预览（需要本机 python）。

.EXAMPLE
  pwsh -File .\preview\preview.ps1
  pwsh -File .\preview\preview.ps1 -Check
#>
[CmdletBinding()]
param(
  [switch]$Check
)

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$html = Join-Path $here 'preview.html'
if (-not (Test-Path -LiteralPath $html)) {
  Write-Host "[错误] 未找到预览页面: $html"
  exit 1
}

if ($Check) {
  $tool = Join-Path (Split-Path -Parent $here) 'tools\check_ui.py'
  if (-not (Test-Path -LiteralPath $tool)) {
    Write-Host "[错误] 未找到检查脚本: $tool"
    exit 1
  }
  Write-Host "[检查] python `"$tool`" --ui-dir `"$here`""
  & python $tool --ui-dir $here
  if ($LASTEXITCODE -ne 0) {
    Write-Host "[错误] 静态检查未通过，已取消打开预览（退出码 $LASTEXITCODE）。"
    exit $LASTEXITCODE
  }
}

Write-Host "[预览] 打开: $html"
Start-Process -FilePath $html
exit 0
