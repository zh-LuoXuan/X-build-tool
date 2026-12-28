#requires -Version 5.1
<#
.SYNOPSIS
  Botyard UI Common - 打包脚本骨架（Windows / PowerShell，供 build-gui 与 EtherCAT Master 私有打包脚本 dot-source）。

.DESCRIPTION
  只提供两工具通用的打包基础设施函数：
    - 版本号读取 / 校验（SemVer）
    - 时间戳（本地 / UTC）
    - 产物命名与发布目录名
    - SHA256 计算、SHA256SUMS 生成与校验
    - 发布清单 manifest.json 生成
    - 旧版本归档备份与回退可用性检查
    - 通用参数 --ui-dir / --backend / --product / --version 解析

  本文件【不包含】PyInstaller / CMake / Inno Setup 等具体工具链构建命令、安装器、
  图标/版本资源等私有实现；这些由各工具自己的脚本完成。
  本文件不修改全局 git 配置、不启动 GUI/构建/网络操作。

  用法：
    # 查看帮助 / 自测（不会执行真实打包）
    pwsh -File scripts/package/common.ps1 -Help
    pwsh -File scripts/package/common.ps1 -SelfTest

    # 在私有打包脚本中 dot-source 后调用：
    . "$PSScriptRoot\..\botyard-ui-common\scripts\package\common.ps1"
    $ctx = Read-CommonPackageArgs -Arguments $args
    $name = Get-UiArtifactName -Product $ctx.Product -Version $ctx.Version -Os $ctx.Os -Arch $ctx.Arch -Ext 'exe'

.EXAMPLE
  pwsh -File .\scripts\package\common.ps1 -Help
  pwsh -File .\scripts\package\common.ps1 -SelfTest
#>
[CmdletBinding()]
param(
  [switch]$Help,
  [switch]$SelfTest
)

$script:UiPackageSchemaVersion = 1

function Show-UiPackageHelp {
  @'
Botyard UI Common - 打包脚本骨架（common.ps1）

用法：
  pwsh -File scripts/package/common.ps1 -Help       显示本帮助（安全，不打包）
  pwsh -File scripts/package/common.ps1 -SelfTest   运行基本自测（临时目录，不执行真实打包）
  在私有脚本中 dot-source 后调用下列函数（不直接运行本文件）：
    . <path>\common.ps1

通用参数约定（由私有打包脚本解析后传给公共函数）：
  --ui-dir <目录>     UI 源目录（如 webui 或 Master/ui；必须存在）
  --backend <路径>    后端入口/产物路径（由各工具私有脚本解释，如 main.py 或构建产物）
  --product <名称>    产品名（字母数字 . _ -，用于产物名/发布目录）
  --version <SemVer>  版本号（如 1.2.3、0.1.0-rc.1；也可用 -VersionFile 从 VERSION 读取）
  --os <win|linux>    目标平台（支持 windows/win/win32 别名；默认 win）
  --arch <x64|arm64|x86> 目标架构（支持 amd64/aarch64 别名；默认 x64）

主要函数：
  Test-UiVersion / Read-UiVersionFile / Resolve-UiVersion   版本号校验与读取
  Get-UiTimestamp [-Utc]                                    时间戳 yyyyMMdd-HHmmss
  Get-UiArtifactName -Product -Version [-Os] [-Arch] [-Ext] 产物命名 <product>-<version>-<os>-<arch>[.<ext>]
  Get-UiReleaseDirName -Product -Version [-Os] [-Arch]      发布目录名 <product>-<version>-<os>-<arch>
  Get-UiFileSha256 -Path                                    单文件 SHA256（小写 hex）
  Write-UiSha256Sums -Directory                             生成 SHA256SUMS（LF、UTF-8 无 BOM，排除自身与 manifest.json）
  Test-UiSha256Sums -Directory [-SumsFile] [-Quiet]         校验 SHA256SUMS 与文件一致
  Write-UiReleaseManifest -Directory ...                    生成 manifest.json（product/version/os/arch/timestamp/files）
  Backup-UiRelease -ReleaseDir -ArchiveRoot [-Timestamp]    复制归档发布目录到 archive/<name>-<timestamp>/ 并校验
  Find-UiArchives -ArchiveRoot -Product                     查找产品历史归档（按名称倒序）
  Test-UiRollbackReady -ArchiveRoot -Product [-Minimum 1]   回退检查：至少 N 个归档存在且 SHA256SUMS 校验通过
  Read-CommonPackageArgs -Arguments <string[]>              解析 --ui-dir/--backend/--product/--version 等通用参数

私有脚本推荐流程：
  1. 解析通用参数并校验（Read-CommonPackageArgs）
  2. 快照/静态检查 UI（snapshot_ui.py / check_ui.py）
  3. 调本工具私有构建命令生成产物（不放在共享脚本中）
  4. 将产物放入 release/<product>-<version>-<os>-<arch>/
  5. Write-UiSha256Sums -> Write-UiReleaseManifest -> Backup-UiRelease（同版本重打时先归档）
  6. Test-UiRollbackReady（发布前确认存在可回退旧版本）
'@ | Write-Host
}

function Test-UiVersion {
  param([AllowEmptyString()][string]$Version)
  if ([string]::IsNullOrWhiteSpace($Version)) { return $false }
  return ($Version.Trim() -match '^[0-9]+\.[0-9]+\.[0-9]+([-.][0-9A-Za-z.-]+)?$')
}

function Read-UiVersionFile {
  param([Parameter(Mandatory = $true)][string]$Path)
  if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
    throw "版本文件不存在: $Path"
  }
  $lines = @(Get-Content -LiteralPath $Path -Encoding UTF8)
  foreach ($line in $lines) {
    $trimmed = $line.Trim()
    if ($trimmed -ne '') {
      if (-not (Test-UiVersion -Version $trimmed)) {
        throw "版本文件内容不是合法版本号: '$trimmed'（$Path）"
      }
      return $trimmed
    }
  }
  throw "版本文件为空: $Path"
}

function Resolve-UiVersion {
  param(
    [AllowEmptyString()][string]$Version = '',
    [AllowEmptyString()][string]$VersionFile = ''
  )
  if (-not [string]::IsNullOrWhiteSpace($Version)) {
    if (-not (Test-UiVersion -Version $Version)) {
      throw "版本号不合法: '$Version'（需 SemVer，如 0.1.0 或 1.2.3-rc.1）"
    }
    return $Version.Trim()
  }
  if (-not [string]::IsNullOrWhiteSpace($VersionFile)) {
    return (Read-UiVersionFile -Path $VersionFile)
  }
  throw '需要提供 -Version 或 -VersionFile'
}

function Get-UiTimestamp {
  param([switch]$Utc)
  if ($Utc) {
    return [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss')
  }
  return (Get-Date).ToString('yyyyMMdd-HHmmss')
}

function Resolve-UiOs {
  param([AllowEmptyString()][string]$Os = 'win')
  $value = if ([string]::IsNullOrWhiteSpace($Os)) { 'win' } else { $Os.Trim().ToLowerInvariant() }
  switch ($value) {
    'win' { return 'win' }
    'windows' { return 'win' }
    'win32' { return 'win' }
    'win64' { return 'win' }
    'linux' { return 'linux' }
    'linux-x64' { return 'linux' }
    default { throw "不支持的 --os 值: '$Os'（支持 win/windows/linux）" }
  }
}

function Resolve-UiArch {
  param([AllowEmptyString()][string]$Arch = 'x64')
  $value = if ([string]::IsNullOrWhiteSpace($Arch)) { 'x64' } else { $Arch.Trim().ToLowerInvariant() }
  switch ($value) {
    'x64' { return 'x64' }
    'amd64' { return 'x64' }
    'x86_64' { return 'x64' }
    'arm64' { return 'arm64' }
    'aarch64' { return 'arm64' }
    'x86' { return 'x86' }
    'win32' { return 'x86' }
    default { throw "不支持的 --arch 值: '$Arch'（支持 x64/amd64/arm64/aarch64/x86）" }
  }
}

function Assert-UiProductName {
  param([Parameter(Mandatory = $true)][string]$Product)
  if ([string]::IsNullOrWhiteSpace($Product) -or ($Product -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]*$')) {
    throw "product 名称不合法: '$Product'（仅允许字母、数字、点、下划线、连字符）"
  }
}

function Get-UiArtifactName {
  param(
    [Parameter(Mandatory = $true)][string]$Product,
    [Parameter(Mandatory = $true)][string]$Version,
    [string]$Os = 'win',
    [string]$Arch = 'x64',
    [AllowEmptyString()][string]$Ext = ''
  )
  Assert-UiProductName -Product $Product
  if (-not (Test-UiVersion -Version $Version)) { throw "版本号不合法: '$Version'" }
  $osName = Resolve-UiOs -Os $Os
  $archName = Resolve-UiArch -Arch $Arch
  $base = "$($Product.Trim())-$($Version.Trim())-$osName-$archName"
  $cleanExt = $Ext.Trim().TrimStart('.')
  if ($cleanExt -ne '') {
    return "$base.$cleanExt"
  }
  return $base
}

function Get-UiReleaseDirName {
  param(
    [Parameter(Mandatory = $true)][string]$Product,
    [Parameter(Mandatory = $true)][string]$Version,
    [string]$Os = 'win',
    [string]$Arch = 'x64'
  )
  Assert-UiProductName -Product $Product
  if (-not (Test-UiVersion -Version $Version)) { throw "版本号不合法: '$Version'" }
  return "$($Product.Trim())-$($Version.Trim())-$(Resolve-UiOs -Os $Os)-$(Resolve-UiArch -Arch $Arch)"
}

function Get-UiFileSha256 {
  param([Parameter(Mandatory = $true)][string]$Path)
  if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
    throw "文件不存在: $Path"
  }
  return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Write-UiSha256Sums {
  param([Parameter(Mandatory = $true)][string]$Directory)
  if (-not (Test-Path -LiteralPath $Directory -PathType Container)) {
    throw "发布目录不存在: $Directory"
  }
  $root = (Resolve-Path -LiteralPath $Directory).Path
  $files = @(Get-ChildItem -LiteralPath $root -Recurse -File | Where-Object {
    $_.Name -ne 'SHA256SUMS' -and $_.Name -ne 'manifest.json'
  } | Sort-Object FullName)
  if ($files.Count -eq 0) {
    throw "目录中没有可计算 SHA256 的文件: $root"
  }
  $lines = New-Object System.Collections.Generic.List[string]
  foreach ($file in $files) {
    $rel = $file.FullName.Substring($root.Length)
    if ($rel.StartsWith('\') -or $rel.StartsWith('/')) { $rel = $rel.Substring(1) }
    $rel = $rel.Replace('\', '/')
    $hash = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    $lines.Add("$hash  $rel")
  }
  $sumsPath = Join-Path $root 'SHA256SUMS'
  $encoding = New-Object System.Text.UTF8Encoding($false)
  [System.IO.File]::WriteAllText($sumsPath, (($lines -join "`n") + "`n"), $encoding)
  return $sumsPath
}

function Test-UiSha256Sums {
  param(
    [Parameter(Mandatory = $true)][string]$Directory,
    [string]$SumsFile = 'SHA256SUMS',
    [switch]$Quiet
  )
  if (-not (Test-Path -LiteralPath $Directory -PathType Container)) {
    if (-not $Quiet) { Write-Host "[错误] 目录不存在: $Directory" }
    return $false
  }
  $root = (Resolve-Path -LiteralPath $Directory).Path
  $sumsPath = if ([System.IO.Path]::IsPathRooted($SumsFile)) { $SumsFile } else { Join-Path $root $SumsFile }
  if (-not (Test-Path -LiteralPath $sumsPath -PathType Leaf)) {
    if (-not $Quiet) { Write-Host "[错误] 缺少校验文件: $sumsPath" }
    return $false
  }
  $ok = $true
  $checked = 0
  foreach ($line in @(Get-Content -LiteralPath $sumsPath -Encoding UTF8)) {
    $trimmed = $line.Trim()
    if ($trimmed -eq '') { continue }
    if ($trimmed -notmatch '^([0-9a-fA-F]{64})\s{2}(.+)$') {
      if (-not $Quiet) { Write-Host "[错误] SHA256SUMS 行格式非法: $trimmed" }
      $ok = $false
      continue
    }
    $expected = $Matches[1].ToLowerInvariant()
    $rel = $Matches[2]
    $target = Join-Path $root ($rel -replace '/', '\')
    if (-not (Test-Path -LiteralPath $target -PathType Leaf)) {
      if (-not $Quiet) { Write-Host "[错误] 校验文件缺失: $rel" }
      $ok = $false
      continue
    }
    $actual = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $expected) {
      if (-not $Quiet) { Write-Host "[错误] SHA256 不一致: $rel" }
      $ok = $false
      continue
    }
    $checked++
  }
  if ($ok -and $checked -eq 0) {
    if (-not $Quiet) { Write-Host "[错误] SHA256SUMS 为空: $sumsPath" }
    return $false
  }
  return $ok
}

function Write-UiReleaseManifest {
  param(
    [Parameter(Mandatory = $true)][string]$Directory,
    [Parameter(Mandatory = $true)][string]$Product,
    [Parameter(Mandatory = $true)][string]$Version,
    [string]$Os = 'win',
    [string]$Arch = 'x64',
    [AllowEmptyString()][string]$Timestamp = '',
    [AllowEmptyString()][string]$Notes = ''
  )
  Assert-UiProductName -Product $Product
  if (-not (Test-UiVersion -Version $Version)) { throw "版本号不合法: '$Version'" }
  if (-not (Test-Path -LiteralPath $Directory -PathType Container)) {
    throw "发布目录不存在: $Directory"
  }
  $root = (Resolve-Path -LiteralPath $Directory).Path
  if ([string]::IsNullOrWhiteSpace($Timestamp)) { $Timestamp = Get-UiTimestamp -Utc }
  $fileEntries = @()
  $sumsPath = Join-Path $root 'SHA256SUMS'
  if (Test-Path -LiteralPath $sumsPath -PathType Leaf) {
    foreach ($line in @(Get-Content -LiteralPath $sumsPath -Encoding UTF8)) {
      if ($line -match '^([0-9a-fA-F]{64})\s{2}(.+)$') {
        $fileEntries += [ordered]@{
          name   = $Matches[2]
          sha256 = $Matches[1].ToLowerInvariant()
        }
      }
    }
  }
  $manifest = [ordered]@{
    schemaVersion = $script:UiPackageSchemaVersion
    product       = $Product.Trim()
    version       = $Version.Trim()
    os            = (Resolve-UiOs -Os $Os)
    arch          = (Resolve-UiArch -Arch $Arch)
    timestamp     = $Timestamp
    notes         = $Notes
    files         = $fileEntries
  }
  $manifestPath = Join-Path $root 'manifest.json'
  $json = $manifest | ConvertTo-Json -Depth 6
  $encoding = New-Object System.Text.UTF8Encoding($false)
  [System.IO.File]::WriteAllText($manifestPath, $json + "`n", $encoding)
  return $manifestPath
}

function Backup-UiRelease {
  param(
    [Parameter(Mandatory = $true)][string]$ReleaseDir,
    [Parameter(Mandatory = $true)][string]$ArchiveRoot,
    [AllowEmptyString()][string]$Timestamp = ''
  )
  if (-not (Test-Path -LiteralPath $ReleaseDir -PathType Container)) {
    throw "发布目录不存在: $ReleaseDir"
  }
  $src = (Resolve-Path -LiteralPath $ReleaseDir).Path
  if ([string]::IsNullOrWhiteSpace($Timestamp)) { $Timestamp = Get-UiTimestamp }
  if (-not (Test-Path -LiteralPath $ArchiveRoot -PathType Container)) {
    New-Item -ItemType Directory -Force -Path $ArchiveRoot | Out-Null
  }
  $archiveBase = (Resolve-Path -LiteralPath $ArchiveRoot).Path
  $name = Split-Path -Leaf $src
  $target = Join-Path $archiveBase "$name-$Timestamp"
  $suffix = 2
  while (Test-Path -LiteralPath $target) {
    $target = Join-Path $archiveBase "$name-$Timestamp-$suffix"
    $suffix++
  }
  Copy-Item -LiteralPath $src -Destination $target -Recurse -Force
  $srcFiles = @(Get-ChildItem -LiteralPath $src -Recurse -File)
  $dstFiles = @(Get-ChildItem -LiteralPath $target -Recurse -File)
  $srcBytes = [int64]0
  foreach ($f in $srcFiles) { $srcBytes += [int64]$f.Length }
  $dstBytes = [int64]0
  foreach ($f in $dstFiles) { $dstBytes += [int64]$f.Length }
  if ($srcFiles.Count -ne $dstFiles.Count -or $srcBytes -ne $dstBytes) {
    Remove-Item -LiteralPath $target -Recurse -Force -ErrorAction SilentlyContinue
    throw "归档校验失败：文件数或大小不一致（源 $($srcFiles.Count) 个/$srcBytes 字节，归档 $($dstFiles.Count) 个/$dstBytes 字节）"
  }
  return $target
}

function Find-UiArchives {
  param(
    [Parameter(Mandatory = $true)][string]$ArchiveRoot,
    [Parameter(Mandatory = $true)][string]$Product
  )
  if (-not (Test-Path -LiteralPath $ArchiveRoot -PathType Container)) { return @() }
  $pattern = "$Product-*"
  return @(Get-ChildItem -LiteralPath $ArchiveRoot -Directory |
    Where-Object { $_.Name -like $pattern } |
    Sort-Object Name -Descending)
}

function Test-UiRollbackReady {
  param(
    [Parameter(Mandatory = $true)][string]$ArchiveRoot,
    [Parameter(Mandatory = $true)][string]$Product,
    [int]$Minimum = 1,
    [switch]$Quiet
  )
  $archives = @(Find-UiArchives -ArchiveRoot $ArchiveRoot -Product $Product)
  $valid = @()
  foreach ($archive in $archives) {
    if (Test-UiSha256Sums -Directory $archive.FullName -Quiet) {
      $valid += $archive
    }
  }
  if ($valid.Count -lt $Minimum) {
    if (-not $Quiet) {
      Write-Host "[回退检查] 失败：可用归档 $($valid.Count) 个，少于要求 $Minimum 个（$ArchiveRoot / $Product）"
    }
    return $false
  }
  if (-not $Quiet) {
    Write-Host "[回退检查] 通过：可用归档 $($valid.Count) 个（最新：$($valid[0].Name)）"
  }
  return $true
}

function Read-CommonPackageArgs {
  param(
    [string[]]$Arguments = @(),
    [string]$DefaultOs = 'win',
    [string]$DefaultArch = 'x64'
  )
  $values = @{
    'ui-dir'  = $null
    'backend' = $null
    'product' = $null
    'version' = $null
    'os'      = $DefaultOs
    'arch'    = $DefaultArch
  }
  $i = 0
  while ($i -lt $Arguments.Count) {
    $arg = [string]$Arguments[$i]
    if ($arg -match '^--(ui-dir|backend|product|version|os|arch)=(.*)$') {
      $key = $Matches[1]
      $val = $Matches[2]
    }
    elseif ($arg -match '^--(ui-dir|backend|product|version|os|arch)$') {
      $key = $Matches[1]
      if ($i + 1 -ge $Arguments.Count) {
        throw "参数 --$key 缺少取值"
      }
      $i++
      $val = [string]$Arguments[$i]
    }
    else {
      throw "未知参数: $arg（支持 --ui-dir/--backend/--product/--version/--os/--arch）"
    }
    $values[$key] = $val
    $i++
  }
  foreach ($required in @('ui-dir', 'backend', 'product', 'version')) {
    if ([string]::IsNullOrWhiteSpace([string]$values[$required])) {
      throw "缺少必需参数 --$required"
    }
  }
  if (-not (Test-UiVersion -Version ([string]$values['version']))) {
    throw "版本号不合法: '$($values['version'])'"
  }
  if (-not (Test-Path -LiteralPath ([string]$values['ui-dir']) -PathType Container)) {
    throw "UI 目录不存在: $($values['ui-dir'])"
  }
  Assert-UiProductName -Product ([string]$values['product'])
  return @{
    UiDir   = (Resolve-Path -LiteralPath ([string]$values['ui-dir'])).Path
    Backend = [string]$values['backend']
    Product = ([string]$values['product']).Trim()
    Version = ([string]$values['version']).Trim()
    Os      = (Resolve-UiOs -Os ([string]$values['os']))
    Arch    = (Resolve-UiArch -Arch ([string]$values['arch']))
  }
}

function Invoke-UiPackageSelfTest {
  Write-Host '=== common.ps1 自测（临时目录，不执行真实打包） ==='
  $script:UiSelfTestPassed = 0
  $script:UiSelfTestTotal = 0
  $failures = New-Object System.Collections.Generic.List[string]

  function Invoke-UiCheck {
    param([string]$Name, [scriptblock]$Body)
    $script:UiSelfTestTotal++
    try {
      & $Body
      $script:UiSelfTestPassed++
      Write-Host "[通过] $Name"
    }
    catch {
      $failures.Add("$Name : $($_.Exception.Message)")
      Write-Host "[失败] $Name : $($_.Exception.Message)"
    }
  }

  Invoke-UiCheck '版本号校验与读取' {
    if (-not (Test-UiVersion -Version '1.2.3')) { throw '1.2.3 应合法' }
    if (-not (Test-UiVersion -Version '0.1.0-rc.1')) { throw '0.1.0-rc.1 应合法' }
    if (Test-UiVersion -Version '1.2') { throw '1.2 应不合法' }
    if (Test-UiVersion -Version '') { throw '空版本应不合法' }
    $tmp = Join-Path ([System.IO.Path]::GetTempPath()) ('ui_pkg_selftest_' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    try {
      $vf = Join-Path $tmp 'VERSION'
      [System.IO.File]::WriteAllText($vf, "1.4.0`n", (New-Object System.Text.UTF8Encoding($false)))
      $read = Read-UiVersionFile -Path $vf
      if ($read -ne '1.4.0') { throw "读取 VERSION 失败: $read" }
      if ((Resolve-UiVersion -Version '2.0.0') -ne '2.0.0') { throw 'Resolve-UiVersion -Version 失败' }
    }
    finally {
      Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
  }

  Invoke-UiCheck '产物命名与发布目录名' {
    $artifact = Get-UiArtifactName -Product 'BotyardBuildTool' -Version '1.2.3' -Os 'windows' -Arch 'amd64' -Ext '.exe'
    if ($artifact -ne 'BotyardBuildTool-1.2.3-win-x64.exe') { throw "产物名异常: $artifact" }
    $dir = Get-UiReleaseDirName -Product 'BotyardBuildTool' -Version '1.2.3' -Os 'linux' -Arch 'arm64'
    if ($dir -ne 'BotyardBuildTool-1.2.3-linux-arm64') { throw "发布目录名异常: $dir" }
    $noExt = Get-UiArtifactName -Product 'botyard_master_gui' -Version '0.9.1' -Os 'win' -Arch 'x64'
    if ($noExt -ne 'botyard_master_gui-0.9.1-win-x64') { throw "无扩展名产物名异常: $noExt" }
  }

  Invoke-UiCheck 'SHA256SUMS / manifest / 归档 / 回退检查' {
    $tmp = Join-Path ([System.IO.Path]::GetTempPath()) ('ui_pkg_selftest_' + [guid]::NewGuid().ToString('N'))
    try {
      $release = Join-Path $tmp 'release\Demo-1.2.3-win-x64'
      $archiveRoot = Join-Path $tmp 'archive'
      New-Item -ItemType Directory -Force -Path $release | Out-Null
      [System.IO.File]::WriteAllText((Join-Path $release 'demo.exe'), 'binary-payload', (New-Object System.Text.UTF8Encoding($false)))
      [System.IO.File]::WriteAllText((Join-Path $release 'readme.txt'), "demo`n", (New-Object System.Text.UTF8Encoding($false)))
      $sums = Write-UiSha256Sums -Directory $release
      if (-not (Test-Path -LiteralPath $sums -PathType Leaf)) { throw '未生成 SHA256SUMS' }
      $sumLines = @(Get-Content -LiteralPath $sums -Encoding UTF8 | Where-Object { $_.Trim() -ne '' })
      if ($sumLines.Count -ne 2) { throw "SHA256SUMS 行数异常: $($sumLines.Count)" }
      if (-not (Test-UiSha256Sums -Directory $release -Quiet)) { throw 'SHA256SUMS 初始校验应通过' }
      $manifestPath = Write-UiReleaseManifest -Directory $release -Product 'Demo' -Version '1.2.3' -Os 'win' -Arch 'x64' -Timestamp '20260101-000000' -Notes 'self-test'
      $manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
      if ($manifest.product -ne 'Demo' -or $manifest.version -ne '1.2.3' -or @($manifest.files).Count -ne 2) {
        throw 'manifest.json 内容不符合预期'
      }
      $archive = Backup-UiRelease -ReleaseDir $release -ArchiveRoot $archiveRoot -Timestamp '20260101-000000'
      if (-not (Test-Path -LiteralPath (Join-Path $archive 'demo.exe') -PathType Leaf)) { throw '归档缺少文件' }
      if (-not (Test-UiSha256Sums -Directory $archive -Quiet)) { throw '归档 SHA256SUMS 校验应通过' }
      if (-not (Test-UiRollbackReady -ArchiveRoot $archiveRoot -Product 'Demo' -Minimum 1 -Quiet)) { throw '回退检查应通过' }
      if (Test-UiRollbackReady -ArchiveRoot $archiveRoot -Product 'NoSuchProduct' -Minimum 1 -Quiet) { throw '不存在产品回退检查应失败' }
      # 篡改文件后校验应失败
      [System.IO.File]::WriteAllText((Join-Path $release 'demo.exe'), 'tampered', (New-Object System.Text.UTF8Encoding($false)))
      if (Test-UiSha256Sums -Directory $release -Quiet) { throw '篡改文件后 SHA256SUMS 校验应失败' }
    }
    finally {
      Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
  }

  Invoke-UiCheck '通用参数 --ui-dir/--backend/--product/--version' {
    $tmp = Join-Path ([System.IO.Path]::GetTempPath()) ('ui_pkg_selftest_' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    try {
      $ctx = Read-CommonPackageArgs -Arguments @('--ui-dir', $tmp, '--backend', 'backend/main.py', '--product', 'Demo', '--version', '1.2.3')
      if ($ctx.Product -ne 'Demo' -or $ctx.Version -ne '1.2.3' -or $ctx.Backend -ne 'backend/main.py') { throw '参数解析结果异常' }
      if ($ctx.Os -ne 'win' -or $ctx.Arch -ne 'x64') { throw '默认 os/arch 异常' }
      $ctx2 = Read-CommonPackageArgs -Arguments @("--ui-dir=$tmp", '--backend=run.sh', '--product=Demo2', '--version=2.0.0', '--os=linux', '--arch=aarch64')
      if ($ctx2.Os -ne 'linux' -or $ctx2.Arch -ne 'arm64') { throw '等号形式参数解析异常' }
      $threw = $false
      try { Read-CommonPackageArgs -Arguments @('--ui-dir', $tmp, '--backend', 'x', '--product', 'Demo', '--version', 'bad') | Out-Null }
      catch { $threw = $true }
      if (-not $threw) { throw '非法版本应抛错' }
    }
    finally {
      Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
  }

  Write-Host "自测结果: $($script:UiSelfTestPassed)/$($script:UiSelfTestTotal) 通过"
  if ($failures.Count -gt 0) {
    Write-Host '自测失败项:'
    foreach ($failure in $failures) { Write-Host "  - $failure" }
  }
  return ($script:UiSelfTestPassed -eq $script:UiSelfTestTotal)
}

$UiPackageDotSourced = ($MyInvocation.InvocationName -eq '.')
if ($Help) {
  Show-UiPackageHelp
  if ($UiPackageDotSourced) { return }
  exit 0
}
if ($SelfTest) {
  $selfTestOk = Invoke-UiPackageSelfTest
  if ($UiPackageDotSourced) { return }
  if ($selfTestOk) { exit 0 }
  exit 1
}
if (-not $UiPackageDotSourced) {
  Show-UiPackageHelp
  exit 0
}
