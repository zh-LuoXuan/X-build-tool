# js/ - 共享前端工具

`js/ui-core.js` 是共享包内唯一的工具脚本，提供两工具都可复用的最小前端约定实现（经典 `<script>`，无 ES module、无 `fetch`、无 `localStorage` 依赖，可直接在 `file://` 下运行）：

| API | 作用 |
|---|---|
| `BotyardUI.byId(id)` / `ui(name)` / `qsa(selector, root)` | 元素查询辅助；`ui(name)` 按 `[data-ui="..."]` 取首个节点 |
| `BotyardUI.registerAction(name, fn)` / `registerActions(map)` | 注册 `data-action` 动作表；动作名与 `check_ui.py` 的 action 清单一致 |
| `BotyardUI.dispatch(name, ctx)` | 以编程方式触发动作 |
| `BotyardUI.setLabels(map)` / `applyLabels(root)` / `labelText(key)` | 应用 `data-i18n`、`data-i18n-placeholder`、`data-i18n-title`、`data-i18n-aria-label` 文案 |
| `BotyardUI.toast(kind, text, opts)` | 在 `[data-ui="common.toast.stack"]` 容器插入提示，`kind` 为 `info/success/warn/error` |
| `BotyardUI.openDialog(target)` / `closeDialog(target)` | 打开/关闭原生 `<dialog>`（`target` 可为元素或 id） |
| `BotyardUI.setProgress(target, percent, indeterminate)` | 设置进度条 `--progress` 自定义属性与 `aria-valuenow`；`indeterminate` 为 `true` 时切换不确定进度动画 |
| `BotyardUI.appendLog(target, level, text, opts)` / `clearLog` / `getLogText` | 追加/清空/读取日志行；`level` 为 `err/warn/ok/cmd/info/out` |
| `BotyardUI.copyText(text)` | 复制文本（`navigator.clipboard` 失败时回退 `execCommand`；`file://` 下也可用） |
| `BotyardUI.registerShortcut(combo, action)` / `matchShortcut(combo, event)` | 快捷键注册与匹配；组合键如 `F2`、`Ctrl+Shift+P` |
| `BotyardUI.collectElements(root)` | 收集 `id` 与 `data-ui` 节点，调试/测试辅助 |
| `BotyardUI.init(options)` / `ready(fn)` | 初始化动作/文案/快捷键并绑定事件委托；脚本末尾自动绑定一次点击/按键事件 |

## 约定与边界

- 事件委托：点击 `[data-action]` 元素时按 `data-action` 查找已注册处理函数并调用 `handler({ action, element, event })`；未注册的动作只在控制台警告，不抛异常。
- 快捷键：仅在焦点不在 `input/textarea/select/contentEditable` 时生效；浏览器保留键（如 `F5/F11/F12`、`Ctrl+W/T/N/L`）请勿绑定，由各工具按需提示冲突。
- 所有业务数据、业务动作、后端调用由各工具自己的 `actions.js` / `api.js` 提供；`ui-core.js` 不做任何 `fetch`、不写死 `id`、不写颜色。
- `version` 字段应与根目录 `VERSION` 保持一致，随共享包版本在 `CHANGELOG.md` 中记录。
- 静态检查 `tools/check_ui.py` 会尽力检查 `getElementById('...')`、`byId('...')`、`querySelector('#...')` 引用的 `id` 是否存在于 HTML。
- 给 Master 组长的扩展接口：可在此新增通用纯前端工具（如通用表格选择/列宽辅助），但需保持经典脚本、零外部依赖、无业务字段，并补自测/文档。
