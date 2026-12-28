# examples/minimal-shell - 最小示例壳页

演示 build-gui / EtherCAT Master GUI 如何以 **vendor 方式**组合共享包的 `tokens/`、`components/`、`js/ui-core.js`，并跑通 `tools/check_ui.py`。

## 文件

| 文件 | 说明 |
|---|---|
| `index.html` | 最小壳页：顶栏 + 卡片/按钮 + 表格 + 日志面板 + 状态条 + 模态框 + Toast；可直接 `file://` 打开 |
| `shell.css` | 页面专属布局样式（只引用 `tokens/theme.css` 变量） |
| `actions.js` | 页面专属动作注册表（`BotyardUI.registerActions({...})`，供 `check_ui.py --actions` 静态解析） |
| `labels.zh-CN.json` | 页面文案（规范来源） |
| `labels.js` | `labels.zh-CN.json` 的内嵌副本（`file://` 下无法 `fetch` JSON，故示例页内嵌一份） |
| `ui.config.json` | 表格列配置与快捷键示例（`tables["example-items"]` 与 `data-list="example-items"`/`data-column` 对应；`shortcuts.F2` 对应已注册动作 `example.toast`） |

## 直接打开与检查

- 直接双击 `index.html` 即可离线查看（相对路径引用 `../../tokens/theme.css` 等）。
- 静态检查（在共享包根目录执行）：

```bash
python tools/check_ui.py \
  --ui-dir examples/minimal-shell \
  --config examples/minimal-shell/ui.config.json \
  --labels examples/minimal-shell/labels.zh-CN.json \
  --actions examples/minimal-shell/actions.js
```

由于 `examples/minimal-shell/` 根目录同时存在 `ui.config.json`、`labels.zh-CN.json`、`actions.js`，也可自动发现：

```bash
python tools/check_ui.py --ui-dir examples/minimal-shell
```

## 工具接入时的 vendor 步骤（示例）

1. 在工具 UI 目录下建立 `vendor/botyard-ui-common/<VERSION>/`，拷入：

   ```
   vendor/botyard-ui-common/0.1.0/
   ├─ VERSION
   ├─ tokens/theme.css
   ├─ components/components.css
   └─ js/ui-core.js
   ```

   （组件 HTML 片段按需拷入 `pages/`、`dialogs/` 并按 `components/README.md` 替换 `id`/`data-action`/`data-i18n`；）
2. 在 `<tool>/webui/VENDORED.md`（或 `README-UI.md`）记录：共享包版本号、引入日期、来源 commit、是否本地改动（默认不允许就地改 vendor 副本）。
3. 页面中把本示例的相对路径改为 vendor 后的路径，例如 `styles/vendor/tokens/theme.css`、`js/vendor/ui-core.js`；
4. 工具自己的 `actions.js` 注册业务动作、`api.js` 负责后端调用，`preview/` 可参考 `preview/` 目录搭建；
5. 改完运行 `python <共享包>/tools/check_ui.py --ui-dir webui ...`（或把 `check_ui.py` 拷贝到工具 `tools/` 后运行）。
