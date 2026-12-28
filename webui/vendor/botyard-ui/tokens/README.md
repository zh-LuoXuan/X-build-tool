# tokens/ - 设计令牌与主题

`tokens/theme.css` 是共享包中**唯一允许出现颜色字面量**的 CSS 文件，只定义 `:root` CSS 变量与 `[data-theme="dark"]` 覆盖示例，不写组件选择器、不写业务样式。

## 令牌分类

| 分类 | 变量前缀 / 示例 | 说明 |
|---|---|---|
| 基础颜色 | `--color-bg`、`--color-card`、`--color-border`、`--color-text`、`--color-muted`、`--color-accent`、`--color-accent-dark`、`--color-hover`、`--color-tab` | 默认值对齐 build-gui 旧 tk 调色板（`buildgui/ui.py:105-110`） |
| 语义色 | `--color-accent-text`、`--color-surface-alt`、`--color-border-strong`、`--color-danger*`、`--color-warn*`、`--color-ok*`、`--color-info*` | 供共享组件使用；各工具可覆盖 |
| 遮罩/焦点/阴影/透明 | `--color-focus-ring`、`--color-overlay`、`--color-shadow`、`--color-transparent` | 非令牌 CSS 不得写 `rgba()`，一律引用这些变量 |
| 日志配色 | `--color-log-bg`、`--color-log-text`、`--color-log-err`、`--color-log-warn`、`--color-log-ok`、`--color-log-cmd`、`--color-log-info`、`--color-log-out`、`--color-log-time` | 对齐 `buildgui/ui.py:406-423`；日志级别类名固定为 `.log-err/.log-warn/.log-ok/.log-cmd/.log-info/.log-out` |
| 字体栈 | `--font-ui`、`--font-mono` | 仅本机系统字体，离线、不引外部字体 |
| 字号/行高 | `--font-size-xs..xl`、`--font-size-log`、`--line-height-tight/normal` | |
| 圆角 | `--radius-sm/md/lg/pill` | |
| 间距 | `--space-1..6`（4/8/12/16/20/24px） | |
| 控件高度 | `--control-height-sm`（26px）、`--control-height`（32px）、`--control-height-lg`（38px） | |
| 阴影 | `--shadow-sm/md/lg` | |

## 使用规则

1. 其他 CSS（`components/components.css`、各工具自己的 CSS）**只能通过 `var(--...)` 引用颜色**，禁止 `#hex` / `rgb()` / `rgba()` / `hsl()` 等字面量；`tools/check_ui.py` 会强制检查。
2. 宽高、列宽、布局尺寸不放 `theme.css`，放各工具自己的 `layout.css` 或 `ui.config.json`。
3. 深色主题：在 `<html>` 或 `<body>` 上设置 `data-theme="dark"` 即可切换到示例覆盖值；各工具如需自定义深色配色，在自己的覆盖 CSS 中重定义同名变量即可。
4. 两工具需要覆盖品牌色时，不要直接改 `theme.css` 默认值，而是在自己的 CSS 中写 `:root { --color-accent: ...; }` 覆盖（这类覆盖文件允许出现颜色字面量，需按各自工具规范管理；本共享包的 `check_ui.py` 把 `--tokens` 指向 `theme.css` 时，其余 CSS 仍会受颜色检查）。
5. 新增令牌必须：在 `tokens/theme.css` 的 `:root` 与 `[data-theme="dark"]` 同时补齐；更新本 README 与 `CHANGELOG.md`；同步提升 `VERSION`（minor 或 patch，见根 `README.md`）。

## Master 侧复核接口

- 可补充/调整的：深色主题示例色值、新增通用语义色令牌（需同时更新 `[data-theme="dark"]` 与 `components/components.css` 引用）。
- 不建议改的：已有令牌名（改名属破坏性变更，需要 major 版本并同步两工具）。
