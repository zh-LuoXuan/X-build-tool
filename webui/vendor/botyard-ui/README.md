# botyard-ui-common

**build-gui HTML 版 与 EtherCAT Master GUI HTML 版共用的静态 UI 共享包**（当前版本见 `VERSION`：`0.1.0`）。

- 定位：只放两工具共用的**静态资产与规范**（设计 token / 通用组件 / 共享前端工具 JS / 离线预览 harness / 检查与快照脚本 / 打包脚本骨架 / 规范文档 / 最小离线资源 / 最小示例）。
- 不包含：任何业务页面、后端与业务逻辑、协议/数据契约、安装器、品牌图标与版本资源、具体工具链构建命令。
- 运行约束：纯静态、零构建、零运行时外部依赖；不联网、不使用外链 CDN / 外部字体 / 大文件；工具脚本仅依赖 Python 3 标准库 / PowerShell / Bash。
- 完整规范：**[`docs/BOTYARD-WEB-UI-SPEC.md`](docs/BOTYARD-WEB-UI-SPEC.md)**。

## 目录结构

```
botyard-ui-common/
├─ VERSION                      # 共享包版本（SemVer，当前 0.1.0）
├─ CHANGELOG.md                 # 版本变更记录
├─ README.md                    # 本文件：定位/引入/变更/版本规则
├─ .gitignore / .gitattributes
├─ tokens/
│  ├─ theme.css                 # 设计令牌 + [data-theme="dark"] 示例（唯一允许颜色字面量的 CSS）
│  └─ README.md
├─ components/
│  ├─ header.html               # 顶栏
│  ├─ status-bar.html           # 状态条 / 进度条
│  ├─ tabs.html                 # 标签页 + 面板占位
│  ├─ table.html                # 表格（列/多选/排序约定）
│  ├─ form-controls.html        # 按钮/输入框/下拉/复选/多行文本
│  ├─ dialog.html               # 原生 <dialog> 模态框
│  ├─ log-panel.html            # 日志面板（.log-err/.log-warn/.log-ok/.log-cmd/.log-info/.log-out/.log-diag）
│  ├─ toast.html                # 提示 / Toast 容器
│  ├─ empty-state.html          # 空状态
│  ├─ components.css            # 通用组件样式（颜色只引用 tokens 变量）
│  ├─ README.md                 # 组件清单、锚点表、替换与自检说明
│  └─ fixtures/                 # 组件自检用最小 labels/actions/ui.config 样例
├─ js/
│  ├─ ui-core.js                # 经典脚本：data-action 委托、i18n、toast、dialog、进度、日志、复制、快捷键
│  └─ README.md
├─ preview/
│  ├─ preview.html              # 离线预览页（file:// 直接打开，无后端/无 fetch/无 localStorage）
│  ├─ preview.css               # 预览页布局（只用 tokens 变量）
│  ├─ mock.js                   # 中性示例数据 + 动作注册 + 交互演示
│  ├─ labels.zh-CN.json         # 预览文案（mock.js 内嵌一份同步副本）
│  ├─ ui.config.json            # 预览表格列配置示例（data-list="demo-items"）
│  ├─ preview.bat / preview.ps1 # 一键打开预览（PowerShell 版 -Check 可先跑 check_ui.py）
│  └─ README.md
├─ scripts/package/
│  ├─ common.ps1                # Windows 打包骨架函数（-Help / -SelfTest）
│  ├─ common.sh                 # Linux/Bash 打包骨架函数（--help / --self-test）
│  └─ README.md                 # --ui-dir/--backend/--product/--version 接口约定与调用示例
├─ tools/
│  ├─ check_ui.py               # 静态检查（HTML/CSS/JS/JSON；--self-test）
│  ├─ snapshot_ui.py            # UI 目录快照（校验文件数/大小/SHA256 + manifest.json；--self-test）
│  ├─ README.md
│  └─ tests/                    # unittest 回归测试（check_ui / snapshot_ui）
├─ docs/
│  └─ BOTYARD-WEB-UI-SPEC.md    # 统一规范（命名、CSS 变量、允许/禁止、预览/检查/快照/打包、版本/引入/评审）
├─ assets/
│  ├─ icons.svg                 # 通用占位 SVG 图标 sprite（currentColor）
│  └─ README.md                 # 字体栈与离线资源说明
└─ examples/minimal-shell/
   ├─ index.html                # 最小示例壳页（vendor 方式组合共享包）
   ├─ shell.css / actions.js / labels.zh-CN.json / labels.js / ui.config.json
   └─ README.md
```

## 快速开始（在共享包根目录执行）

```powershell
# 1) 离线预览组件效果（双击 preview\preview.bat 也可以）
pwsh -File .\preview\preview.ps1
pwsh -File .\preview\preview.ps1 -Check   # 先跑静态检查，通过后再打开

# 2) 静态检查
python tools/check_ui.py --ui-dir preview
python tools/check_ui.py --ui-dir examples/minimal-shell
python tools/check_ui.py --ui-dir components --config components/fixtures/ui.config.json --labels components/fixtures/labels.json --actions components/fixtures/actions.json
python tools/check_ui.py --self-test
python -m unittest discover -s tools/tests -v

# 3) 快照（默认备份根在目标 ui 同级 backups/）
python tools/snapshot_ui.py --ui-dir preview --reason "调整前"
python tools/snapshot_ui.py --self-test

# 4) 打包骨架自测（不执行真实打包）
pwsh -File .\scripts\package\common.ps1 -Help
pwsh -File .\scripts\package\common.ps1 -SelfTest
```

```bash
# Linux / Git Bash
bash scripts/package/common.sh --help
bash scripts/package/common.sh --self-test
```

正式工具中的检查命令（示例）：

```bash
python tools/check_ui.py --ui-dir webui \
  --config webui/config/ui.config.json \
  --labels webui/i18n/labels.zh-CN.json \
  --actions webui/js/actions.js
```

> `check_ui.py` 支持缺省自动发现（`<ui-dir>/ui.config.json`、`<ui-dir>/labels.zh-CN.json`、`<ui-dir>/actions.js|actions.json|js/actions.js|mock.js`、`tokens/theme.css`），缺省输入缺失时给出警告并跳过，显式传入却缺失则报错；退出码 `0` 通过 / `1` 存在错误 / `2` 用法或目录错误。

## 两工具如何引入

build-gui 自己的 UI 源目录保持 `webui/`（不改名 `ui/`）；EtherCAT Master 的 UI 在 `Master/ui/`。两工具**二选一**引入共享包：

1. **vendor 拷贝 + 记录 VERSION（推荐）**
   - 在工具 UI 目录下建立 `vendor/botyard-ui-common/<VERSION>/`，拷入 `VERSION`、`tokens/theme.css`、`components/components.css`、`js/ui-core.js`，组件 HTML 片段按需拷入页面/对话框目录并按 `components/README.md` 替换 `id`/`data-action`/`data-i18n`；
   - 在工具 UI 的 `README-UI.md` / `VENDORED.md` 记录：共享包版本、来源 commit、引入日期、是否有本地改动（默认不允许就地改 vendor 副本，改动需回传共享包评审）；
   - 升级时整体替换 vendor 目录、更新记录并重跑 `check_ui.py` 与预览。
   - 最小可运行示例见 `examples/minimal-shell/`。
2. **只读引用**
   - 直接相对路径引用共享包的 `tokens/`、`components/`、`js/`；仍须在 `VENDORED.md` 记录所用 `VERSION`/commit；打包/发布时确保共享文件随产物或构建暂存可用，不假设目标机存在共享目录。

组件与 `ui-core.js` 不直接调用后端：所有后端访问走各工具自己的 `api.js` 适配器（`call(action, payload)` 或工具自己的接口封装），因此 build-gui 的本地 HTTP/SSE 与 Master 的 WebView 绑定/本地服务都可复用同一套静态组件。

## 变更与评审流程

- **维护**：共享包由 build-gui 组长牵头维护（版本、CHANGELOG、整体评审）；EtherCAT Master 组长复核并对通用组件/深色主题/规范提出补充或扩展。**避免两工具同时改同一共享文件**。
- **流程**：
  1. 在共享包内提出改动（只改共用静态资产/规范；不引入业务字段、后端、安装器、工具链构建命令、外链资源）；
  2. 运行全部自检（`check_ui --self-test`、`unittest`、`check_ui --ui-dir preview`/`components`/`examples/minimal-shell`、`common.ps1 -SelfTest`、`common.sh --self-test`）；
  3. 按 SemVer 更新 `VERSION` 并写 `CHANGELOG.md`；破坏性变更需 Master 组长确认；
  4. 本地提交（中文 commit message，说明版本与变更点；当前无远端，不 push）；
  5. 两工具按「引入方式」同步新版本并各自验证。
- **回滚**：共享包本身由本地 git 管理，可回退 commit/版本后重新 vendor；工具侧 UI 改动前用 `tools/snapshot_ui.py` 备份（`backups/<name>-<时间戳>/`），发布侧保留旧版本归档与 `SHA256SUMS`。
- **Master 组长可复核/扩展的文件**：`tokens/theme.css`（深色主题/语义 token）、`components/`（通用组件与 fixtures）、`js/ui-core.js`（通用纯前端工具）、`preview/`（中性演示场景）、`docs/`、`assets/`、`examples/`、`tools/` 与 `scripts/package/` 的通用基础设施。约束与扩展说明见 `docs/BOTYARD-WEB-UI-SPEC.md` 第 7.4 节与各子目录 README。

## 版本号规则（SemVer）

| 变更类型 | 版本号 | 示例 |
|---|---|---|
| 破坏性：重命名/删除 `data-ui`、`id` 约定、token 变量、`ui-core.js` API、打包函数签名/产物命名规则 | **major** | 1.0.0 |
| 向后兼容新增：新组件、新 token、新工具函数、新检查规则/打包函数 | **minor** | 0.2.0 |
| 文档修正、样式微调、bug 修复、不改变接口的自测/示例 | **patch** | 0.1.1 |

`VERSION`、`CHANGELOG.md`、`js/ui-core.js` 的 `version`、`tools/check_ui.py` 与 `tools/snapshot_ui.py` 的 `TOOL_VERSION` 同步更新。

## 共享与不共享边界

- **共用**：设计 token/CSS 变量与主题；通用组件 HTML 片段与样式；`data-ui`/`id`/`data-action`/`data-i18n` 命名与工具 JS；离线预览 harness；检查/快照工具；打包脚本骨架（参数化 `--ui-dir/--backend/--product/--version`）；规范文档；最小离线资源（通用占位图标/字体栈）。
- **不共用**：后端与业务逻辑；各业务页面与数据契约；工具链构建命令（PyInstaller/CMake/Inno 等）；安装器；品牌图标与版本资源；各工具私有 UI（build-gui 的 `webui/`、Master 的 `Master/ui/`）及其业务 JS/API 适配器。

## 相关文档

- `docs/BOTYARD-WEB-UI-SPEC.md`：统一规范（命名、CSS 变量、文案/配置、允许/禁止、预览/检查/快照/打包流程、版本/引入/评审、两工具差异）
- `tokens/README.md`、`components/README.md`、`js/README.md`、`preview/README.md`、`scripts/package/README.md`、`tools/README.md`、`assets/README.md`、`examples/minimal-shell/README.md`
- 上游规划：`C:\Users\LuoXuan\.orca\bots\build-gui\memory\wp-html\h0-bg-plan.md`（第 4、6、7 节）
