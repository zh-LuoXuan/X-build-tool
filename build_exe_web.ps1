#requires -Version 5.1
<#
.SYNOPSIS
  打包 X-build-tool（HTML/Web 版）：生成单文件 exe、Windows 安装包与免安装软件包（zip）。

.DESCRIPTION
  产物统一输出到 release/<product>-<version>-<os>-<arch>/：
    - <product>-<version>-<os>-<arch>.exe         单文件可执行程序（与同目录 products.json 一起直接运行）
    - <product>-<version>-<os>-<arch>-Setup.exe   安装包（按当前用户安装，写入开始菜单/桌面快捷方式与卸载项）
    - <product>-<version>-<os>-<arch>.zip         软件包（免安装，解压后直接运行 exe）
    - products.json / README.md / release-notes.md / SHA256SUMS / manifest.json

  构建流程：
    1. 静态检查（tools/check_ui.py、tools/build_preview_bundle.py --check）；
    2. PyInstaller 把 web_main.py + webui/ + tools/setup/toolchain.lock.json 打成单文件 exe；
    3. 换 Medium 完整性标签（本机工具目录带 Low 标签：
       仓库内打包 -> 复制到上级 Medium 目录继承标签 -> 同卷 Move 到 release/ 保留标签）；
    4. 用同一份已换标签的 exe 生成 zip 软件包和 Inno Setup 安装包；
    5. 校验 SHA256、manifest、回退归档，并对 zip/安装包做一次真实的 --web-smoke 验证。

  参数完全兼容 webui/vendor/botyard-ui/scripts/package/common.ps1 的通用参数：
    --ui-dir <目录>      默认 webui/
    --backend <路径>     默认 web_main.py
    --product <名称>     默认 X-build-tool
    --version <SemVer>   默认读取 buildgui/__init__.py 的 __version__
    --os <win>           仅支持 Windows（默认 win）
    --arch <x64>         仅支持 x64（默认 x64）

  其他开关：
    -SkipVerify     跳过最后的 zip 解压/安装包静默安装自检
    -Reinstall      重建 .venv-exe 打包用虚拟环境

  依赖：Python 3.13（py 启动器）、网络（首次自动下载 PyInstaller / Inno Setup 6.7.3）。
  Inno Setup 会按当前用户静默安装到 %LOCALAPPDATA%\botyard-build-tools\innosetup-6.7.3
  （不弹 UAC；也可用环境变量 BOTYARD_INNO_ISCC 指向已有的 ISCC.exe 跳过自动安装）。

.EXAMPLE
  pwsh -File .\build_exe_web.ps1
  pwsh -File .\build_exe_web.ps1 --version 1.1.0
  pwsh -File .\build_exe_web.ps1 --ui-dir webui --backend web_main.py --product X-build-tool --version 1.1.0
  pwsh -File .\build_exe_web.ps1 -SkipVerify
#>
param(
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest,
    [switch]$SkipVerify,
    [switch]$Reinstall
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

# 打包公共函数使用仓库内置副本（webui/vendor/botyard-ui/scripts/package/common.ps1），
# 满足“不读取、不依赖仓库外部目录”的自包含约定；这里只用它做参数解析/版本/哈希/归档。
$common = Join-Path $PSScriptRoot 'webui\vendor\botyard-ui\scripts\package\common.ps1'
if (-not (Test-Path -LiteralPath $common -PathType Leaf)) {
    throw "缺少打包公共脚本：$common"
}
. $common

function Get-RepoVersion {
    # 版本号唯一来源：buildgui/__init__.py 的 __version__（与 About 页/接口版本同步）
    $init = Join-Path $PSScriptRoot 'buildgui\__init__.py'
    if (-not (Test-Path -LiteralPath $init -PathType Leaf)) {
        throw "缺少版本文件：$init"
    }
    $line = Select-String -LiteralPath $init -Pattern '^\s*__version__\s*=\s*"([^"]+)"' |
        Select-Object -First 1
    if (-not $line) {
        throw '无法从 buildgui/__init__.py 读取 __version__，请用 --version 显式指定'
    }
    $value = $line.Matches[0].Groups[1].Value
    if (-not (Test-UiVersion -Version $value)) {
        throw "buildgui/__init__.py 中的版本号不合法：'$value'"
    }
    return $value
}

function Test-ArgPresent {
    param([string[]]$Arguments, [string]$Name)
    foreach ($arg in $Arguments) {
        if ($arg -eq "--$Name" -or $arg -like "--$Name=*") { return $true }
    }
    return $false
}

function Invoke-WebSmoke {
    # 打包后的 exe 是 --windowed（无控制台），用 Start-Process 拿真实退出码；
    # --web-smoke 自带临时状态目录，不会写真实 .gui-state.json / products.json。
    param([Parameter(Mandatory = $true)][string]$ExePath)
    $folder = Split-Path -Path $ExePath -Parent
    $proc = Start-Process -FilePath $ExePath -ArgumentList '--web-smoke' `
        -WorkingDirectory $folder -PassThru -Wait
    return $proc.ExitCode
}

function Get-InnoIscc {
    # 查找或自动准备 Inno Setup 的 ISCC.exe。
    # 官方安装包按当前用户装到 %LOCALAPPDATA%\botyard-build-tools\innosetup-6.7.3，
    # 不改系统 Program Files、不需要管理员；校验 SHA256 固定版本，保证可复现。
    if ($env:BOTYARD_INNO_ISCC -and (Test-Path -LiteralPath $env:BOTYARD_INNO_ISCC -PathType Leaf)) {
        return $env:BOTYARD_INNO_ISCC
    }
    $innoVersion = '6.7.3'
    $pf = [Environment]::GetEnvironmentVariable('ProgramFiles')
    $pf86 = [Environment]::GetEnvironmentVariable('ProgramFiles(x86)')
    $candidates = New-Object System.Collections.Generic.List[string]
    $candidates.Add((Join-Path $env:LOCALAPPDATA "botyard-build-tools\innosetup-$innoVersion\ISCC.exe"))
    if ($pf86) { $candidates.Add((Join-Path $pf86 'Inno Setup 6\ISCC.exe')) }
    if ($pf) { $candidates.Add((Join-Path $pf 'Inno Setup 6\ISCC.exe')) }
    $candidates.Add((Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'))
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            return $candidate
        }
    }
    $url = 'https://github.com/jrsoftware/issrc/releases/download/is-6_7_3/innosetup-6.7.3.exe'
    $expected = '9c73c3bae7ed48d44112a0f48e66742c00090bdb5bef71d9d3c056c66e97b732'
    $cacheDir = Join-Path $env:LOCALAPPDATA "botyard-build-tools\innosetup-$innoVersion"
    $iscc = Join-Path $cacheDir 'ISCC.exe'
    if (Test-Path -LiteralPath $iscc -PathType Leaf) { return $iscc }
    Write-Host "未找到 Inno Setup，自动下载官方 $innoVersion（按当前用户安装到 $cacheDir）…"
    $download = Join-Path $env:TEMP "innosetup-$innoVersion.exe"
    $needDownload = $true
    if (Test-Path -LiteralPath $download -PathType Leaf) {
        $cachedHash = (Get-FileHash -LiteralPath $download -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($cachedHash -eq $expected) { $needDownload = $false }
    }
    if ($needDownload) {
        Invoke-WebRequest -Uri $url -OutFile $download -UseBasicParsing
        $actual = (Get-FileHash -LiteralPath $download -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actual -ne $expected) {
            throw "Inno Setup 安装程序 SHA256 不匹配：期望 $expected，实际 $actual"
        }
    }
    New-Item -ItemType Directory -Force -Path $cacheDir | Out-Null
    $install = Start-Process -FilePath $download -ArgumentList @(
        '/CURRENTUSER', '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART',
        "/DIR=$cacheDir", '/NOICONS'
    ) -Wait -PassThru
    if ($install.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $iscc -PathType Leaf)) {
        throw "Inno Setup 自动安装失败（退出码 $($install.ExitCode)）"
    }
    return $iscc
}

# ---------------------------------------------------------------- 参数解析

$argList = New-Object System.Collections.Generic.List[string]
foreach ($item in @($Rest)) {
    if ($null -ne $item -and [string]$item -ne '') { $argList.Add([string]$item) }
}
$defaultArgs = [ordered]@{
    'ui-dir'  = (Join-Path $PSScriptRoot 'webui')
    'backend' = (Join-Path $PSScriptRoot 'web_main.py')
    'product' = 'X-build-tool'
    'version' = (Get-RepoVersion)
}
foreach ($key in $defaultArgs.Keys) {
    if (-not (Test-ArgPresent -Arguments $argList.ToArray() -Name $key)) {
        $argList.Add("--$key")
        $argList.Add([string]$defaultArgs[$key])
    }
}
$ctx = Read-CommonPackageArgs -Arguments $argList.ToArray()

# 当前只支持 Windows x64 打包（安装包脚本/图标资源/平台命名都按 win-x64 固定）
if ($ctx.Os -ne 'win') {
    throw "build_exe_web.ps1 只支持 Windows 打包（--os win），收到 --os $($ctx.Os)"
}
if ($ctx.Arch -ne 'x64') {
    throw "build_exe_web.ps1 只支持 x64 架构（--arch x64），收到 --arch $($ctx.Arch)"
}
$backendPath = $ctx.Backend
if (-not [System.IO.Path]::IsPathRooted($backendPath)) {
    $backendPath = Join-Path $PSScriptRoot $backendPath
}
$backendPath = [System.IO.Path]::GetFullPath($backendPath)
if (-not (Test-Path -LiteralPath $backendPath -PathType Leaf)) {
    throw "后端入口不存在：$backendPath"
}

$productsJson = Join-Path $PSScriptRoot 'products.json'
$readmeFile = Join-Path $PSScriptRoot 'README.md'
$lockFile = Join-Path $PSScriptRoot 'tools\setup\toolchain.lock.json'
# 品牌图标（由 tools/make_icon.py 生成）：同时用于 favicon、exe 图标与安装包图标
$iconFile = Join-Path $PSScriptRoot 'webui\assets\app-icon.ico'
foreach ($required in @($productsJson, $readmeFile, $lockFile, $iconFile)) {
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) {
        throw "打包缺少必需文件：$required"
    }
}

Write-Host "打包配置：product=$($ctx.Product) version=$($ctx.Version) os=$($ctx.Os) arch=$($ctx.Arch)"
Write-Host "  ui-dir=$($ctx.UiDir)"
Write-Host "  backend=$backendPath"

# ---------------------------------------------------------------- 1. 静态检查

Write-Host '[1/5] 静态检查与预览数据包同步…'
$sysPython = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $sysPython) {
    throw '未找到 python 命令，无法运行 UI 检查与打包脚本'
}
& $sysPython (Join-Path $PSScriptRoot 'tools\build_preview_bundle.py') --check
if ($LASTEXITCODE -ne 0) {
    throw 'webui/js/preview-bundle.js 与源不同步：请先运行 python tools/build_preview_bundle.py'
}
& $sysPython (Join-Path $PSScriptRoot 'tools\check_ui.py') --ui-dir $ctx.UiDir
if ($LASTEXITCODE -ne 0) {
    throw 'UI 静态检查未通过（tools/check_ui.py）'
}

# ---------------------------------------------------------------- 2. PyInstaller 单文件 exe

Write-Host '[2/5] PyInstaller 生成 Web 版单文件 exe…'
$venv = Join-Path $PSScriptRoot '.venv-exe'
$venvPython = Join-Path $venv 'Scripts\python.exe'
if ($Reinstall -and (Test-Path -LiteralPath $venv)) {
    Remove-Item -LiteralPath $venv -Recurse -Force
}
if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
    Write-Host "创建打包用 venv：$venv"
    & py -3.13 -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw '创建打包用 venv 失败（需要 py -3.13）' }
}
& $venvPython -c 'import PyInstaller' 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host '安装 PyInstaller…'
    & $venvPython -m pip install --disable-pip-version-check --quiet --upgrade pip pyinstaller
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller 安装失败（检查网络）' }
}

$stage = Join-Path $PSScriptRoot '.build\web-stage'
$work = Join-Path $PSScriptRoot '.build\web-work'
$spec = Join-Path $PSScriptRoot '.build\web-spec'
foreach ($folder in @($stage, $work, $spec)) {
    if (Test-Path -LiteralPath $folder) {
        Remove-Item -LiteralPath $folder -Recurse -Force
    }
    New-Item -ItemType Directory -Force -Path $folder | Out-Null
}
$uiData = "$($ctx.UiDir);webui"
$toolsData = "$(Join-Path $PSScriptRoot 'tools\setup');tools\setup"
$pyArgs = @(
    '--noconfirm', '--clean', '--onefile', '--windowed',
    '--name', $ctx.Product,
    # exe 图标（文件资源管理器/任务栏/快捷方式）；未传 --icon 时 PyInstaller 会用默认图标
    '--icon', $iconFile,
    '--distpath', $stage,
    '--workpath', $work,
    '--specpath', $spec,
    '--exclude-module', 'tkinter',
    '--exclude-module', '_tkinter',
    '--exclude-module', 'tkinterdnd2',
    '--add-data', $uiData,
    '--add-data', $toolsData,
    $backendPath
)
& $venvPython -m PyInstaller @pyArgs
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller 打包失败' }
$stagedExe = Join-Path $stage ($ctx.Product + '.exe')
if (-not (Test-Path -LiteralPath $stagedExe -PathType Leaf)) {
    throw "PyInstaller 未生成 $stagedExe"
}

# ---------------------------------------------------------------- 3. 换标签 + 软件包/安装包

Write-Host '[3/5] 换 Medium 完整性标签并生成软件包 / 安装包…'

# 本机工具目录 E:\Botyard-hand\X-build-tool 带 Low 完整性标签（见 README），
# 在目录内生成的 exe 也会继承 Low，运行时写盘会被拒。因此打包流程是：
# 工作区内打包 -> 复制到同卷上级的 Medium 中转目录（新文件继承 Medium）-> 同卷 Move
# 到 release/ 时保留文件自己的标签，最终发布产物为 Medium。
$relabel = Join-Path (Split-Path $PSScriptRoot -Parent) '.botyard-relabel'
if (Test-Path -LiteralPath $relabel) {
    Remove-Item -LiteralPath $relabel -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $relabel | Out-Null
$relabelAcl = (& icacls $relabel 2>&1) -join "`n"
if ($relabelAcl -match 'Low Mandatory Level') {
    throw "中转目录仍带 Low 完整性标签，无法给产物换标签：$relabel"
}
$relabeledExe = Join-Path $relabel ($ctx.Product + '.exe')
Copy-Item -LiteralPath $stagedExe -Destination $relabeledExe -Force
if ((Get-UiFileSha256 -Path $stagedExe) -ne (Get-UiFileSha256 -Path $relabeledExe)) {
    throw '换标签复制后 exe 哈希不一致'
}
$exeAcl = (& icacls $relabeledExe 2>&1) -join "`n"
if ($exeAcl -match 'Low Mandatory Level') {
    throw "换标签失败：$relabeledExe 仍带 Low 完整性标签"
}

# 安装包/软件包共用的程序目录（Medium 标签）：exe + 默认产品清单 + 说明 + 工具链锁表
$appStage = Join-Path $relabel 'app'
New-Item -ItemType Directory -Force -Path (Join-Path $appStage 'tools\setup') | Out-Null
Copy-Item -LiteralPath $relabeledExe -Destination (Join-Path $appStage ($ctx.Product + '.exe'))
Copy-Item -LiteralPath $productsJson -Destination (Join-Path $appStage 'products.json')
Copy-Item -LiteralPath $readmeFile -Destination (Join-Path $appStage 'README.md')
Copy-Item -LiteralPath $lockFile -Destination (Join-Path $appStage 'tools\setup\toolchain.lock.json')

Write-Host '  运行打包后 exe 的 --web-smoke 自检…'
$smokeCode = Invoke-WebSmoke -ExePath (Join-Path $appStage ($ctx.Product + '.exe'))
if ($smokeCode -ne 0) {
    throw "打包后的 exe --web-smoke 失败（退出码 $smokeCode）"
}

# 免安装软件包：zip 内保留 X-build-tool/ 顶层目录，解压后 exe 与 products.json 同级
$zipName = Get-UiArtifactName -Product $ctx.Product -Version $ctx.Version -Os $ctx.Os -Arch $ctx.Arch -Ext 'zip'
$zipPath = Join-Path $relabel $zipName
$portableRoot = Join-Path $relabel 'ziproot'
$portableDir = Join-Path $portableRoot $ctx.Product
New-Item -ItemType Directory -Force -Path $portableDir | Out-Null
Copy-Item -Path (Join-Path $appStage '*') -Destination $portableDir -Recurse -Force
Compress-Archive -Path $portableDir -DestinationPath $zipPath -CompressionLevel Optimal -Force
if (-not (Test-Path -LiteralPath $zipPath -PathType Leaf)) {
    throw "生成软件包失败：$zipPath"
}

# 安装包：Inno Setup 脚本在 tools/installer/，中文语言文件随仓库维护，离线可编译
$iscc = Get-InnoIscc
$issPath = Join-Path $PSScriptRoot 'tools\installer\X-build-tool.iss'
$chineseIsl = Join-Path $PSScriptRoot 'tools\installer\ChineseSimplified.isl'
foreach ($file in @($issPath, $chineseIsl)) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
        throw "缺少安装包脚本资源：$file"
    }
}
$versionMatch = [regex]::Match($ctx.Version, '^(\d+)\.(\d+)\.(\d+)')
if (-not $versionMatch.Success) {
    throw "版本号无法转换为 Windows 四段版本：$($ctx.Version)"
}
$versionQuad = "$($versionMatch.Groups[1].Value).$($versionMatch.Groups[2].Value).$($versionMatch.Groups[3].Value).0"
$setupBase = (Get-UiArtifactName -Product $ctx.Product -Version $ctx.Version -Os $ctx.Os -Arch $ctx.Arch) + '-Setup'
$setupPath = Join-Path $relabel ($setupBase + '.exe')
& $iscc "/DProductName=$($ctx.Product)" "/DMyAppVersion=$($ctx.Version)" "/DVersionQuad=$versionQuad" `
    "/DSourceDir=$appStage" "/DOutputDir=$relabel" "/DOutputBaseFilename=$setupBase" `
    "/DChineseIsl=$chineseIsl" "/DIconFile=$iconFile" $issPath
if ($LASTEXITCODE -ne 0) { throw 'Inno Setup 编译安装包失败' }
if (-not (Test-Path -LiteralPath $setupPath -PathType Leaf)) {
    throw "未生成安装包：$setupPath"
}

# ---------------------------------------------------------------- 4. 发布目录

Write-Host '[4/5] 组装 release 发布目录…'
$releaseRoot = Join-Path $PSScriptRoot 'release'
$releaseDirName = Get-UiReleaseDirName -Product $ctx.Product -Version $ctx.Version -Os $ctx.Os -Arch $ctx.Arch
$releaseDir = Join-Path $releaseRoot $releaseDirName
$archiveRoot = Join-Path $releaseRoot 'archive'

# 预检：release 目录里的 exe 正在运行时文件被占用，先归档后删除会中途失败留下半成品；
# 因此在动手前统一检查所有可执行路径落在 release 目录下的进程，提示先关闭再重新打包。
$releasePrefix = [System.IO.Path]::GetFullPath($releaseDir).TrimEnd('\') + '\'
$running = @()
try {
    $running = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        $_.ExecutablePath -and
        $_.ExecutablePath.StartsWith($releasePrefix, [System.StringComparison]::OrdinalIgnoreCase)
    })
} catch {
    $running = @()
}
if ($running.Count -gt 0) {
    $pids = ($running | Select-Object -ExpandProperty ProcessId) -join ', '
    throw "release 中的程序正在运行（PID: $pids），请先关闭后再重新打包：$releaseDir"
}

$hadPrevious = $false
if (Test-Path -LiteralPath $releaseDir -PathType Container) {
    Write-Host "  发现同版本发布目录，先归档再重建：$releaseDir"
    $archived = Backup-UiRelease -ReleaseDir $releaseDir -ArchiveRoot $archiveRoot
    Write-Host "  已归档：$archived"
    $hadPrevious = $true
    Remove-Item -LiteralPath $releaseDir -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $releaseDir | Out-Null

# 同卷 Move 保留文件自己的 Medium 标签（不被 release/ 的 Low 继承降权）
# 发布目录同时包含三个产物 + 配套文件：
#   1) <product>-<version>-<os>-<arch>.exe         单文件可执行程序（免安装 exe，需与 products.json 同级）
#   2) <product>-<version>-<os>-<arch>-Setup.exe   安装包
#   3) <product>-<version>-<os>-<arch>.zip         软件包
# products.json / README.md 也随单文件 exe 放在发布目录，保证直接运行 exe 即可找到产品清单。
$exeName = Get-UiArtifactName -Product $ctx.Product -Version $ctx.Version -Os $ctx.Os -Arch $ctx.Arch -Ext 'exe'
$exeFinal = Join-Path $releaseDir $exeName
$setupFinal = Join-Path $releaseDir (Split-Path $setupPath -Leaf)
$zipFinal = Join-Path $releaseDir (Split-Path $zipPath -Leaf)
Move-Item -LiteralPath $relabeledExe -Destination $exeFinal
Move-Item -LiteralPath $setupPath -Destination $setupFinal
Move-Item -LiteralPath $zipPath -Destination $zipFinal
Move-Item -LiteralPath (Join-Path $appStage 'products.json') -Destination (Join-Path $releaseDir 'products.json')
Move-Item -LiteralPath (Join-Path $appStage 'README.md') -Destination (Join-Path $releaseDir 'README.md')
foreach ($artifact in @($exeFinal, $setupFinal, $zipFinal)) {
    $artifactAcl = (& icacls $artifact 2>&1) -join "`n"
    if ($artifactAcl -match 'Low Mandatory Level') {
        throw "发布产物仍带 Low 完整性标签：$artifact"
    }
}

$gitCommit = ''
try {
    $gitCommit = (& git -C $PSScriptRoot rev-parse --short HEAD 2>$null)
} catch {
    $gitCommit = ''
}
if (-not $gitCommit) { $gitCommit = '(unknown)' }
$releaseNotes = @"
# X-build-tool $($ctx.Version)（HTML/Web 版）

- 版本号：$($ctx.Version)
- 平台：$($ctx.Os)-$($ctx.Arch)
- 构建时间：$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
- 源码提交：$gitCommit

## 产物

- ``$(Split-Path $exeFinal -Leaf)``：单文件免安装可执行程序（HTML/Web 版）。与同目录
  ``products.json`` 一起使用即可直接运行；``webui/`` 与 ``tools/setup/toolchain.lock.json`` 已内嵌。
- ``$(Split-Path $setupFinal -Leaf)``：Windows 安装包（Inno Setup）。按当前用户安装到
  ``%LOCALAPPDATA%\Programs\X-build-tool``，不弹 UAC；创建开始菜单/桌面快捷方式与卸载项；
  覆盖安装时保留已有 ``products.json``。
- ``$(Split-Path $zipFinal -Leaf)``：免安装软件包。解压后运行 ``$($ctx.Product)\$($ctx.Product).exe``，
  ``products.json`` 与 exe 同级。

## 使用提示

- 首次运行缺少工具链时会按内嵌的 ``tools/setup/toolchain.lock.json`` 自动下载安装；
  离线环境可设置环境变量 ``BOTYARD_TOOLCHAIN_ARCHIVE`` 指向压缩包目录。
- 工具默认在 ``127.0.0.1`` 随机端口启动本地 Web 服务并打开浏览器窗口；仅监听本机。
- 校验文件：``SHA256SUMS``（所有发布文件）与 ``manifest.json``（版本/平台/文件哈希清单）。
"@
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText((Join-Path $releaseDir 'release-notes.md'), $releaseNotes + "`n", $utf8NoBom)

Write-UiSha256Sums -Directory $releaseDir | Out-Null
Write-UiReleaseManifest -Directory $releaseDir -Product $ctx.Product -Version $ctx.Version `
    -Os $ctx.Os -Arch $ctx.Arch -Timestamp (Get-UiTimestamp -Utc) `
    -Notes "X-build-tool $($ctx.Version) HTML/Web 版：单文件 exe + 安装包 + 免安装软件包" | Out-Null
if (-not (Test-UiSha256Sums -Directory $releaseDir -Quiet)) {
    throw '发布目录 SHA256SUMS 校验失败'
}
if ($hadPrevious) {
    if (-not (Test-UiRollbackReady -ArchiveRoot $archiveRoot -Product $ctx.Product -Minimum 1)) {
        throw '回退检查失败：未找到可用的旧版本归档'
    }
} else {
    Write-Host '  [回退检查] 首次发布，无旧版本归档；后续同版本重打会自动归档'
}

# ---------------------------------------------------------------- 5. 验证

if (-not $SkipVerify) {
    Write-Host '[5/5] 验证软件包与安装包…'
    $verifyRoot = Join-Path $env:TEMP ('botyard-pkg-verify-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force -Path $verifyRoot | Out-Null
    try {
        # 发布目录里的单文件 exe：直接跑 --web-smoke（products.json 已随发布目录附带）
        $rawCode = Invoke-WebSmoke -ExePath $exeFinal
        if ($rawCode -ne 0) {
            throw "发布目录单文件 exe --web-smoke 失败（退出码 $rawCode）"
        }
        # 软件包：解压到临时目录后跑 --web-smoke
        $zipExtract = Join-Path $verifyRoot 'zip'
        Expand-Archive -LiteralPath $zipFinal -DestinationPath $zipExtract -Force
        $zipExe = Join-Path $zipExtract "$($ctx.Product)\$($ctx.Product).exe"
        if (-not (Test-Path -LiteralPath $zipExe -PathType Leaf)) {
            throw "软件包内未找到可执行文件：$zipExe"
        }
        $zipCode = Invoke-WebSmoke -ExePath $zipExe
        if ($zipCode -ne 0) {
            throw "软件包内的 exe --web-smoke 失败（退出码 $zipCode）"
        }
        # 安装包：静默安装到临时目录 -> 跑 --web-smoke -> 静默卸载
        $instDir = Join-Path $verifyRoot 'installed'
        $installProc = Start-Process -FilePath $setupFinal -ArgumentList @(
            '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-', '/NOICONS',
            "/DIR=$instDir"
        ) -Wait -PassThru
        if ($installProc.ExitCode -ne 0) {
            throw "安装包静默安装失败（退出码 $($installProc.ExitCode)）"
        }
        $installedExe = Join-Path $instDir ($ctx.Product + '.exe')
        if (-not (Test-Path -LiteralPath $installedExe -PathType Leaf)) {
            throw "安装后未找到可执行文件：$installedExe"
        }
        $installedCode = Invoke-WebSmoke -ExePath $installedExe
        if ($installedCode -ne 0) {
            throw "安装后的 exe --web-smoke 失败（退出码 $installedCode）"
        }
        $uninstaller = Join-Path $instDir 'unins000.exe'
        if (Test-Path -LiteralPath $uninstaller -PathType Leaf) {
            $uninstallProc = Start-Process -FilePath $uninstaller -ArgumentList @(
                '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART'
            ) -Wait -PassThru
            if ($uninstallProc.ExitCode -ne 0) {
                Write-Host "  [警告] 安装包静默卸载返回退出码 $($uninstallProc.ExitCode)"
            }
        }
    } finally {
        Remove-Item -LiteralPath $verifyRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
    Write-Host '  验证通过：单文件 exe、软件包解压运行、安装包静默安装/卸载的 --web-smoke 均退出 0'
} else {
    Write-Host '[5/5] 已跳过验证（-SkipVerify）'
}

Remove-Item -LiteralPath $relabel -Recurse -Force -ErrorAction SilentlyContinue

$exeSize = [math]::Round((Get-Item -LiteralPath $exeFinal).Length / 1MB, 1)
$setupSize = [math]::Round((Get-Item -LiteralPath $setupFinal).Length / 1MB, 1)
$zipSize = [math]::Round((Get-Item -LiteralPath $zipFinal).Length / 1MB, 1)
Write-Host ''
Write-Host "发布目录：$releaseDir" -ForegroundColor Green
Write-Host "  单文件 exe：$exeFinal（$exeSize MB）"
Write-Host "    SHA256 $(Get-UiFileSha256 -Path $exeFinal)"
Write-Host "  安装包：$setupFinal（$setupSize MB）"
Write-Host "    SHA256 $(Get-UiFileSha256 -Path $setupFinal)"
Write-Host "  软件包：$zipFinal（$zipSize MB）"
Write-Host "    SHA256 $(Get-UiFileSha256 -Path $zipFinal)"
Write-Host "清单：$(Join-Path $releaseDir 'manifest.json')；校验：$(Join-Path $releaseDir 'SHA256SUMS')"
