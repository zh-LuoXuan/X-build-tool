# scripts/package/ - 打包脚本骨架（两工具共用）

本目录只提供**与工具链无关的打包基础设施函数**，供 build-gui 与 EtherCAT Master GUI 的**私有打包脚本**调用：

- `common.ps1`（Windows PowerShell 5.1+ / PowerShell 7+，dot-source 使用）
- `common.sh`（Linux / Git Bash，source 使用）

> **不包含** PyInstaller / CMake / Inno Setup / NSIS 等具体构建或安装器命令，也不包含图标/版本资源、Low 完整性标签换标签流程、Linux 打包命令等私有实现。那些留在各工具自己的脚本中（如 build-gui 的 `build_exe_web.ps1`、`tools/build_linux.sh`；Master 的 CMake/打包脚本）。

## 验证（不执行真实打包）

```powershell
# Windows
pwsh -File .\scripts\package\common.ps1 -Help
pwsh -File .\scripts\package\common.ps1 -SelfTest
```

```bash
# Linux / Git Bash
bash scripts/package/common.sh --help
bash scripts/package/common.sh --self-test
```

两者自测均在系统临时目录内创建样例文件并清理，不触碰任何真实发布目录、不启动构建、不联网。

## 通用参数接口约定

各工具私有打包脚本对外的统一参数（`Read-CommonPackageArgs` / `ui_parse_common_args` 负责解析与基础校验）：

| 参数 | 语义 | 校验 |
|---|---|---|
| `--ui-dir <目录>` | 该工具自己的 UI 源目录（build-gui 为 `webui/`，Master 为 `Master/ui/`） | 必须存在且为目录 |
| `--backend <路径>` | 后端入口/构建产物路径（build-gui 如 `main.py` 或 Web 服务入口；Master 如 C++ 后端构建产物或 app 目录）。**语义由各工具私有脚本解释**；共享函数只保存字符串，不要求该路径已存在（可能由构建步骤生成） | 非空 |
| `--product <名称>` | 产品名，用于产物命名与发布目录名（如 `BotyardBuildTool`、`botyard_master_gui`） | 仅 `[A-Za-z0-9][A-Za-z0-9._-]*` |
| `--version <SemVer>` | 发布版本号（如 `0.1.0`、`1.2.3-rc.1`）；也可私有脚本改用 `VERSION` 文件传入 `Read-UiVersionFile` / `ui_read_version_file` | 必须匹配 SemVer（`X.Y.Z` 可选 `-pre`/`.post` 后缀） |
| `--os <win\|linux>`（可选） | 目标平台，支持 `windows`/`win`/`win32`/`win64` → `win`，`linux` → `linux` | 默认 `win` |
| `--arch <x64\|arm64\|x86>`（可选） | 目标架构，支持 `amd64`/`x86_64` → `x64`，`aarch64` → `arm64`，`win32` → `x86` | 默认 `x64` |

支持 `--key value` 与 `--key=value` 两种写法；未知参数/缺少必需参数/非法版本号会抛错（PowerShell）或返回非零（bash）。

- PowerShell 返回哈希表：`@{ UiDir; Backend; Product; Version; Os; Arch }`。
- bash 写入全局变量：`UI_COMMON_UI_DIR`、`UI_COMMON_BACKEND`、`UI_COMMON_PRODUCT`、`UI_COMMON_VERSION`、`UI_COMMON_OS`、`UI_COMMON_ARCH`。

## 命名与目录结构约定

- 产物命名：`<product>-<version>-<os>-<arch>[.<ext>]`（如 `BotyardBuildTool-1.2.3-win-x64.exe`、`botyard_master_gui-1.2.3-linux-x64`）。
- 发布目录名：`<product>-<version>-<os>-<arch>/`，位于各工具约定的发布根目录下（如 `release/`）。
- 发布目录内容（建议）：

  ```
  release/<product>-<version>-<os>-<arch>/
  ├─ <产物文件>              # 各工具私有构建产物（可多个）
  ├─ SHA256SUMS              # 所有产物文件的 SHA256（LF、UTF-8 无 BOM，排除自身与 manifest.json）
  ├─ manifest.json           # 版本/平台/时间戳/文件哈希清单
  └─ release-notes.md        # 可选（各工具私有脚本生成）
  ```

- `SHA256SUMS` 每行格式：`<64 位小写 hex><两个空格><相对路径，使用 / 分隔>`，按路径排序。
- `manifest.json` 字段：`schemaVersion`、`product`、`version`、`os`、`arch`、`timestamp`、`notes`、`files: [{name, sha256}]`。
- 旧版本归档：`<archive-root>/<release 目录名>-<timestamp>/`（如 `release/archive/Demo-1.2.3-win-x64-20261228-113000/`）；归档保留原有 `SHA256SUMS`/`manifest.json`。
- 回退检查：至少 `Minimum` 个归档存在，且归档内 `SHA256SUMS` 校验通过。

## 函数清单

| 功能 | PowerShell（`common.ps1`） | Bash（`common.sh`） |
|---|---|---|
| 版本号校验 | `Test-UiVersion -Version` | `ui_validate_version <ver>` |
| 读取 VERSION 文件 | `Read-UiVersionFile -Path` | `ui_read_version_file <file>` |
| 解析版本（命令行或文件） | `Resolve-UiVersion -Version/-VersionFile` | `ui_resolve_version [ver] [file]` |
| 时间戳 | `Get-UiTimestamp [-Utc]` | `ui_timestamp [--utc]` |
| 产物命名 | `Get-UiArtifactName -Product -Version [-Os] [-Arch] [-Ext]` | `ui_artifact_name <product> <ver> [os] [arch] [ext]` |
| 发布目录名 | `Get-UiReleaseDirName -Product -Version [-Os] [-Arch]` | `ui_release_dir_name <product> <ver> [os] [arch]` |
| 单文件 SHA256 | `Get-UiFileSha256 -Path` | `ui_sha256 <file>` |
| 生成 SHA256SUMS | `Write-UiSha256Sums -Directory` | `ui_write_sha256sums <dir>` |
| 校验 SHA256SUMS | `Test-UiSha256Sums -Directory [-SumsFile] [-Quiet]` | `ui_verify_sha256sums <dir> [sumsfile]` |
| 生成 manifest.json | `Write-UiReleaseManifest -Directory -Product -Version [-Os] [-Arch] [-Timestamp] [-Notes]` | `ui_write_manifest <dir> <product> <ver> [os] [arch] [timestamp] [notes]` |
| 旧版本归档 | `Backup-UiRelease -ReleaseDir -ArchiveRoot [-Timestamp]` | `ui_backup_release <release_dir> <archive_root> [timestamp]` |
| 查找归档 | `Find-UiArchives -ArchiveRoot -Product` | `ui_find_archives <archive_root> <product>` |
| 回退检查 | `Test-UiRollbackReady -ArchiveRoot -Product [-Minimum 1] [-Quiet]` | `ui_rollback_ready <archive_root> <product> [min=1]` |
| 通用参数解析 | `Read-CommonPackageArgs -Arguments $args` | `ui_parse_common_args "$@"` |

## 私有打包脚本调用示例（伪代码）

### PowerShell（如 build-gui 的 `build_exe_web.ps1`）

```powershell
param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest)
$common = Join-Path $PSScriptRoot '..\botyard-ui-common\scripts\package\common.ps1'
. $common
$ctx = Read-CommonPackageArgs -Arguments $Rest
$artifactName = Get-UiArtifactName -Product $ctx.Product -Version $ctx.Version -Os $ctx.Os -Arch $ctx.Arch -Ext 'exe'
$releaseDir = Join-Path $PSScriptRoot "release\$(Get-UiReleaseDirName -Product $ctx.Product -Version $ctx.Version -Os $ctx.Os -Arch $ctx.Arch)"
# 1) 私有步骤：调用 tools/check_ui.py、snapshot_ui.py，PyInstaller 生成 exe，Low 标签换标签 Move 等（不在此共享文件）
# 2) 把产物复制到 $releaseDir
# 3) 旧版本归档/校验/回退检查
if (Test-Path -LiteralPath $releaseDir) {
  Backup-UiRelease -ReleaseDir $releaseDir -ArchiveRoot (Join-Path $PSScriptRoot 'release\archive') | Out-Null
}
Write-UiSha256Sums -Directory $releaseDir | Out-Null
Write-UiReleaseManifest -Directory $releaseDir -Product $ctx.Product -Version $ctx.Version -Os $ctx.Os -Arch $ctx.Arch | Out-Null
if (-not (Test-UiRollbackReady -ArchiveRoot (Join-Path $PSScriptRoot 'release\archive') -Product $ctx.Product)) {
  throw '未找到可用旧版本归档，拒绝发布'
}
```

### Bash（如 Linux 打包脚本）

```bash
#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/../botyard-ui-common/scripts/package/common.sh"
ui_parse_common_args "$@"
artifact="$(ui_artifact_name "$UI_COMMON_PRODUCT" "$UI_COMMON_VERSION" "$UI_COMMON_OS" "$UI_COMMON_ARCH")"
release_dir="release/$(ui_release_dir_name "$UI_COMMON_PRODUCT" "$UI_COMMON_VERSION" "$UI_COMMON_OS" "$UI_COMMON_ARCH")"
# 1) 私有步骤：check_ui.py、snapshot_ui.py、私有构建命令（不在此共享文件）
# 2) 复制产物到 release_dir
if [[ -d "$release_dir" ]]; then
  ui_backup_release "$release_dir" "release/archive" >/dev/null
fi
ui_write_sha256sums "$release_dir" >/dev/null
ui_write_manifest "$release_dir" "$UI_COMMON_PRODUCT" "$UI_COMMON_VERSION" "$UI_COMMON_OS" "$UI_COMMON_ARCH" >/dev/null
ui_rollback_ready "release/archive" "$UI_COMMON_PRODUCT" 1
```

## 边界与给 Master 组长的扩展接口

- 可以在本目录为**两工具都通用**的打包基础设施新增函数（例如发布说明模板生成、语义化版本比较），但不得加入 PyInstaller/CMake/Inno 等某一工具特有的构建命令、路径、图标或安装器逻辑。
- 修改已有函数签名或产物命名规则属于共享接口变更，需在 `CHANGELOG.md` 记录并在两工具同步验证；破坏性变更需提升 major 版本。
- 各工具的私有脚本、安装器、图标/版本资源、Low 完整性标签处理、Linux 工具链解压等保持各自私有，不放入共享包。
