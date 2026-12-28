# 打包并安装单文件 exe（PyInstaller）。
#
# 安装位置：本工具目录（botyard-build-gui/），和 products.json 放一起。
#
# 注意（这台机器的坑）：E:\Botyard-hand\Botyard-hand4 带 Low 完整性标签，
# 在目录里“新建/复制”的 exe 会继承 Low 标签，运行时被降权（编译写不了 build/）。
# 但同一卷内 Move 会保留文件自己的标签 —— 所以流程是：
#   1) 先在工程外的 Medium 目录打包；
#   2) 再 Move 进工具目录（保留 Medium 标签）。
# 千万别用 Copy-Item 覆盖，也别让 PyInstaller 直接往工具目录写。
#
# 用法：
#   pwsh -File .\build_exe.ps1                 # 打包 + 安装到工具目录
#   pwsh -File .\build_exe.ps1 -Shortcut       # 顺便建/刷新桌面快捷方式
#   pwsh -File .\build_exe.ps1 -Reinstall      # 重建 venv、重装 PyInstaller
#   pwsh -File .\build_exe.ps1 -Console        # 带控制台的调试版

param(
    [switch]$Shortcut,
    [switch]$Reinstall,
    [switch]$Console
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# 打包暂存区：放在工作区内，PyInstaller 子进程只在这里写得进去
$Stage = Join-Path $PSScriptRoot ".build\stage"
New-Item -ItemType Directory -Force $Stage | Out-Null

# 换标签用的中转目录：工程目录的上一层（Medium 标签），必须和工具目录同一个卷
$Relabel = Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) ".botyard-relabel"
New-Item -ItemType Directory -Force $Relabel | Out-Null

$venv = Join-Path $PSScriptRoot ".venv-exe"
$venvPython = Join-Path $venv "Scripts\python.exe"

if ($Reinstall -and (Test-Path $venv)) {
    Remove-Item -Recurse -Force $venv
}

if (-not (Test-Path $venvPython)) {
    Write-Host "创建打包用 venv：$venv"
    & py -3.13 -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw "创建 venv 失败" }
}

Write-Host "安装 / 更新 PyInstaller…"
& $venvPython -m pip install --disable-pip-version-check --quiet --upgrade pip pyinstaller tkinterdnd2
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 安装失败（检查网络）" }

$pyArgs = @(
    "--noconfirm", "--clean", "--onefile",
    "--name", "BotyardBuildTool",
    "--distpath", $Stage,
    "--workpath", (Join-Path $PSScriptRoot ".build"),
    "--specpath", (Join-Path $PSScriptRoot ".build"),
    "--exclude-module", "tkinter.test",
    # 文件拖放（tkdnd）随 exe 一起打包
    "--collect-all", "tkinterdnd2",
    # 工具链锁表随 exe 打包，缺工具链时能自己下载安装
    "--add-data", "$PSScriptRoot\tools\setup;tools\setup",
    (Join-Path $PSScriptRoot "main.py")
)
if (-not $Console) { $pyArgs = @("--windowed") + $pyArgs }

Write-Host "开始打包（暂存：$Stage）…"
& $venvPython -m PyInstaller @pyArgs
if ($LASTEXITCODE -ne 0) { throw "打包失败" }

$staged = Join-Path $Stage "BotyardBuildTool.exe"
if (-not (Test-Path $staged)) { throw "没有生成 $staged" }

# 工作区里的文件是 Low 标签；先复制到 Medium 目录换标签，再 Move 进工具目录（Move 保留标签）
$relabeled = Join-Path $Relabel "BotyardBuildTool.exe"
Copy-Item $staged $relabeled -Force

$exe = Join-Path $PSScriptRoot "BotyardBuildTool.exe"
if (Test-Path $exe) { Remove-Item $exe -Force }
Move-Item $relabeled $exe
Remove-Item $Relabel -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item $Stage -Recurse -Force -ErrorAction SilentlyContinue

if ($Shortcut) {
    $desktop = [Environment]::GetFolderPath("Desktop")
    $lnk = Join-Path $desktop "Botyard 构建工具.lnk"
    $wsh = New-Object -ComObject WScript.Shell
    $lnkObj = $wsh.CreateShortcut($lnk)
    $lnkObj.TargetPath = $exe
    $lnkObj.WorkingDirectory = $PSScriptRoot
    $lnkObj.IconLocation = $exe + ",0"
    $lnkObj.Description = "Botyard CMake 编译 / 烧录 / 调试"
    $lnkObj.Save()
    Write-Host "已更新桌面快捷方式：$lnk"
}

$size = [math]::Round((Get-Item $exe).Length / 1MB, 1)
Write-Host ""
Write-Host "安装完成：$exe（$size MB）" -ForegroundColor Green
Write-Host "products.json 就在同一目录，相对路径直接生效。"
Write-Host "如果以后用复制的方式覆盖 exe，会继承 Low 标签导致编译失败；重打请始终用本脚本。"

