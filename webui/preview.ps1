#requires -Version 5.1
<#
.SYNOPSIS
  build-gui Phase 1 离线静态预览启动脚本（Windows PowerShell 5.1+ / PowerShell 7+）。

.DESCRIPTION
  用本机 python -m http.server 在 127.0.0.1 启动本地静态服务（默认从 8765 起找空闲端口），
  然后打开 webui/preview.html。预览页通过 fetch 读取本地 labels/config/页面片段，
  因此必须通过本地静态服务打开（直接 file:// 打开会看到「请双击 preview.bat」提示）。
  不需要联网、不需要后端、不需要构建；关闭本窗口或按回车即停止预览服务。

.PARAMETER Port
  起始端口（默认 8765；被占用则顺延到下一个空闲端口）。

.PARAMETER NoOpen
  只启动服务、不自动打开浏览器（用于脚本/排查）。

.PARAMETER SelfTest
  启动服务并校验 preview.html / labels / config / 页面片段可访问（HTTP 200），随后自动停止服务并退出。

.PARAMETER Check
  打开预览前先运行 build-gui 根目录的 tools/check_ui.py 静态检查。

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\preview.ps1
  powershell -NoProfile -ExecutionPolicy Bypass -File .\preview.ps1 -SelfTest
  powershell -NoProfile -ExecutionPolicy Bypass -File .\preview.ps1 -NoOpen
#>
[CmdletBinding()]
param(
  [int]$Port = 8765,
  [switch]$NoOpen,
  [switch]$SelfTest,
  [switch]$Check
)

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$previewFile = Join-Path $here 'preview.html'
if (-not (Test-Path -LiteralPath $previewFile)) {
  Write-Host "[错误] 未找到预览页面: $previewFile"
  exit 1
}

function Test-PortFree {
  param([int]$TestPort)
  $listener = $null
  try {
    $listener = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $TestPort)
    $listener.Start()
    return $true
  } catch {
    return $false
  } finally {
    if ($listener) {
      try { $listener.Stop() } catch { }
    }
  }
}

function Find-Python {
  $cmd = Get-Command python -ErrorAction SilentlyContinue
  if ($cmd -and $cmd.Source) {
    return @{ File = $cmd.Source; Prefix = @() }
  }
  $py = Get-Command py -ErrorAction SilentlyContinue
  if ($py -and $py.Source) {
    return @{ File = $py.Source; Prefix = @('-3') }
  }
  return $null
}

function Wait-HttpReady {
  param([string]$Url, [int]$Attempts = 40)
  for ($i = 0; $i -lt $Attempts; $i++) {
    try {
      $resp = Invoke-WebRequest -UseBasicParsing -Uri $Url -TimeoutSec 2
      if ($resp.StatusCode -eq 200) {
        return $true
      }
    } catch {
      # 服务尚未就绪，稍后重试
    }
    Start-Sleep -Milliseconds 150
  }
  return $false
}

if ($Check) {
  $repoRoot = Split-Path -Parent $here
  $checkTool = Join-Path $repoRoot 'tools\check_ui.py'
  $pyInfoCheck = Find-Python
  if (-not (Test-Path -LiteralPath $checkTool)) {
    Write-Host "[错误] 未找到检查脚本: $checkTool"
    exit 1
  }
  if (-not $pyInfoCheck) {
    Write-Host "[错误] 未找到 python，无法运行静态检查"
    exit 1
  }
  Write-Host "[检查] python `"$checkTool`""
  & $pyInfoCheck.File @($pyInfoCheck.Prefix + @($checkTool))
  if ($LASTEXITCODE -ne 0) {
    Write-Host "[错误] 静态检查未通过（退出码 $LASTEXITCODE），已取消打开预览。"
    exit $LASTEXITCODE
  }
}

$pyInfo = Find-Python
if (-not $pyInfo) {
  Write-Host "[错误] 未找到 python，请先安装 Python 3 并加入 PATH。"
  if (-not $SelfTest) { Read-Host '按回车退出' | Out-Null }
  exit 1
}

# 从起始端口开始找一个空闲端口（本机回环）
$freePort = 0
for ($candidate = $Port; $candidate -lt ($Port + 30); $candidate++) {
  if (Test-PortFree -TestPort $candidate) {
    $freePort = $candidate
    break
  }
}
if ($freePort -eq 0) {
  Write-Host "[错误] 从端口 $Port 起连续 30 个端口都被占用，无法启动预览服务。"
  if (-not $SelfTest) { Read-Host '按回车退出' | Out-Null }
  exit 1
}

$serverArgs = @()
$serverArgs += $pyInfo.Prefix
$serverArgs += @('-m', 'http.server', '--bind', '127.0.0.1', '--directory', "`"$here`"", "$freePort")
$proc = Start-Process -FilePath $pyInfo.File -ArgumentList $serverArgs -PassThru -WindowStyle Hidden

$url = "http://127.0.0.1:$freePort/preview.html"
$ready = Wait-HttpReady -Url $url
if (-not $ready) {
  Write-Host "[错误] 预览服务启动失败（$url 无法访问）。"
  if ($proc -and -not $proc.HasExited) {
    try { Stop-Process -Id $proc.Id -Force } catch { }
  }
  if (-not $SelfTest) { Read-Host '按回车退出' | Out-Null }
  exit 1
}

if ($SelfTest) {
  $baseUrl = "http://127.0.0.1:$freePort/"
  $paths = @('preview.html', 'i18n/labels.zh-CN.json', 'config/ui.config.json', 'pages/build.html', 'js/actions.js', 'js/mock.js')
  $allOk = $true
  $results = @()
  foreach ($p in $paths) {
    try {
      $resp = Invoke-WebRequest -UseBasicParsing -Uri ($baseUrl + $p) -TimeoutSec 3
      if ($resp.StatusCode -eq 200) {
        $results += "[通过] $p -> HTTP 200 ($($resp.RawContentLength) 字节)"
      } else {
        $results += "[失败] $p -> HTTP $($resp.StatusCode)"
        $allOk = $false
      }
    } catch {
      $results += "[失败] $p -> $($_.Exception.Message)"
      $allOk = $false
    }
  }
  try { Stop-Process -Id $proc.Id -Force } catch { }
  Write-Host "=== build-gui preview.ps1 自测（端口 $freePort）==="
  $results | ForEach-Object { Write-Host $_ }
  if ($allOk) {
    Write-Host "结果: 通过（本地静态服务与预览资源可访问）"
    exit 0
  }
  Write-Host "结果: 失败"
  exit 1
}

Write-Host "[预览] 本地静态服务已启动: $url"
Write-Host "[预览] 对应目录: $here"
Write-Host "[预览] 改 styles/theme.css、i18n/labels.zh-CN.json 或 pages/*.html 后刷新浏览器即可看到变化。"
if (-not $NoOpen) {
  Start-Process -FilePath $url
}
Write-Host "[预览] 关闭本窗口或按回车停止预览服务（也可以直接按 Ctrl+C）。"
try {
  [void](Read-Host)
} finally {
  if ($proc -and -not $proc.HasExited) {
    try { Stop-Process -Id $proc.Id -Force } catch { }
  }
}
exit 0
