# Botyard Web UI 统一规范（BOTYARD-WEB-UI-SPEC）

- 适用对象：`build-gui`（HTML 版）与 `EtherCAT Master GUI`（HTML 版）共用的静态 UI 共享包 `E:\Botyard-hand\botyard-ui-common\`，以及两工具各自的 UI 目录。
- 共享包版本：**0.1.0**（版本号记录在根目录 `VERSION`，变更见 `CHANGELOG.md`）。
- 定位：两工具共用的**静态资产与规范**（tokens / 通用组件 / 工具 JS / 离线预览 harness / 检查与快照脚本 / 打包骨架 / 规范文档 / 离线资源）。**不包含**任何业务页面、后端与业务逻辑、协议、安装器、品牌图标与版本资源。
- 硬约束：不安装/下载依赖（前端零构建、零运行时依赖；工具脚本仅用 Python 3 标准库 / PowerShell / Bash）；不引入外链 CDN、外部字体或大文件；运行时不联网。

---

## 1. 共享边界与目录约定

### 1.1 目录布局

```
E:\Botyard-hand\botyard-ui-common\            # 共享包（本仓库，git 管理）
├─ VERSION / CHANGELOG.md / README.md / .gitignore
├─ tokens/             # 设计令牌与主题（theme.css 唯一允许颜色字面量）
├─ components/         # 通用组件 HTML 片段 + components.css + fixtures/ 自检样例
├─ js/                 # ui-core.js 共享纯前端工具（data-action 委托 / i18n / toast / dialog / log / shortcuts）
├─ preview/            # 离线静态预览 harness（preview.html + mock.js + preview.bat/ps1）
├─ scripts/package/    # 打包脚本骨架 common.ps1 / common.sh（无工具链构建命令）
├─ tools/              # check_ui.py / snapshot_ui.py / tests/
├─ docs/               # 本规范
├─ assets/             # 最小离线资源（占位 SVG 图标集、字体栈说明）
└─ examples/           # 最小示例壳页（vendor 组合示例）
```

各工具 UI 源目录保持自己的命名，互不合并：

- **build-gui**：`E:\Botyard-hand\botyard-build-gui\webui\`（保持 `webui/`，不改名 `ui/`）。
- **EtherCAT Master GUI**：`Master/ui/`（以主站方案为准）。
- 两工具各自的业务页面、数据契约、后端、安装器与图标/版本资源均留在各自仓库，**不进入共享包**。

### 1.2 共用且仅共用

| 共享内容 | 共享包位置 | 说明 |
|---|---|---|
| 设计 token / CSS 变量与主题 | `tokens/theme.css` | 默认值对齐 build-gui 旧 tk 调色板；含 `[data-theme="dark"]` 覆盖示例 |
| 通用组件结构/样式 | `components/*.html`、`components/components.css` | 顶栏、状态条/进度条、标签页、表格、按钮/输入/下拉/复选、模态、日志面板、Toast、空状态；**纯结构占位，无业务字段** |
| 前端约定与工具 JS | `js/ui-core.js` + 本规范 | `data-ui`/`id`/`data-action`/`data-i18n` 命名、事件委托、文案应用、Toast/模态/日志/进度辅助、快捷键 |
| 离线预览 harness | `preview/` | 双击即可 `file://` 打开，无后端；两工具可复用结构 |
| 检查/快照工具 | `tools/check_ui.py`、`tools/snapshot_ui.py` | 纯 Python 3 标准库 |
| 打包脚本骨架 | `scripts/package/common.ps1`、`common.sh` | 版本/时间戳/命名/SHA256/发布目录/归档/回退检查；**不含** PyInstaller/CMake/Inno 命令 |
| 离线资源 | `assets/icons.svg` | 通用占位图标（currentColor）；字体用系统字体栈 |
| 规范文档 | `docs/BOTYARD-WEB-UI-SPEC.md` | 本文档 |

**不共享**：后端与业务逻辑、各业务页面与数据契约、安装器与图标/版本资源、工具链构建命令、产品品牌资源。

---

## 2. 命名与锚点约定

### 2.1 `data-ui`（稳定组件/元素注册名）

- **推荐写法**：`data-ui="<area>.<component>[.<variant>]"`，全小写 ASCII，段内使用 kebab-case（`[a-z][a-z0-9]*(-[a-z0-9]+)*`），最多 3 段。
  - `<area>`：所在区域/工具（共享通用组件统一用 `common`；工具业务页面用 `build`、`env`、`master`、`chart` 等）。
  - `<component>`：组件名（如 `header`、`statusbar`、`tabs`、`table`、`form`、`dialog`、`log-panel`、`toast`、`empty-state`）。
  - `<variant>`：可选变体/子结构（如 `common.tabs.panels`、`common.toast.stack`、`common.button.primary`）。
- **同时兼容 kebab/semantic 旧写法**：`data-ui="data-table"`、`data-ui="log-panel"` 仍可通过检查，但会给出警告，建议逐步迁移到 `area.component[.variant]`。
- `data-ui` 是 JS/自动化测试/文档引用的稳定锚点，**不承载业务动作**（业务动作由 `data-action` 表达）；改名属于破坏性变更（需评审并提升 major 版本）。
- 示例：`<header data-ui="common.header">`、`<table data-ui="common.table" data-list="entries">`、`<div data-ui="common.log-panel">`。

| 共享组件 | `data-ui` |
|---|---|
| 顶栏 | `common.header` |
| 状态条 / 进度条 | `common.statusbar`、`common.progress` |
| 标签页 | `common.tabs`、`common.tabs.panels` |
| 表格 | `common.table` |
| 表单/按钮 | `common.form`、`common.button.*`、`common.input` 等（片段内用 `common.form` 包裹） |
| 模态 | `common.dialog` |
| 日志面板 | `common.log-panel`、`common.log` |
| Toast | `common.toast.stack` |
| 空状态 | `common.empty-state` |

### 2.2 `id`（唯一锚点）

- 推荐格式：`id="ui-<area>-<name>"`（如 `ui-build-compile`、`ui-common-log-body`、`ui-preview-status-text`）。
- 在**同一 UI 应用内全局唯一**（`check_ui.py` 扫描目录内所有 HTML 片段并校验重复）；修改 id 视为破坏性变更。
- JS 引用 id 的静态检查支持以下模式（`check_ui.py` 尽力检查，被引用 id 必须在 HTML 中存在）：
  - `document.getElementById('ui-...')`
  - `BotyardUI.byId('ui-...')` / `byId('ui-...')`
  - `document.querySelector('#ui-...')` / `querySelectorAll('#ui-...')`（简单 id 选择器）
  - 动态拼接的 id（如 `'ui-row-' + n`）无法静态检查，由开发与测试保证。

### 2.3 `data-action`（行为契约）

- HTML 只写动作名；事件由 `js/ui-core.js` 统一委托给 `actions` 注册表，**禁止内联 `onclick` 等 `on*` 属性**。
- 命名推荐：`<area>.<verb>` 或 `<area>.<object>.<verb>`（全小写、可含数字/连字符/点，不含空白），例如：`build.compile`、`artifacts.paste`、`git.branch.checkout`、`dialog.close`、`log.clear`、`tabs.select`。
- 动作名必须出现在 action 注册清单中，`check_ui.py` 支持以下登记方式（任选其一，工具可在私有 `actions.js` 中采用）：
  1. `BotyardUI.registerActions({ 'build.compile': function (ctx) { ... }, ... })`（**推荐**，预览 `mock.js` 与示例 `actions.js` 采用）；
  2. `BotyardUI.registerAction('build.compile', function (ctx) { ... })`；
  3. `window.BotyardActions = { 'build.compile': function (ctx) { ... } }`（或 `ACTIONS` / `actions` 变量对象）；
  4. JSON 动作清单：字符串数组（`["build.compile", ...]`）、对象键、或 `{"actions": [...]}`（`--actions` 指向 `.json` 时）。
- 一个动作可在多个元素上复用；同一元素只保留一个 `data-action`（通过 `ctx.element`/`dataset` 区分参数）。
- 事件委托行为：点击 `[data-action]` 元素调用 `handler({ action, element, event })`；非原生按钮/链接的 `role="button"` 元素支持 Enter/Space 触发；未注册动作仅在控制台警告。

### 2.4 `data-i18n`（文案外置）

- 规范键：`data-i18n="<area>.<group>.<name>"`（扁平键，如 `build.actions.compile`、`common.log.clear`、`preview.status.ready`），键必须在 `i18n/labels.zh-CN.json`（或 `--labels` 指定文件）中存在（缺键 `check_ui.py` 报错）。
- 变体属性（`ui-core.js` 同样应用）：`data-i18n-placeholder`、`data-i18n-title`、`data-i18n-aria-label`。
- `data-i18n` 放在**叶子元素**上（避免 `textContent` 覆盖子元素结构）；带图标按钮把 `data-i18n` 放在文字 `<span>` 上。
- HTML 中的中文仅作默认占位；文案权威来源是 labels JSON（工具运行时可替换为其他语言）。
- 约束：JS 不得硬编码 UI 文案，只能通过键读取（`BotyardUI.labelText(key)` / 各工具自己的 i18n 读取）；日志/错误信息由后端或 mock 示例数据产出，不受此限。
- 预览 `preview/` 与示例 `examples/` 因需 `file://` 直接打开（不能 `fetch` JSON），在 `mock.js`/`labels.js` 中内嵌一份与 JSON 一致的文案表；正式工具运行在本地 HTTP 服务下时应直接加载 JSON 或由后端注入。

### 2.5 视图、列表与配置锚点

| 属性 | 用途 | 示例 / 约定 |
|---|---|---|
| `data-view` | 视图容器（页面/标签面板） | `<section data-view="build">`（build-gui 取值 `build/env/vscode/cmake`；其他工具按需） |
| `data-list` | 表格/列表容器键，对应 `ui.config.json` 的 `tables.<key>` | `<table data-list="entries">` |
| `data-column` | 列键，放在 `th`/`td`（或列元素）上，与 `config.tables.<list>.columns[].key` 一致 | `<th data-column="variant">` |
| `data-bind` | 只读状态绑定名（文本/进度/计数/禁用等），供 JS 更新 | `data-bind="status.text"`、`data-bind="status.progress"` |
| `data-testid` | 自动化测试/验收定位，不参与业务，不替代 id/data-ui | `data-testid="compile-button"` |
| `data-theme` | 根节点主题切换 | `<html data-theme="dark">` |
| `data-tab` / `data-sort-key` / 自定义 `data-*` | 动作参数（由 `ctx.element.dataset` 读取） | `data-tab="table"`、`data-sort-key="name"` |

表格约定：
- 列顺序/宽度/是否可排序由 `ui.config.json` 的 `tables.<list>.columns` 决定；`data-column` 必须与配置列键集合一致（缺失/多余为错误，顺序不一致为警告）。
- 多选行用复选框（`.ui-checkbox`），选中行加 `.is-selected`；排序表头用 `aria-sort="none|ascending|descending"`，排序按钮放 `data-sort-key`。
- 列宽建议由工具 JS 依据配置设置 CSS 自定义属性（如 `--col-width`）或列元素宽度，**不要写内联 style 颜色**。

### 2.6 `[可改]` / `[勿改]` HTML 注释

- 每个可编辑区域前写：`<!-- [可改] 区域名：可改文字/顺序/显隐/增删控件；勿改 id/data-ui/data-action/data-i18n 键 -->`
- 交互依赖结构写：`<!-- [勿改] 说明：JS/样式依赖此结构与 id/data-ui -->`
- 老板可直改范围：标有 `[可改]` 的区域、`labels` 文案值、`ui.config.json` 的显隐/列顺序/列宽、自身工具的主题覆盖文件颜色值；改动后必须能通过 `check_ui.py` 并在预览确认。

---

## 3. CSS 变量与主题

### 3.1 令牌（`tokens/theme.css`）

- `tokens/theme.css` 是共享包中**唯一允许出现颜色字面量**（`#hex` / `rgb()` / `rgba()` / `hsl()` / `hsla()` / `hwb()` / `lab()` / `lch()` / `oklab()` / `oklch()` / `color()`）的 CSS 文件。
- 默认值对齐 build-gui 旧 tk 调色板（`buildgui/ui.py:105-110` 与 `ui.py:406-423` 日志色）：
  - 基础：`--color-bg`、`--color-card`、`--color-border`、`--color-text`、`--color-muted`、`--color-accent`、`--color-accent-dark`、`--color-hover`、`--color-tab`。
  - 语义：`--color-accent-text`、`--color-surface-alt`、`--color-border-strong`、`--color-focus-ring`、`--color-overlay`、`--color-shadow`、`--color-transparent`、`--color-danger*`、`--color-warn*`、`--color-ok*`、`--color-info*`。
  - 日志：`--color-log-bg`、`--color-log-text`、`--color-log-err`、`--color-log-warn`、`--color-log-ok`、`--color-log-cmd`、`--color-log-info`、`--color-log-out`、`--color-log-time`。
  - 字体/字号：`--font-ui`、`--font-mono`、`--font-size-xs..xl`、`--font-size-log`、`--line-height-tight/normal`。
  - 圆角/间距/控件高度/阴影：`--radius-sm/md/lg/pill`、`--space-1..6`、`--control-height-sm/默认/lg`、`--shadow-sm/md/lg`。
- **其余 CSS 只能通过 `var(--...)` 引用颜色**，禁止任何颜色字面量（`check_ui.py` 强制；`--tokens` 指向的 theme.css 除外，缺省自动识别 `tokens/theme.css`、`styles/theme.css`、`theme.css`）。
- 布局宽高/列宽等尺寸不放 `theme.css`，放各工具自己的 `layout.css` 或 `ui.config.json`；组件尺寸用 `--space-*`/`--radius-*`/`--control-height*` 或组件 CSS 内像素值。
- 深色主题：在 `<html>` 或 `<body>` 设置 `data-theme="dark"` 即切换到 `tokens/theme.css` 中的示例覆盖值；各工具可在自己的覆盖 CSS 中重定义同名变量（如品牌色），但不得改动共享 `theme.css` 的默认值结构（除非按变更流程评审）。

### 3.2 组件样式与日志级别类名

- 通用组件类名统一 `ui-` 前缀（`.ui-header`、`.ui-btn`、`.ui-table`、`.ui-dialog`、`.ui-log-panel`、`.ui-toast`、`.ui-empty` 等）；预览/工具页面专属布局类名可自定义，但同样不得写颜色字面量。
- 日志级别类名**固定**（与 build-gui 旧版对应）：
  - `.log-err`（错误）、`.log-warn`（警告）、`.log-ok`（成功）、`.log-cmd`（命令）、`.log-info`（信息）、`.log-out`（普通输出）；可选 `.log-diag`（可点击诊断行，带下划线）、`.log-line`、`.log-time`、`.log-text`。
- 日志面板颜色只通过 `--color-log-*` 变量，日志文本由各工具 JS 用 `textContent` 写入（不使用 `innerHTML` 拼接日志内容，避免注入与样式风险）。

### 3.3 内联样式白名单

- HTML 中**禁止**内联 `style=` 属性；**唯一白名单**：整段声明全部是 CSS 自定义属性（以 `--` 开头）且值中不含任何颜色字面量，例如 `style="--progress: 60%"`。
- 动态数值统一由 JS 设置 CSS 自定义属性（如 `element.style.setProperty('--progress', '60%')`），组件 CSS 用 `var(--progress, 0%)` 读取；不得用 JS 直接写颜色/内联样式块。
- 禁止内联 `<style>` 块、禁止内联 `<script>`（完整页面的外部本地脚本 `<script src="...">` 允许；HTML 片段禁止任何 `<script>`）。

---

## 4. 文案与配置外置 JSON

### 4.1 `i18n/labels.zh-CN.json`

- 扁平 JSON 对象：`{"<key>": "<文案>", ...}`；键非空字符串、值必须字符串；UTF-8；不允许注释/尾逗号（`check_ui.py` 校验 JSON 合法与格式，缺 `data-i18n` 键报错）。
- 缺省回退 `zh-CN`；其他语言可新增同键文件（如 `labels.en-US.json`），不改变 HTML 中的键。
- 老板改文案只改 labels 文件，不改 HTML/JS。

### 4.2 `config/ui.config.json`

推荐结构（示例见 `preview/ui.config.json` 与 `examples/minimal-shell/ui.config.json`）：

```json
{
  "schemaVersion": 1,
  "defaultView": "build",
  "views": { "build": { "labelKey": "tabs.build", "visible": true, "order": 1 } },
  "panels": { "log": { "visible": true, "height": 240 } },
  "tables": {
    "entries": {
      "labelKey": "table.entries.title",
      "columns": [
        { "key": "select", "labelKey": "table.entries.selectAll", "width": 40, "sortable": false },
        { "key": "name", "labelKey": "table.entries.name", "width": 220, "sortable": true }
      ]
    }
  },
  "shortcuts": { "F2": "build.refresh" }
}
```

校验规则（`check_ui.py`）：
- JSON 合法、顶层为对象；`tables` 必须为对象，每表 `columns` 为数组，列可为字符串（列键）或对象 `{key, labelKey?, width?, sortable?}`；列 key 不可重复。
- `tables.<list>.labelKey` 与列 `labelKey` 在 labels 已加载时必须存在于 labels。
- `tables.<list>.columns[].key` 与 HTML 中 `data-list="<list>"` 内 `data-column` 集合一致：缺失/多余列为**错误**，顺序不一致为**警告**；HTML 有 `data-list` 但配置未定义、或配置有表但 HTML 无对应 `data-list` 为**警告**（可能由 JS 动态生成）。
- `shortcuts` 为对象：键为组合键（如 `F2`、`Ctrl+Shift+P`），值必须为已注册动作名（未知动作报错）；浏览器保留键（`F5/F11/F12/Ctrl+W/Ctrl+T/Ctrl+N/Ctrl+L/Alt+F4`）给出警告。默认不绑定快捷键，工具按需启用。

### 4.3 快捷键约定

- 推荐只绑定 `F1–F4`、`F6–F10` 与 `Ctrl/Alt(+Shift)+字母/数字`；避免浏览器保留键。
- 仅在焦点不位于 `input/textarea/select/contentEditable` 时生效（`ui-core.js` 已处理）；页面失焦不生效。
- 默认快捷键由各工具 `ui.config.json` 的 `shortcuts` 声明，运行时通过 `BotyardUI.registerShortcut(combo, action)` 注册；冲突时由工具提示用户，不覆盖浏览器保留键行为。

---

## 5. 允许与禁止项

### 5.1 允许

- 在 `[可改]` 区域修改文字/顺序/显隐/增删通用控件；修改 labels 文案；修改 `ui.config.json` 的显隐/列顺序/列宽/开关；新增只使用 CSS 变量的样式类。
- 各工具新增自己的页面、业务组件（私有，不进入共享包）、`api.js` 后端适配器、业务动作注册。
- 工具需要覆盖品牌色/主题色时，把覆盖文件命名为该工具的 `styles/theme.css` 或 `tokens/theme.css`（或通过 `--tokens` 显式指定），`check_ui.py` 会把该文件视为 tokens 文件允许颜色字面量；其余组件/布局 CSS 仍只能 `var(--color-*)`。覆盖文件按各工具规范管理，不修改共享包里的 vendor 副本。
- 注释与文档中的链接（如 `<!-- 参考 https://... -->`、`<a href="https://...">文档</a>`、Markdown 文档链接）。

### 5.2 禁止

| 禁止项 | 说明 / 检查规则 |
|---|---|
| HTML 片段内 `<script>` | 片段只放结构与占位；完整页面只允许本地外部 `<script src="...">` |
| 内联 `<script>` 内容 / 内联 `<style>` 块 | 所有脚本/样式放外部文件 |
| 内联 `on*=` 事件属性 | 统一用 `data-action` + 注册表 |
| 内联 `style=`（白名单除外） | 仅允许纯 CSS 自定义属性 `--*` 且不含颜色字面量 |
| 硬编码颜色 | HTML 与非 tokens CSS 禁止 `#hex/rgb()/hsl()` 等；颜色只能来自 `tokens/theme.css` 变量 |
| 外链 CDN / 外部资源 | 禁止 `http(s)://` 或 `//` 的脚本、样式、图片、字体、`url()`、`@import`；`<a href>` 文档链接与注释允许 |
| 外链字体/大文件/外部图片 | 仅使用系统字体栈与本地小体积 SVG；品牌图标各工具私有 |
| 业务字段进入共享包 | 共享组件/预览/示例只用中性占位数据（如“示例工程”“示例条目”），不得出现 build-gui/Master 业务字段、协议数据、真实固件仓内容 |
| `fetch` / 后端调用进共享组件与 `ui-core.js` | 后端访问只走各工具自己的 `api.js` 适配器；共享静态资产零网络依赖 |
| JS 硬编码 UI 文案 | JS 只能按 `data-i18n` 键读取 labels（mock 示例数据与后端日志例外） |
| 工具链构建命令进共享打包骨架 | `common.ps1`/`common.sh` 只放通用版本/命名/哈希/归档/回退函数，不放 PyInstaller/CMake/Inno 命令 |

### 5.3 预览 `file://` 兼容约束

- `preview/` 与 `examples/` 使用经典 `<script src="...">`，**不使用** ES module、`fetch`、`localStorage`、外链资源；直接双击 `preview.bat` / `preview.ps1` 即可打开。
- 正式工具页面可运行在本地 HTTP 服务（build-gui 方案 A）或 WebView 壳（Master）下，通过各自 `api.js` 访问后端；共享组件与 `ui-core.js` 保持零网络依赖，两种运行方式均可复用。

---

## 6. 预览、检查、快照、打包流程

### 6.1 标准流程（老板可直改）

1. **改前快照**：`python tools/snapshot_ui.py --ui-dir <工具 UI 目录> --reason "调整前"`（默认备份到目标 UI 同级 `backups/<name>-<时间戳>/`，含 `manifest.json` 清单与文件数/大小/SHA256 校验）。
2. **改界面**：改 `[可改]` 区域 / labels 文案 / `ui.config.json` / 主题覆盖；不改 `id`、`data-ui`、`data-action`、`data-i18n` 键等锚点。
3. **预览确认**：
   - 共享组件：双击 `preview/preview.bat`（或 `pwsh -File preview/preview.ps1`；`-Check` 可先检查）→ 浏览器 `file://` 查看；
   - 工具界面：运行工具自己的预览（`webui/preview.bat` 或本地 HTTP 开发模式）并刷新。
4. **静态检查**：
   - 共享包内：`python tools/check_ui.py --ui-dir preview`、`python tools/check_ui.py --ui-dir components --config components/fixtures/ui.config.json --labels components/fixtures/labels.json --actions components/fixtures/actions.json`、`python tools/check_ui.py --ui-dir examples/minimal-shell`；
   - 工具内：`python tools/check_ui.py --ui-dir webui --config webui/config/ui.config.json --labels webui/i18n/labels.zh-CN.json --actions webui/js/actions.js`（缺省可自动发现 `<ui-dir>/ui.config.json`、`<ui-dir>/labels.zh-CN.json`、`<ui-dir>/actions.js` / `actions.json` / `js/actions.js` / `mock.js`）。
5. **打包**：各工具私有打包脚本完成构建；在复制产物到 `release/<product>-<version>-<os>-<arch>/` 后调用共享骨架 `Write-UiSha256Sums` / `Write-UiReleaseManifest` / `Backup-UiRelease` / `Test-UiRollbackReady`（PowerShell）或对应 `ui_*` 函数（Bash）。
6. **发布与回退**：保留旧版本归档与 `SHA256SUMS`；出问题用上一版归档或 `backups/<name>-<时间戳>/` 覆盖恢复 UI 目录。

### 6.2 `tools/check_ui.py` 规则与退出码

- 参数：`--ui-dir <dir>`（默认 `.`）、`--config <ui.config.json>`、`--labels <labels.json>`、`--actions <actions.js|actions.json>`、`--tokens <theme.css>`、`--exclude <目录名>`（可重复；默认排除 `vendor/node_modules/.git/backups/dist/__pycache__/.venv`）、`--self-test`。
- 缺省容错：未显式指定且未自动发现 config/labels/actions 时给出**警告并跳过**相关校验；显式指定但文件不存在为**错误**。
- 规则分类（错误使退出码非 0，警告不影响通过）：
  - `duplicate-id`、`empty-id`、`empty-action`、`invalid-action-format`、`empty-i18n`、`empty-column`、`empty-list`；
  - `unknown-action`（`data-action` 不在 actions 清单）、`missing-i18n`（`data-i18n*` 键不在 labels）；
  - `unknown-js-id`（JS `getElementById`/`byId`/`querySelector('#...')` 引用的 id 不存在于 HTML）；
  - `fragment-script`、`inline-script`、`inline-style-block`、`inline-event`、`inline-style`（白名单外）、`html-color-attr`；
  - `hardcoded-color`（HTML 或非 tokens CSS）、`external-cdn`（HTML 资源属性与 CSS `url()`/`@import` 外链）；
  - `invalid-json`、`labels-format`、`config-format`、`missing-config-label`、`unknown-shortcut-action`；
  - `missing-column`、`unknown-column`（config 与 `data-column` 集合不一致）、`data-ui-format`（`data-ui` 命名不合法）；
  - 警告（不影响退出码）：`data-ui-legacy`（旧式 kebab 命名）、`column-outside-list`、`table-not-in-html`、`table-not-in-config`、`column-order`、`missing-local-resource`、`reserved-shortcut`、未自动发现输入、`unparsed-actions` 等。
- 输出：中文报告（目标目录、解析到的 config/labels/actions/tokens、问题列表、统计、结果）。
- 退出码：`0` 通过（无错误，可有警告）；`1` 存在检查错误；`2` 用法错误或 `--ui-dir` 不存在。
- 自测：`python tools/check_ui.py --self-test`（18 项：涵盖干净样例、内联 onclick、硬编码颜色、未知 action、缺失 i18n 键、重复 id、外链 CDN、片段 script、内联 style 白名单、JS 未知 id、config 列不一致、非法 JSON、快捷键动作/保留键、容错缺省等）；回归测试 `python -m unittest discover -s tools/tests -v`。

### 6.3 `tools/snapshot_ui.py` 行为

- 参数：`--ui-dir <dir>`（必填）、`--backup-root <dir>`（缺省为目标 UI 同级的 `backups/`）、`--reason <文本>`、`--name <前缀>`（缺省目标目录名）、`--exclude <目录名>`（默认排除 `.git/__pycache__/node_modules`，并自动排除嵌套在 UI 目录内的备份根）、`--self-test`。
- 备份目录名：`<name>-<YYYYMMDD-HHMMSS>/`，同秒碰撞自动追加 `-2`、`-3`…；若 UI 目录为空（排除后）报错并退出非 0。
- 复制后逐文件校验文件数、总大小、每文件大小与 SHA256 与源目录一致；失败则清理半成品并报错退出 `1`。
- 备份目录保留 `manifest.json`：`schemaVersion`、`tool`、`name`、`reason`、`source`、`backup`、`timestamp`、`fileCount`、`totalBytes`、`excludes`、`files: [{path, size, sha256}]`。
- 退出码：`0` 成功；`1` 快照/校验失败；`2` 缺少 `--ui-dir` 等用法错误。

### 6.4 `scripts/package/` 骨架接口

- 参数语义：`--ui-dir`（工具 UI 源目录，必须存在）、`--backend`（后端入口/产物路径，由工具私有脚本解释）、`--product`（产品名，`[A-Za-z0-9][A-Za-z0-9._-]*`）、`--version`（SemVer）；可选 `--os`（默认 `win`，支持 `windows`/`linux`）、`--arch`（默认 `x64`，支持 `amd64`/`aarch64`）。
- 产物命名 `<product>-<version>-<os>-<arch>[.<ext>]`；发布目录 `<product>-<version>-<os>-<arch>/`；`SHA256SUMS` 为 `<hash>  <相对路径>`（LF、UTF-8 无 BOM，排除自身与 `manifest.json`）；`manifest.json` 记录 `product/version/os/arch/timestamp/notes/files`。
- 归档与回退：`Backup-UiRelease`/`ui_backup_release` 复制旧发布目录到 `<archive-root>/<name>-<timestamp>/` 并校验；`Test-UiRollbackReady`/`ui_rollback_ready` 要求至少 `Minimum` 个归档存在且 `SHA256SUMS` 校验通过。
- 验证：`pwsh -File scripts/package/common.ps1 -Help` / `-SelfTest`；`bash scripts/package/common.sh --help` / `--self-test`。**共享脚本不执行真实打包**，不含工具链构建命令。

---

## 7. 共享包版本、引入与变更约定

### 7.1 版本号规则（SemVer）

- 根目录 `VERSION` 记录当前版本（当前 `0.1.0`），`CHANGELOG.md` 按版本记录变更，`js/ui-core.js` 的 `version` 与 `tools/*.py` 的 `TOOL_VERSION` 同步更新。
- **major**：破坏性变更（重命名/删除 `data-ui`、`id` 约定、token 变量名、`ui-core.js` 公共 API、打包函数签名/产物命名规则）。
- **minor**：向后兼容新增（新组件、新 token、新工具函数、新检查规则中可能产生新警告的项）。
- **patch**：文档修正、样式微调、bug 修复、不改变接口的新增自测。
- 每次变更在 `CHANGELOG.md` 记录：版本、日期、变更点、是否破坏性、需要两工具同步的动作。

### 7.2 引入方式（二选一）

**方式 A：vendor 拷贝 + 记录 VERSION（推荐）**

1. 在工具 UI 目录建立 `vendor/botyard-ui-common/<VERSION>/`（或工具约定目录），拷入：
   - `VERSION`
   - `tokens/theme.css`
   - `components/components.css`（及所需 HTML 片段到页面/对话框目录，按 `components/README.md` 替换 id/data-action/data-i18n）
   - `js/ui-core.js`
2. 在工具 UI 的 `README-UI.md` 或 `VENDORED.md` 记录：共享包版本、来源 commit、引入日期、是否有本地改动（默认不允许就地改 vendor 副本；改动需回传共享包评审）。
3. 页面用相对路径引用 vendor 后的 CSS/JS；`tools/check_ui.py` 可复制到工具 `tools/` 或直接调用共享包路径。
4. 升级版本时整体替换 vendor 目录并更新 `VENDORED.md`/`CHANGELOG` 记录，运行 `check_ui.py` 与预览确认。

**方式 B：只读引用（同机/同仓多工具环境）**

- 工具脚本/打包脚本按相对路径直接引用共享包的 `tokens/`、`components/`、`js/`；仍须在工具 UI 的 `VENDORED.md` 记录所用 `VERSION`/commit；发布/打包时需确保共享包文件随产物或安装目录可访问（或打包前复制进构建暂存），不能假设目标机存在共享目录。

### 7.3 变更与评审流程

1. **谁维护**：共享包由 build-gui 组长牵头维护（`VERSION`、`CHANGELOG.md`、根 README、全局评审）；EtherCAT Master 组长复核并对通用组件/深色主题/规范提出补充或扩展。
2. **变更入口**：任何共享改动（`tokens/`、`components/`、`js/`、`preview/`、`scripts/package/`、`tools/`、`docs/`、`assets/`、`examples/`）先改共享包并跑完自检；**不要**两工具同时各自改同一共享文件。
3. **评审要求**：
   - 不引入业务字段/后端/协议/安装器/品牌资源/外链；
   - 不包含工具链构建命令（打包骨架只放通用函数）；
   - 通过 `python tools/check_ui.py --self-test`、`python -m unittest discover -s tools/tests -v`、`python tools/check_ui.py --ui-dir preview`（以及 `components`/`examples`）；
   - `common.ps1 -SelfTest`、`common.sh --self-test`；
   - 更新 `CHANGELOG.md` 与相应 README/规范；版本号按 SemVer 提升；
   - 破坏性变更需 Master 组长确认后同步两工具。
4. **同步到两工具**：共享包提交（中文 commit message 说明版本与变更）→ 两工具按 7.2 引入新版本并记录 → 各自跑预览与 `check_ui.py` → 各自私有打包验证。
5. **回滚**：共享包本身由 git 管理（本地提交，无远端）；回退到上一 commit/版本并重新 vendor；工具侧可用 `snapshot_ui.py` 的备份或旧发布归档回退。

### 7.4 给 Master 组长的复核/扩展接口

| 路径 | Master 组长可做 | 约束 |
|---|---|---|
| `tokens/theme.css` | 复核默认值；补充深色主题示例、通用语义 token（`:root` 与 `[data-theme="dark"]` 同步） | 不重命名已有 token（破坏性）；颜色字面量只在本文件 |
| `components/components.css`、`components/*.html` | 复核并补充通用组件/变体（无业务字段） | 同步 `components/fixtures/` 自检样例与 `components/README.md`；不写 `<script>`/内联样式/颜色/外链 |
| `js/ui-core.js` | 复核 API；补充通用纯前端工具 | 经典脚本、零外部依赖、无业务字段；同步 `js/README.md` 与自测 |
| `preview/` | 补充中性演示场景 | 同步 `preview.html`/`mock.js` 内嵌文案/`labels.zh-CN.json`；保持 `file://` 可开 |
| `docs/`、`assets/`、`examples/` | 补充规范说明、通用图标、示例 | 不加入品牌图标/版本资源/业务数据/外部资源 |
| `tools/`、`scripts/package/` | 复核规则与骨架；补充通用检查/打包基础设施 | 仅 Python 3 标准库/PowerShell/Bash；不含工具链构建命令、安装器逻辑 |

---

## 8. 两工具差异与各自私有部分

| 项 | build-gui（HTML 版，方案 A） | EtherCAT Master GUI（HTML 版） |
|---|---|---|
| UI 源目录 | `webui/`（保持不改名；页面、变量覆盖、业务 JS 在 `webui/` 内） | `Master/ui/`（以主站方案为准） |
| 后端与传输 | Python 逻辑层复用 + 本地 HTTP/SSE（`api.js` 适配） | C/C++ 后端 + 本地壳（WebView2/WebKitGTK 或本地服务/绑定）；实时链路（2ms 周期/SOEM、PDO/点云/压力渲染）留在原生 C++，HTML 只承载 UI |
| 业务页面/组件 | 构建/环境/VS Code/CMake/产物管理/产品管理/Git/合并/快捷键等页面（私有） | 主站业务页面与实时图表/曲线等业务组件（私有） |
| 共享组件接入 | vendor 拷入 `webui/` 并记录 VERSION；`data-action` 由 `webui/js/actions.js` 注册；后端调用走 `webui/js/api.js` | vendor 拷入 `Master/ui/` 并记录 VERSION；`api.js` 适配 WebView 绑定或本地服务；共享组件不依赖壳特有能力 |
| 打包 | 私有 `build_exe_web.ps1` / `tools/build_linux.sh` 等（PyInstaller、Low 完整性标签换标签 Move、Linux tar.gz/工具链缺口等私有实现），调用共享打包骨架通用函数 | 私有 CMake + Inno/便携包脚本，调用共享打包骨架通用函数 |
| 安装器/图标/版本资源 | 各自私有（共享包不含） | 各自私有（共享包不含） |
| 数据契约/接口 | 各工具自己的 API/事件契约（HTTP/SSE 或 WebView 绑定），只共享文档级约定（事件信封字段、错误码、取消语义） | 同左，各自实现；高频实时数据不使用 build-gui 的慢速 SSE 契约 |

共享包只保证**静态结构、样式、命名、工具函数与打包基础设施**可复用；两工具的业务差异全部留在各自 UI 目录与后端中。

---

## 9. 复核清单（提交/发布前）

- [ ] `python tools/check_ui.py --self-test` 全部通过；
- [ ] `python -m unittest discover -s tools/tests -v` 全部通过；
- [ ] `python tools/check_ui.py --ui-dir preview`、`--ui-dir examples/minimal-shell`、`--ui-dir components --config components/fixtures/ui.config.json --labels components/fixtures/labels.json --actions components/fixtures/actions.json` 通过；
- [ ] `pwsh -File scripts/package/common.ps1 -SelfTest`、`bash scripts/package/common.sh --self-test` 通过；
- [ ] 共享包内无 `__pycache__`/临时文件/备份目录（`git status` 干净，`.gitignore` 生效）；
- [ ] 已更新 `VERSION`（如需要）、`CHANGELOG.md`、相关 README/规范；
- [ ] 两工具已按 `VENDORED.md` 记录新版本并各自跑过预览与检查（升级时）。

---

## 10. 关联文档

- 共享包根 `README.md`：定位、目录、引入方式、变更流程、版本规则、快速开始。
- `tokens/README.md`：令牌分类与主题扩展。
- `components/README.md`：组件片段清单、`data-ui` 锚点、替换与自检。
- `js/README.md`：`ui-core.js` API 与约定。
- `preview/README.md`：离线预览复用方式。
- `scripts/package/README.md`：打包骨架函数与参数接口约定。
- `examples/minimal-shell/README.md`：vendor 组合最小示例。
- `assets/README.md`：离线图标与字体栈说明。
- build-gui 规划文档：`C:\Users\LuoXuan\.orca\bots\build-gui\memory\wp-html\h0-bg-plan.md`（第 4、6、7 节）。
