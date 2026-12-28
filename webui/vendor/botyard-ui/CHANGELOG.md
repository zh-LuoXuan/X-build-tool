# 变更记录（CHANGELOG）

本文件记录 `botyard-ui-common` 共享包的版本变更；版本号遵循 SemVer（规则见 `README.md` / `docs/BOTYARD-WEB-UI-SPEC.md`）。

## 0.1.0 - 2026-12-28

首个最小集版本（Phase 1 / WP-HTML H1-BG-1）：只含共享静态资产、规范与工具脚本，不含任何业务页面/后端/协议/安装器/工具链构建命令。

### 新增

- **根文件**：`VERSION`（0.1.0）、`README.md`（定位/引入方式/变更与评审流程/版本规则）、`CHANGELOG.md`、`.gitignore`、`.gitattributes`。
- **tokens/**：`theme.css`（`:root` 设计令牌：颜色/字体栈/字号/圆角/间距/控件高度/阴影/日志配色，默认值对齐 build-gui `buildgui/ui.py:105-110` 与 `ui.py:406-423`；含 `[data-theme="dark"]` 覆盖示例）、`README.md`。
- **components/**：`header.html`、`status-bar.html`、`tabs.html`、`table.html`、`form-controls.html`、`dialog.html`、`log-panel.html`、`toast.html`、`empty-state.html`、`components.css`、`fixtures/`（最小 labels/actions/config 自检样例）、`README.md`；纯结构/样式/占位，无业务字段，含 `[可改]`/`[勿改]` 注释。
- **js/**：`ui-core.js`（经典脚本：`data-action` 事件委托与注册表、i18n 文案应用、Toast、原生 `<dialog>`、进度变量、日志面板、剪贴板回退、快捷键、元素收集；无 fetch/localStorage/ES module）、`README.md`。
- **preview/**：离线静态预览 harness（`preview.html` + `preview.css` + `mock.js` + `labels.zh-CN.json` + `ui.config.json` + `preview.bat` + `preview.ps1` + `README.md`），覆盖导航/表格（多选、排序、空状态）/日志（全分级、复制、清空、自动滚动、诊断行）/模态/状态条/进度/Toast/表单/深色主题/快捷键，可直接 `file://` 双击打开。
- **scripts/package/**：`common.ps1`、`common.sh`（版本校验/读取、时间戳、产物与发布目录命名、SHA256 与 SHA256SUMS、manifest.json、旧版本归档、回退检查、`--ui-dir/--backend/--product/--version` 通用参数解析；`-Help`/`--help` 与 `-SelfTest`/`--self-test`；不含任何工具链构建命令）、`README.md`（接口约定与调用示例）。
- **tools/**：`check_ui.py`（HTML/CSS/JS/JSON 静态检查：id 唯一、data-action 注册、data-i18n 键存在、JS 引用 id、片段/内联 script、on* 事件、内联 style 白名单、硬编码颜色、外链 CDN、labels/config JSON 合法、表格列与 config 一致、快捷键动作；中文报告与统计；`--self-test` 18 项）、`snapshot_ui.py`（备份到 `<backup-root>/<name>-<时间戳>/`，默认目标 ui 同级 `backups/`；文件数/大小/SHA256 校验；`manifest.json`；`--self-test`）、`README.md`、`tests/`（unittest 回归）。
- **docs/**：`BOTYARD-WEB-UI-SPEC.md` 统一规范（`data-ui="<area>.<component>[.<variant>]"` 推荐 + kebab 兼容、`id="ui-<area>-<name>"`、`data-action/data-i18n/data-list/data-column/data-view/data-bind/data-testid`、`[可改]/[勿改]`、CSS 变量与主题、文案/配置外置、允许/禁止项、预览/检查/快照/打包流程、共享包版本/引入/变更约定、两工具差异与私有部分、复核接口）。
- **assets/**：`icons.svg`（14 个通用占位图标 symbol，currentColor）、`README.md`。
- **examples/minimal-shell/**：最小示例壳页（vendor 方式组合 tokens/components/ui-core.js，`labels.zh-CN.json`/`labels.js`/`actions.js`/`ui.config.json`/`shell.css`/`README.md`），可通过 `check_ui.py`。

### 已知边界 / 后续

- 共享包当前为本地 git 仓库，无远端、不 push；两工具对共享包的 vendor 引入与 `VENDORED.md` 记录在各自 Phase 1/2 落地。
- 共享组件不含业务字段；业务页面、API 契约、后端与打包私有实现由两工具各自维护。
- `preview/mock.js` 与 `examples/minimal-shell/labels.js` 因 `file://` 不能 `fetch` JSON 而内嵌文案副本；正式工具在本地 HTTP 服务下应直接加载 labels JSON 或由后端注入。
