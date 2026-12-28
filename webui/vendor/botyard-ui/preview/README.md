# preview/ - 离线静态预览 harness

纯静态组件预览：**双击 `preview.bat`（或 `preview.ps1`）即可用默认浏览器以 `file://` 打开 `preview.html`**，不需要后端、不需要工具链、不需要联网、不需要构建。

## 文件

| 文件 | 说明 |
|---|---|
| `preview.html` | 预览页：顶栏、状态条/进度、标签页、表格（多选/排序/空状态）、日志面板、模态框、Toast、表单控件、深色主题切换、快捷键示例 |
| `preview.css` | 预览页自身布局样式（只用 `tokens/theme.css` 变量，无颜色字面量） |
| `mock.js` | 中性示例数据 + 动作注册 + 交互演示；**经典 `<script>`**，无 ES module / 无 `fetch` / 无 `localStorage` / 无后端调用 |
| `labels.zh-CN.json` | 预览页文案（规范示例；`mock.js` 内嵌一份相同副本，因为 `file://` 下不能 `fetch` JSON） |
| `ui.config.json` | 预览页表格列配置示例（`tables["demo-items"]` 与 `data-list="demo-items"` / `data-column` 对应） |
| `preview.bat` / `preview.ps1` | 一键打开预览（PowerShell 版可选 `-Check` 先跑 `tools/check_ui.py`） |
| `mock.js` 内含 `BotyardUI.registerActions({...})` | 供 `check_ui.py --actions preview/mock.js` 静态解析 |

## 打开方式

- 老板/非前端人员：双击 `preview.bat`（或右键 `preview.ps1` → 使用 PowerShell 运行）。
- 命令行：

```powershell
# Windows PowerShell / pwsh（先检查再打开）
pwsh -File .\preview\preview.ps1 -Check

# 仅打开
pwsh -File .\preview\preview.ps1
```

## 检查命令

在共享包根目录执行（`preview/` 下可自动发现 `ui.config.json`、`labels.zh-CN.json` 与 `mock.js` 中的动作，所以 `--ui-dir preview` 即可）：

```bash
python tools/check_ui.py --ui-dir preview
# 等价于显式指定：
python tools/check_ui.py --ui-dir preview --config preview/ui.config.json --labels preview/labels.zh-CN.json --actions preview/mock.js
```

## 老板 / 两工具如何复用该 harness

1. **只看共享组件效果**：直接打开本目录 `preview.html`；改 `tokens/theme.css` 颜色、改 `components/components.css` 或 `labels.zh-CN.json` 后刷新浏览器即可看到变化（`mock.js` 内嵌文案需与 JSON 同步，正式工具不要沿用这种内嵌方式）。
2. **作为各工具预览页的模板**：
   - 复制 `preview.html` / `preview.css` / `mock.js` 的结构到工具自己的 UI 目录（build-gui 为 `webui/preview.html`，Master 为 `Master/ui/preview.html`）；
   - 把 `../tokens/theme.css`、`../components/components.css`、`../js/ui-core.js` 改为工具里 vendor 后的相对路径；
   - 把 `mock.js` 中的中性示例数据替换为该工具自己的示例数据，把 `data-action="preview.*"` 替换为该工具自己的动作名，并把文案换成该工具的 labels 键。
3. **工具正式页面不依赖 `preview/`**：`preview/` 是开发/确认阶段的离线 harness；正式页面由工具自己的页面 HTML + `actions.js` + `api.js` 组成，共享的只有 `tokens/`、`components/`、`js/ui-core.js`。
4. **file:// 兼容约束**：预览页与示例只使用经典 `<script src="...">`，不使用 ES module、`fetch`、`localStorage`、外链 CDN；若工具正式页面运行在本地 HTTP 服务下，可以再使用各工具自己的 `api.js`（共享组件与 `ui-core.js` 仍保持零网络依赖）。

## 给 Master 组长的扩展接口

- 可在 `mock.js` 增加**中性**演示场景（如新的通用组件演示），同步更新 `preview.html` 与 `labels.zh-CN.json`、`mock.js` 内嵌文案，并确保 `python tools/check_ui.py --ui-dir preview` 通过。
- 不得在 `preview/` 引入 build-gui 或 Master 的业务字段、协议数据、真实固件仓库内容、外部资源。
