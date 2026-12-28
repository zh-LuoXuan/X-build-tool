#!/usr/bin/env bash
# ============================================================================
# Botyard UI Common - 打包脚本骨架（common.sh，Linux / Git Bash 通用）
# ----------------------------------------------------------------------------
# 只提供两工具通用的打包基础设施函数（供 build-gui 与 EtherCAT Master 私有
# 打包脚本 source 后调用）：
#   - 版本号读取/校验（SemVer）与时间戳
#   - 产物命名与发布目录名
#   - SHA256 计算、SHA256SUMS 生成/校验、manifest.json 生成
#   - 旧版本归档备份与回退可用性检查
#   - 通用参数 --ui-dir / --backend / --product / --version 解析
#
# 本文件【不包含】PyInstaller / CMake / Inno Setup 等具体工具链构建命令；
# 这些由各工具自己的私有脚本完成。
#
# 用法：
#   bash scripts/package/common.sh --help
#   bash scripts/package/common.sh --self-test
#   # 私有脚本中： source /path/to/common.sh 后调用 ui_* 函数
# ============================================================================

UI_PACKAGE_SCHEMA_VERSION=1
UI_COMMON_UI_DIR=""
UI_COMMON_BACKEND=""
UI_COMMON_PRODUCT=""
UI_COMMON_VERSION=""
UI_COMMON_OS="win"
UI_COMMON_ARCH="x64"

ui_help() {
  cat <<'EOF'
Botyard UI Common - 打包脚本骨架（common.sh）

用法：
  bash scripts/package/common.sh --help       显示本帮助（安全，不打包）
  bash scripts/package/common.sh --self-test  运行基本自测（临时目录，不执行真实打包）
  在私有脚本中 source 后调用 ui_* 函数（不直接执行本文件）：
    source <path>/common.sh

通用参数约定（由私有打包脚本解析后传给公共函数）：
  --ui-dir <目录>    UI 源目录（如 webui 或 Master/ui；必须存在）
  --backend <路径>   后端入口/产物路径（由各工具私有脚本解释，如 main.py 或构建产物）
  --product <名称>   产品名（字母数字 . _ -，用于产物名/发布目录）
  --version <SemVer> 版本号（如 1.2.3、0.1.0-rc.1；也可从 VERSION 文件读取）
  --os <win|linux>   目标平台（支持 windows/win/win32 别名；默认 win）
  --arch <x64|arm64|x86> 目标架构（支持 amd64/aarch64 别名；默认 x64）

主要函数：
  ui_validate_version <ver>                      版本号校验（返回 0/1）
  ui_read_version_file <file>                    读取 VERSION 文件首行非空版本号
  ui_resolve_version [version] [version_file]    优先 version，否则读 VERSION 文件
  ui_timestamp [--utc]                           时间戳 yyyyMMdd-HHmmss
  ui_artifact_name <product> <version> [os] [arch] [ext]
                                                 产物命名 <product>-<version>-<os>-<arch>[.<ext>]
  ui_release_dir_name <product> <version> [os] [arch]
                                                 发布目录名 <product>-<version>-<os>-<arch>
  ui_sha256 <file>                               单文件 SHA256（小写 hex；自动选 sha256sum/shasum/openssl）
  ui_write_sha256sums <dir>                      生成 SHA256SUMS（LF、UTF-8 无 BOM，排除自身与 manifest.json）
  ui_verify_sha256sums <dir> [sumsfile]          校验 SHA256SUMS 与文件一致
  ui_write_manifest <dir> <product> <version> [os] [arch] [timestamp] [notes]
                                                 生成 manifest.json（含 product/version/files）
  ui_backup_release <release_dir> <archive_root> [timestamp]
                                                 复制归档到 <archive_root>/<name>-<timestamp>/ 并校验
  ui_find_archives <archive_root> <product>      列出产品历史归档（名称倒序）
  ui_rollback_ready <archive_root> <product> [minimum=1]
                                                 回退检查：至少 N 个归档存在且 SHA256SUMS 校验通过
  ui_parse_common_args "$@"                      解析 --ui-dir/--backend/--product/--version 等；
                                                 结果写入全局变量 UI_COMMON_UI_DIR / UI_COMMON_BACKEND /
                                                 UI_COMMON_PRODUCT / UI_COMMON_VERSION / UI_COMMON_OS / UI_COMMON_ARCH

私有脚本推荐流程：
  1. 解析通用参数并校验（ui_parse_common_args "$@"）
  2. 快照/静态检查 UI（tools/snapshot_ui.py、tools/check_ui.py）
  3. 调本工具私有构建命令生成产物（不放在共享脚本中）
  4. 将产物放入 release/<product>-<version>-<os>-<arch>/
  5. ui_write_sha256sums -> ui_write_manifest -> ui_backup_release（同版本重打时先归档）
  6. ui_rollback_ready（发布前确认存在可回退旧版本）
EOF
}

ui_validate_version() {
  [[ -n "${1:-}" && "$1" =~ ^[0-9]+\.[0-9]+\.[0-9]+([-.][0-9A-Za-z.-]+)?$ ]]
}

ui_read_version_file() {
  local file="${1:-}"
  [[ -n "$file" ]] || { echo "错误: 缺少版本文件路径" >&2; return 1; }
  [[ -f "$file" ]] || { echo "错误: 版本文件不存在: $file" >&2; return 1; }
  local line
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="$(printf '%s' "$line" | tr -d '\r' | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')"
    [[ -z "$line" ]] && continue
    if ! ui_validate_version "$line"; then
      echo "错误: 版本文件内容不是合法版本号: '$line'（$file）" >&2
      return 1
    fi
    printf '%s\n' "$line"
    return 0
  done < "$file"
  echo "错误: 版本文件为空: $file" >&2
  return 1
}

# 用法：ui_resolve_version [version] [version_file]
ui_resolve_version() {
  local version="${1:-}" version_file="${2:-}"
  if [[ -n "$version" ]]; then
    if ! ui_validate_version "$version"; then
      echo "错误: 版本号不合法: '$version'（需 SemVer，如 0.1.0 或 1.2.3-rc.1）" >&2
      return 1
    fi
    printf '%s\n' "$version"
    return 0
  fi
  if [[ -n "$version_file" ]]; then
    ui_read_version_file "$version_file"
    return $?
  fi
  echo "错误: 需要提供 version 或 version_file" >&2
  return 1
}

ui_timestamp() {
  if [[ "${1:-}" == "--utc" ]]; then
    date -u +%Y%m%d-%H%M%S
  else
    date +%Y%m%d-%H%M%S
  fi
}

ui_resolve_os() {
  case "${1:-win}" in
    win|windows|win32|win64) printf 'win\n' ;;
    linux|linux-x64) printf 'linux\n' ;;
    *) echo "错误: 不支持的 --os: ${1:-}（支持 win/windows/linux）" >&2; return 1 ;;
  esac
}

ui_resolve_arch() {
  case "${1:-x64}" in
    x64|amd64|x86_64) printf 'x64\n' ;;
    arm64|aarch64) printf 'arm64\n' ;;
    x86|win32) printf 'x86\n' ;;
    *) echo "错误: 不支持的 --arch: ${1:-}（支持 x64/amd64/arm64/aarch64/x86）" >&2; return 1 ;;
  esac
}

ui_check_product_name() {
  local product="${1:-}"
  if [[ -z "$product" || ! "$product" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]]; then
    echo "错误: product 名称不合法: '$product'（仅允许字母、数字、点、下划线、连字符）" >&2
    return 1
  fi
  return 0
}

# 用法：ui_artifact_name <product> <version> [os] [arch] [ext]
ui_artifact_name() {
  local product="${1:-}" version="${2:-}" os="${3:-win}" arch="${4:-x64}" ext="${5:-}"
  ui_check_product_name "$product" || return 1
  if ! ui_validate_version "$version"; then
    echo "错误: 版本号不合法: '$version'" >&2
    return 1
  fi
  local os_name arch_name base clean_ext
  os_name="$(ui_resolve_os "$os")" || return 1
  arch_name="$(ui_resolve_arch "$arch")" || return 1
  base="$product-$version-$os_name-$arch_name"
  clean_ext="${ext#.}"
  if [[ -n "$clean_ext" ]]; then
    printf '%s.%s\n' "$base" "$clean_ext"
  else
    printf '%s\n' "$base"
  fi
}

# 用法：ui_release_dir_name <product> <version> [os] [arch]
ui_release_dir_name() {
  local product="${1:-}" version="${2:-}" os="${3:-win}" arch="${4:-x64}"
  ui_check_product_name "$product" || return 1
  if ! ui_validate_version "$version"; then
    echo "错误: 版本号不合法: '$version'" >&2
    return 1
  fi
  local os_name arch_name
  os_name="$(ui_resolve_os "$os")" || return 1
  arch_name="$(ui_resolve_arch "$arch")" || return 1
  printf '%s-%s-%s-%s\n' "$product" "$version" "$os_name" "$arch_name"
}

ui_sha256() {
  local file="${1:-}"
  [[ -n "$file" ]] || { echo "错误: 缺少文件路径" >&2; return 1; }
  [[ -f "$file" ]] || { echo "错误: 文件不存在: $file" >&2; return 1; }
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$file" | awk '{print tolower($1)}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$file" | awk '{print tolower($1)}'
  elif command -v openssl >/dev/null 2>&1; then
    openssl dgst -sha256 "$file" | awk '{print tolower($NF)}'
  else
    echo "错误: 未找到 sha256sum / shasum / openssl，无法计算 SHA256" >&2
    return 1
  fi
}

# 用法：ui_write_sha256sums <dir>；生成 <dir>/SHA256SUMS 并输出其路径
ui_write_sha256sums() {
  local dir="${1:-}"
  [[ -n "$dir" ]] || { echo "错误: 缺少发布目录参数" >&2; return 1; }
  [[ -d "$dir" ]] || { echo "错误: 发布目录不存在: $dir" >&2; return 1; }
  local out="$dir/SHA256SUMS"
  local tmp="$dir/.SHA256SUMS.tmp.$$"
  : > "$tmp" || return 1
  local rel hash count=0
  while IFS= read -r rel; do
    [[ -z "$rel" ]] && continue
    hash="$(ui_sha256 "$dir/$rel")" || { rm -f "$tmp"; return 1; }
    printf '%s  %s\n' "$hash" "$rel" >> "$tmp" || { rm -f "$tmp"; return 1; }
    count=$((count + 1))
  done < <(cd "$dir" && find . -type f ! -name 'SHA256SUMS' ! -name 'manifest.json' ! -name '.SHA256SUMS.tmp.*' | sed 's|^\./||' | LC_ALL=C sort)
  if [[ "$count" -eq 0 ]]; then
    rm -f "$tmp"
    echo "错误: 目录中没有可计算 SHA256 的文件: $dir" >&2
    return 1
  fi
  mv "$tmp" "$out" || { rm -f "$tmp"; return 1; }
  printf '%s\n' "$out"
}

# 用法：ui_verify_sha256sums <dir> [sumsfile]
ui_verify_sha256sums() {
  local dir="${1:-}" sums="${2:-}"
  [[ -n "$dir" ]] || { echo "错误: 缺少目录参数" >&2; return 1; }
  [[ -d "$dir" ]] || { echo "错误: 目录不存在: $dir" >&2; return 1; }
  [[ -n "$sums" ]] || sums="$dir/SHA256SUMS"
  [[ -f "$sums" ]] || { echo "错误: 缺少校验文件: $sums" >&2; return 1; }
  local ok=0 count=0 line hash rel actual
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    [[ -z "$line" ]] && continue
    if [[ ! "$line" =~ ^([0-9a-fA-F]{64})[[:space:]]{2}(.+)$ ]]; then
      echo "错误: SHA256SUMS 行格式非法: $line" >&2
      ok=1
      continue
    fi
    hash="$(printf '%s' "${BASH_REMATCH[1]}" | tr 'A-F' 'a-f')"
    rel="${BASH_REMATCH[2]}"
    if [[ ! -f "$dir/$rel" ]]; then
      echo "错误: 校验文件缺失: $rel" >&2
      ok=1
      continue
    fi
    actual="$(ui_sha256 "$dir/$rel")" || { ok=1; continue; }
    if [[ "$actual" != "$hash" ]]; then
      echo "错误: SHA256 不一致: $rel" >&2
      ok=1
      continue
    fi
    count=$((count + 1))
  done < "$sums"
  if [[ "$ok" -eq 0 && "$count" -eq 0 ]]; then
    echo "错误: SHA256SUMS 为空: $sums" >&2
    return 1
  fi
  return "$ok"
}

ui_json_escape() {
  printf '%s' "${1:-}" | sed 's/\\/\\\\/g; s/"/\\"/g; s/\t/\\t/g'
}

# 用法：ui_write_manifest <dir> <product> <version> [os] [arch] [timestamp] [notes]
ui_write_manifest() {
  local dir="${1:-}" product="${2:-}" version="${3:-}" os="${4:-win}" arch="${5:-x64}"
  local timestamp="${6:-}" notes="${7:-}"
  [[ -n "$dir" ]] || { echo "错误: 缺少发布目录参数" >&2; return 1; }
  [[ -d "$dir" ]] || { echo "错误: 发布目录不存在: $dir" >&2; return 1; }
  ui_check_product_name "$product" || return 1
  if ! ui_validate_version "$version"; then
    echo "错误: 版本号不合法: '$version'" >&2
    return 1
  fi
  local os_name arch_name
  os_name="$(ui_resolve_os "$os")" || return 1
  arch_name="$(ui_resolve_arch "$arch")" || return 1
  [[ -n "$timestamp" ]] || timestamp="$(ui_timestamp --utc)"
  local manifest="$dir/manifest.json"
  local first=1 line hash name
  {
    printf '{\n'
    printf '  "schemaVersion": %s,\n' "$UI_PACKAGE_SCHEMA_VERSION"
    printf '  "product": "%s",\n' "$(ui_json_escape "$product")"
    printf '  "version": "%s",\n' "$(ui_json_escape "$version")"
    printf '  "os": "%s",\n' "$os_name"
    printf '  "arch": "%s",\n' "$arch_name"
    printf '  "timestamp": "%s",\n' "$(ui_json_escape "$timestamp")"
    printf '  "notes": "%s",\n' "$(ui_json_escape "$notes")"
    if [[ -f "$dir/SHA256SUMS" ]]; then
      while IFS= read -r line || [[ -n "$line" ]]; do
        line="${line%$'\r'}"
        [[ -z "$line" ]] && continue
        if [[ "$line" =~ ^([0-9a-fA-F]{64})[[:space:]]{2}(.+)$ ]]; then
          hash="$(printf '%s' "${BASH_REMATCH[1]}" | tr 'A-F' 'a-f')"
          name="$(ui_json_escape "${BASH_REMATCH[2]}")"
          if [[ "$first" -eq 1 ]]; then
            printf '  "files": [\n'
            first=0
          else
            printf ',\n'
          fi
          printf '    {"name": "%s", "sha256": "%s"}' "$name" "$hash"
        fi
      done < "$dir/SHA256SUMS"
      if [[ "$first" -eq 0 ]]; then
        printf '\n  ]\n'
      else
        printf '  "files": []\n'
      fi
    else
      printf '  "files": []\n'
    fi
    printf '}\n'
  } > "$manifest" || { echo "错误: 写入 manifest 失败: $manifest" >&2; return 1; }
  printf '%s\n' "$manifest"
}

ui_dir_file_count() {
  find "$1" -type f | wc -l | tr -d ' '
}

ui_dir_total_bytes() {
  find "$1" -type f -printf '%s\n' 2>/dev/null | awk '{s += $1} END {printf "%d\n", s + 0}'
}

# 用法：ui_backup_release <release_dir> <archive_root> [timestamp]
ui_backup_release() {
  local release_dir="${1:-}" archive_root="${2:-}" stamp="${3:-}"
  [[ -n "$release_dir" ]] || { echo "错误: 缺少发布目录参数" >&2; return 1; }
  [[ -n "$archive_root" ]] || { echo "错误: 缺少归档根目录参数" >&2; return 1; }
  [[ -d "$release_dir" ]] || { echo "错误: 发布目录不存在: $release_dir" >&2; return 1; }
  local src="${release_dir%/}"
  local name
  name="$(basename "$src")"
  mkdir -p "$archive_root" || return 1
  [[ -n "$stamp" ]] || stamp="$(ui_timestamp)"
  local target="$archive_root/$name-$stamp"
  local suffix=2
  while [[ -e "$target" ]]; do
    target="$archive_root/$name-$stamp-$suffix"
    suffix=$((suffix + 1))
  done
  cp -a "$src" "$target" || return 1
  local src_count dst_count src_bytes dst_bytes
  src_count="$(ui_dir_file_count "$src")"
  dst_count="$(ui_dir_file_count "$target")"
  src_bytes="$(ui_dir_total_bytes "$src")"
  dst_bytes="$(ui_dir_total_bytes "$target")"
  if [[ "$src_count" != "$dst_count" || "$src_bytes" != "$dst_bytes" ]]; then
    rm -rf "$target"
    echo "错误: 归档校验失败（源 $src_count 个/$src_bytes 字节，归档 $dst_count 个/$dst_bytes 字节）" >&2
    return 1
  fi
  printf '%s\n' "$target"
}

# 用法：ui_find_archives <archive_root> <product>；输出归档目录名（倒序），每行一个
ui_find_archives() {
  local archive_root="${1:-}" product="${2:-}"
  [[ -d "$archive_root" ]] || return 0
  local d base
  local -a names=()
  for d in "$archive_root/$product"-*/; do
    [[ -d "$d" ]] || continue
    base="$(basename "${d%/}")"
    names+=("$base")
  done
  if [[ "${#names[@]}" -gt 0 ]]; then
    printf '%s\n' "${names[@]}" | LC_ALL=C sort -r
  fi
}

# 用法：ui_rollback_ready <archive_root> <product> [minimum=1]
ui_rollback_ready() {
  local archive_root="${1:-}" product="${2:-}" minimum="${3:-1}"
  local valid=0 latest="" name d
  if [[ -d "$archive_root" ]]; then
    while IFS= read -r name; do
      [[ -z "$name" ]] && continue
      d="$archive_root/$name"
      if ui_verify_sha256sums "$d" >/dev/null 2>&1; then
        valid=$((valid + 1))
        [[ -z "$latest" ]] && latest="$name"
      fi
    done < <(ui_find_archives "$archive_root" "$product")
  fi
  if [[ "$valid" -lt "$minimum" ]]; then
    printf '[回退检查] 失败：可用归档 %d 个，少于要求 %d 个（%s / %s）\n' "$valid" "$minimum" "$archive_root" "$product"
    return 1
  fi
  printf '[回退检查] 通过：可用归档 %d 个（最新：%s）\n' "$valid" "$latest"
  return 0
}

# 用法：ui_parse_common_args "$@"；结果写入 UI_COMMON_* 全局变量
ui_parse_common_args() {
  UI_COMMON_UI_DIR=""
  UI_COMMON_BACKEND=""
  UI_COMMON_PRODUCT=""
  UI_COMMON_VERSION=""
  UI_COMMON_OS="win"
  UI_COMMON_ARCH="x64"
  local arg key val
  while [[ $# -gt 0 ]]; do
    arg="$1"
    shift
    case "$arg" in
      --ui-dir=*|--backend=*|--product=*|--version=*|--os=*|--arch=*)
        key="${arg%%=*}"
        key="${key#--}"
        val="${arg#*=}"
        ;;
      --ui-dir|--backend|--product|--version|--os|--arch)
        if [[ $# -lt 1 ]]; then
          echo "错误: 参数 $arg 缺少取值" >&2
          return 1
        fi
        key="${arg#--}"
        val="$1"
        shift
        ;;
      *)
        echo "错误: 未知参数: $arg（支持 --ui-dir/--backend/--product/--version/--os/--arch）" >&2
        return 1
        ;;
    esac
    case "$key" in
      ui-dir) UI_COMMON_UI_DIR="$val" ;;
      backend) UI_COMMON_BACKEND="$val" ;;
      product) UI_COMMON_PRODUCT="$val" ;;
      version) UI_COMMON_VERSION="$val" ;;
      os) UI_COMMON_OS="$val" ;;
      arch) UI_COMMON_ARCH="$val" ;;
      *) echo "错误: 未知参数: --$key" >&2; return 1 ;;
    esac
  done
  [[ -n "$UI_COMMON_UI_DIR" ]] || { echo "错误: 缺少必需参数 --ui-dir" >&2; return 1; }
  [[ -n "$UI_COMMON_BACKEND" ]] || { echo "错误: 缺少必需参数 --backend" >&2; return 1; }
  [[ -n "$UI_COMMON_PRODUCT" ]] || { echo "错误: 缺少必需参数 --product" >&2; return 1; }
  [[ -n "$UI_COMMON_VERSION" ]] || { echo "错误: 缺少必需参数 --version" >&2; return 1; }
  if ! ui_validate_version "$UI_COMMON_VERSION"; then
    echo "错误: 版本号不合法: '$UI_COMMON_VERSION'" >&2
    return 1
  fi
  ui_check_product_name "$UI_COMMON_PRODUCT" || return 1
  [[ -d "$UI_COMMON_UI_DIR" ]] || { echo "错误: UI 目录不存在: $UI_COMMON_UI_DIR" >&2; return 1; }
  UI_COMMON_UI_DIR="$(cd "$UI_COMMON_UI_DIR" && pwd)" || return 1
  UI_COMMON_OS="$(ui_resolve_os "$UI_COMMON_OS")" || return 1
  UI_COMMON_ARCH="$(ui_resolve_arch "$UI_COMMON_ARCH")" || return 1
  return 0
}

ui_self_test() {
  echo "=== common.sh 自测（临时目录，不执行真实打包） ==="
  local tmp passed=0 total=0 fail=0
  tmp="$(mktemp -d 2>/dev/null || mktemp -d -t ui_pkg_selftest)" || {
    echo "无法创建临时目录" >&2
    return 1
  }

  # 1. 版本号校验与读取
  total=$((total + 1))
  local vfile="$tmp/VERSION"
  printf '1.4.0\n' > "$vfile"
  if ui_validate_version "1.2.3" && ui_validate_version "0.1.0-rc.1" \
      && ! ui_validate_version "1.2" && ! ui_validate_version "" \
      && [[ "$(ui_read_version_file "$vfile")" == "1.4.0" ]] \
      && [[ "$(ui_resolve_version "" "$vfile")" == "1.4.0" ]]; then
    passed=$((passed + 1))
    echo "[通过] 版本号校验与读取"
  else
    fail=1
    echo "[失败] 版本号校验与读取"
  fi

  # 2. 产物命名与发布目录名
  total=$((total + 1))
  if [[ "$(ui_artifact_name BotyardBuildTool 1.2.3 windows amd64 .exe)" == "BotyardBuildTool-1.2.3-win-x64.exe" ]] \
      && [[ "$(ui_release_dir_name BotyardBuildTool 1.2.3 linux arm64)" == "BotyardBuildTool-1.2.3-linux-arm64" ]] \
      && [[ "$(ui_artifact_name botyard_master_gui 0.9.1 win x64)" == "botyard_master_gui-0.9.1-win-x64" ]]; then
    passed=$((passed + 1))
    echo "[通过] 产物命名与发布目录名"
  else
    fail=1
    echo "[失败] 产物命名与发布目录名"
  fi

  # 3. SHA256SUMS / manifest / 归档 / 回退检查
  total=$((total + 1))
  local release="$tmp/release/Demo-1.2.3-win-x64"
  local archive_root="$tmp/archive"
  mkdir -p "$release"
  printf 'binary-payload' > "$release/demo.exe"
  printf 'demo\n' > "$release/readme.txt"
  local ok3=1 sums manifest archive
  sums="$(ui_write_sha256sums "$release")" || ok3=0
  [[ -f "$release/SHA256SUMS" ]] || ok3=0
  [[ "$(wc -l < "$release/SHA256SUMS" | tr -d ' ')" == "2" ]] || ok3=0
  ui_verify_sha256sums "$release" >/dev/null 2>&1 || ok3=0
  manifest="$(ui_write_manifest "$release" Demo 1.2.3 win x64 20260101-000000 self-test)" || ok3=0
  [[ -f "$release/manifest.json" ]] || ok3=0
  grep -q '"product": "Demo"' "$release/manifest.json" || ok3=0
  grep -q '"version": "1.2.3"' "$release/manifest.json" || ok3=0
  grep -q '"name": "demo.exe"' "$release/manifest.json" || ok3=0
  archive="$(ui_backup_release "$release" "$archive_root" 20260101-000000)" || ok3=0
  [[ -f "$archive/demo.exe" ]] || ok3=0
  ui_verify_sha256sums "$archive" >/dev/null 2>&1 || ok3=0
  ui_rollback_ready "$archive_root" Demo 1 >/dev/null 2>&1 || ok3=0
  ui_rollback_ready "$archive_root" NoSuchProduct 1 >/dev/null 2>&1 && ok3=0
  printf 'tampered' > "$release/demo.exe"
  ui_verify_sha256sums "$release" >/dev/null 2>&1 && ok3=0
  if [[ "$ok3" -eq 1 ]]; then
    passed=$((passed + 1))
    echo "[通过] SHA256SUMS / manifest / 归档 / 回退检查"
  else
    fail=1
    echo "[失败] SHA256SUMS / manifest / 归档 / 回退检查"
  fi

  # 4. 通用参数解析
  total=$((total + 1))
  mkdir -p "$tmp/ui"
  local ok4=1
  ui_parse_common_args --ui-dir "$tmp/ui" --backend backend/main.py --product Demo --version 1.2.3 || ok4=0
  [[ "$UI_COMMON_PRODUCT" == "Demo" ]] || ok4=0
  [[ "$UI_COMMON_VERSION" == "1.2.3" ]] || ok4=0
  [[ "$UI_COMMON_BACKEND" == "backend/main.py" ]] || ok4=0
  [[ "$UI_COMMON_OS" == "win" && "$UI_COMMON_ARCH" == "x64" ]] || ok4=0
  ui_parse_common_args "--ui-dir=$tmp/ui" --backend=run.sh --product=Demo2 --version=2.0.0 --os=linux --arch=aarch64 || ok4=0
  [[ "$UI_COMMON_OS" == "linux" && "$UI_COMMON_ARCH" == "arm64" ]] || ok4=0
  ui_parse_common_args --ui-dir "$tmp/ui" --backend x --product Demo --version bad >/dev/null 2>&1 && ok4=0
  if [[ "$ok4" -eq 1 ]]; then
    passed=$((passed + 1))
    echo "[通过] 通用参数 --ui-dir/--backend/--product/--version"
  else
    fail=1
    echo "[失败] 通用参数 --ui-dir/--backend/--product/--version"
  fi

  rm -rf "$tmp"
  echo "自测结果: $passed/$total 通过"
  [[ "$fail" -eq 0 ]]
}

# 仅在直接执行时处理参数；被 source 时只定义函数
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  case "${1:-}" in
    --help|-h|"")
      ui_help
      ;;
    --self-test)
      ui_self_test
      ;;
    *)
      echo "错误: 未知参数: $1（支持 --help 或 --self-test）" >&2
      ui_help >&2
      exit 2
      ;;
  esac
fi
