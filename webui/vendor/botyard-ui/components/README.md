# components/ - 通用组件片段与样式

本目录只放**通用结构与样式**（顶栏、状态条/进度条、标签页、表格、按钮/表单控件、模态框、日志面板、提示/Toast、空状态），**不含任何 build-gui 或 EtherCAT Master 业务字段、不含 `fetch`、不含内联 JS/内联样式/硬编码颜色/外链 CDN**。

## 文件清单

| 文件 | `data-ui` 锚点 | 说明 |
|---|---|---|
| `header.html` | `common.header` | 顶栏：标题/副标题/操作按钮 |
| `status-bar.html` | `common.statusbar`、`common.progress` | 状态文字、确定/不确定进度条、错误/警告计数 |
| `tabs.html` | `common.tabs`、`common.tabs.panels` | 标签页导航 + 面板占位 |
| `table.html` | `common.table` | 表格容器、列头 `data-column`、多选/排序约定（`data-list="example-list"` 对应 `ui.config.json` 的 `tables`） |
| `form-controls.html` | `common.form` | 按钮（主要/次要/危险/幽灵/禁用）、输入框、下拉、复选、多行文本 |
| `dialog.html` | `common.dialog` | 原生 `<dialog>` 模态框骨架 |
| `log-panel.html` | `common.log-panel`、`common.log` | 日志工具栏 + 分级日志（`.log-err/.log-warn/.log-ok/.log-cmd/.log-info/.log-out/.log-diag`） |
| `toast.html` | `common.toast.stack` | Toast 容器与四种示例提示 |
| `empty-state.html` | `common.empty-state` | 空状态（图标/标题/说明/操作按钮） |
| `components.css` | — | 全部通用组件样式；颜色只引用 `tokens/theme.css` 变量 |
| `fixtures/` | — | 组件片段自检用的最小 labels/actions/config 示例，**不是**业务配置 |

## 命名与注释约定

- `data-ui="<area>.<component>[.<variant>]"` 为推荐稳定锚点（共享组件统一用 `common.*` 区域）；同时兼容旧式 kebab 名称（如 `data-table`、`log-panel`），详见 `docs/BOTYARD-WEB-UI-SPEC.md`。
- `id="ui-common-<name>"` 在整站唯一；JS/测试只依赖 `id` 与 `data-ui`，改名前需评审。
- `data-action` 只写动作名，由各工具在自己的 `actions.js` 注册表映射；**禁止 `onclick` 等内联事件**。组件片段中的 `demo.*` 只是占位动作名。
- `data-i18n` / `data-i18n-placeholder` / `data-i18n-title` / `data-i18n-aria-label` 的键必须出现在各工具自己的 `i18n/labels.zh-CN.json` 中；组件片段里的中文只是默认占位文本。
- `[可改]` / `[勿改]` 注释标出老板可安全修改的区域与交互依赖结构。`[可改]` 区域可改文案、顺序、显隐、增删控件；`[勿改]` 区域不要改 `id`/`data-ui`/`data-action`/`data-i18n` 与层级。

## 如何引入到各工具

1. 将 `tokens/theme.css`、`components/components.css` 与需要的片段拷入（或只读引用）工具自己的 UI 目录（build-gui 为 `webui/`，Master 为 `Master/ui/`），并在 `vendor/botyard-ui-common/<VERSION>/` 记录来源版本。
2. 把片段作为静态模板复制到页面/对话框中，按各自业务替换：
   - `id="ui-common-*"` → 工具自己的 `ui-<area>-<name>`；
   - `data-action="demo.*"` → 工具注册的业务动作名；
   - `data-i18n` 键 → 工具自己的 labels 键（或在 labels 中保留同键）；
   - 表格的 `data-list`/`data-column` → 工具自己的列表与列配置。
3. 工具自己的 JS 通过 `js/ui-core.js`（或自己的实现）做事件委托、i18n 应用、Toast/模态/日志辅助；**组件片段本身不绑定任何业务逻辑**。

## 自检

组件片段本身也应通过静态检查（使用最小 fixture）：

```bash
python tools/check_ui.py \
  --ui-dir components \
  --config components/fixtures/ui.config.json \
  --labels components/fixtures/labels.json \
  --actions components/fixtures/actions.json
```

## 给 Master 组长的扩展接口

- 可在 `components/` 新增**通用、无业务字段**的片段与对应 `components.css` 样式（如通用侧栏/分栏/折叠面板等），并同步本 README 的锚点表与 `CHANGELOG.md`。
- 若要新增共享组件，请同时：在 `components/fixtures/` 补最小 labels/actions/config 以通过自检；不引入外部资源/业务字段；不在片段内写 `<script>`/内联样式/颜色字面量。
- 不要直接修改已有片段的 `data-ui`/`id`/`data-action` 约定语义（属破坏性变更，需提升 major 版本并同步两工具）。
