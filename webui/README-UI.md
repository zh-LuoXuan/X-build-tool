# build-gui HTML 版改界面指南（README-UI）

> 面向老板 / 非前端人员：**怎样安全地改界面、怎样预览、怎样检查、改坏了怎么回退**。
> 技术规范以 build-gui 自有 UI 基础资产内的 `docs/BOTYARD-WEB-UI-SPEC.md`（`webui/vendor/botyard-ui/docs/`，原 0.1.0 UI 基线并入）为参考；本文件只讲操作。

---

## 0. 现在是什么状态（Phase 1 / M1）

- 本目录 `webui/` 是 build-gui HTML 版的 UI 源目录（**保持 `webui/`，不改名 `ui/`**）。
- **Phase 1 只做静态骨架 + 离线预览 + UI 基础资产并入 + 检查/快照工具**：
  - 四个页签（构建 / 环境 / VS Code / CMake）与全部模态框（产品管理 / 产物管理 / 合并烧录 / Git 5 个 / 快捷键 / 目录浏览器）的元素结构、文案键、动作名、表格列都已按旧 Tk 工具 1:1 摆好；
  - 所有按钮目前只做**静态/占位交互**（切页签、开关模态、渲染示例数据、复制示例文本），**不调用真实后端**、不编译/烧录/调试、不读写 `.gui-state.json`、不碰任何产品仓库；
  - 真正的后端桥接（本地 HTTP/SSE 服务、编译/烧录/工具链安装/Git/CMake 写盘等）在 **Phase 2** 接入，见 `memory/wp-html/phase1-bridge-contract.md`。
- **旧 Tk 工具完全没动**：`main.py`、`run.bat`、`run.ps1`、`build_exe.ps1`、`buildgui/**`、`tests/**`、`products.json`、`tools/make_manual.py` 等保持原样，可照常使用。
- 本次已对工具目录做 `git init` 与提交（基线提交 + Phase 1 提交 + 取消跨工具共享后的自包含调整提交），不 push、不建远端；出问题可用 git 回退（见第 7 节）。

---

## 1. 三步改界面（最常用）

### 第 1 步：改之前先留个快照（可选但推荐）

在 `E:\Botyard-hand\botyard-build-gui` 目录打开 PowerShell / 终端：

```powershell
python tools/snapshot_ui.py --reason "改颜色前"
```

它会把整个 `webui/` 复制到 `backups\webui-<日期-时间>\`，逐文件校验并写 `manifest.json`；`backups/` 已在 `.gitignore` 中，不会提交。

### 第 2 步：只改下面「可改范围」里的东西

改完不等命令，见第 2 节。

### 第 3 步：双击 `webui\preview.bat` 看效果

- 双击后会启动一个**只监听本机 127.0.0.1** 的静态服务（端口从 8765 起，被占用自动顺延），并自动打开 `preview.html`；
- 改完 `theme.css` / `labels.zh-CN.json` / `pages/*.html` 的 `[可改]` 区后**刷新浏览器（F5）即可看到变化**；
- 预览页顶部可切换 mock 场景：`默认`（完整示例数据）、`空数据`（检查空状态）、`错误`（检查错误/警告分级与计数）；也可用地址参数 `preview.html?scenario=empty` / `?scenario=error`、`?view=env` 等；
- 预览页顶部还有「打开模态骨架」按钮，可逐个打开各模态框检查；
- 命令行等价：`powershell -NoProfile -ExecutionPolicy Bypass -File .\webui\preview.ps1`（可选 `-Check` 先跑静态检查，`-SelfTest` 自测本地服务，`-NoOpen` 不弹浏览器，`-Port 8800` 指定起始端口）；
- **注意**：直接双击 `preview.html`（`file://` 打开）会看到「请双击 preview.bat」的提示页，这是预期行为——浏览器不允许 `file://` 读取本地 JSON / 页面片段，本页不会白屏。

---

## 2. 老板可以改什么（安全区）

| 想改什么 | 改哪个文件 | 怎么改 | 备注 |
|---|---|---|---|
| 颜色 / 字体 / 字号 / 圆角 / 日志配色 | `webui/styles/theme.css` | 改 `:root` 里的 CSS 变量值（如 `--color-accent: #1d4ed8;`） | 这是 build-gui 的**主题覆盖**文件；颜色字面量只允许出现在这里与 `webui/vendor/botyard-ui/tokens/theme.css` 里；**其他 CSS 不能写颜色值** |
| 按钮/标题/提示/表头文案 | `webui/i18n/labels.zh-CN.json` | 改某个键右边的字符串（如 `"build.actions.compile": "编译"`） | **不要改左边的键名**；HTML/JS 通过键取文案 |
| 页面里的文字 / 控件顺序 / 显隐 / 增删通用控件 | `webui/pages/*.html`、`webui/dialogs/*.html` 中注释标了 `[可改]` 的区域 | 改文字、调整顺序、加/删按钮或输入框（保留 `data-action` 等属性） | 注释标 `[勿改]` 的区域不要动 |
| 某页/某面板显隐、日志面板高度、表格列顺序/列宽、默认页签 | `webui/config/ui.config.json` | `views.*.visible`、`panels.*`、`tables.<表>.columns` 顺序/`width`、`defaultView` | 列 key 必须与 HTML 的 `data-column` 一一对应；新增列要同时改 HTML 表头/行与 `tables` |
| 预览页的场景/模态快捷入口等演示文字 | `webui/preview.html` 里 `[可改]` 区域 / labels 的 `preview.*` 键 | 同上 | 预览页仅用于看效果，不进正式后端 |

### 视觉连续性

`styles/theme.css` 的初始颜色与旧 Tk 版调色板一致（`buildgui/ui.py:105-110`、日志色 `ui.py:406-423`），改颜色不会影响功能；日志级别类名固定为 `.log-err / .log-warn / .log-ok / .log-cmd / .log-info / .log-out`，对应颜色变量为 `--color-log-err` 等。

---

## 3. 哪些东西不要改（禁区）

| 不要改 | 原因 |
|---|---|
| 任何 `id="ui-..."`、`data-ui`、`data-action`、`data-i18n` 的**键名**、`data-list`/`data-column` 的**键名** | JS、检查工具、自动化验收都依赖这些锚点；改名属于破坏性变更（`check_ui.py` 会报错） |
| 注释为 `<!-- [勿改] ... -->` 的结构（特别是应用壳 `index.html` / `preview.html` 的挂载点 `data-view`、`data-mount`、`data-bind`、`data-shell-log`） | 页面片段注入、事件委托、状态栏更新依赖这些结构 |
| `webui/vendor/botyard-ui/**` 里的任何文件 | build-gui 自有 UI 基础资产（原 0.1.0 UI 基线并入，随仓库自包含），**只读**；不要就地改；如需调整按第 6 节流程并同步更新 `VENDORED.md` 哈希 |
| `webui/js/*.js` | 逻辑/渲染代码，不是文案；文案请改 labels JSON；确需改逻辑找开发者 |
| HTML 里写内联 `onclick=`、`style="color:..."`、`<script>` 内容、外链 `http(s)://` 资源 | 硬约束（Phase 2 安全边界与离线要求），`check_ui.py` 会拦截；内联 `style` 只允许纯 `--*` CSS 变量 |
| `webui/config/ui.config.json` 的 `shortcuts` 默认值 | 默认不绑定任何快捷键；快捷键由用户界面在 Phase 2 配置 |
| 现有 Tk 工具文件（`main.py`、`run.bat`、`buildgui/**`、`tests/**`、`products.json`、`tools/make_manual.py`、`tools/setup/**`、`docs/**`、`README.md`） | 旧工具保留作回退；本轮 Phase 1 不改它们 |

---

## 4. 改完怎么检查（开发者/老板都可以跑）

在 `E:\Botyard-hand\botyard-build-gui` 根目录：

```powershell
# 静态检查（默认检查 webui/：id 唯一 / 文案键存在 / 动作已注册 / 表格列一致 / 无内联脚本事件颜色）
python tools/check_ui.py

# 只跑内置 check_ui 自测（透传）
python tools/check_ui.py --self-test

# 改前/改后快照（默认备份到 backups\webui-<时间戳>\，被 .gitignore 忽略）
python tools/snapshot_ui.py --reason "调整前"
python tools/snapshot_ui.py --ui-dir webui --reason "Phase 1 验收"

# 预览服务自测（启动本地服务 → 校验 preview.html/labels/config/片段 HTTP 200 → 自动停止）
powershell -NoProfile -ExecutionPolicy Bypass -File .\webui\preview.ps1 -SelfTest
```

`check_ui.py` 常见报错怎么改：

| 报错规则 | 含义 | 怎么修 |
|---|---|---|
| `unknown-action` | HTML 用了 `actions.js` 没注册的 `data-action` | 一般是你改了 `data-action` 值或删了按钮又用了新名字；改回原动作名或找开发者注册 |
| `missing-i18n` | `data-i18n` / `data-i18n-placeholder` 等的键在 `labels.zh-CN.json` 里不存在 | 在 labels 里补上该键，或改回原有键名 |
| `missing-column` / `unknown-column` | 表格 `data-column` 与 `ui.config.json` 的 `tables.<表>.columns` 不一致 | 两边同时增删列，保持键名一致 |
| `hardcoded-color` | 在非主题 CSS / HTML 里写了 `#hex`、`rgb()`、`hsl()` 等 | 把颜色写到 `styles/theme.css` 的变量里，其他地方用 `var(--color-*)` |
| `inline-event` / `inline-style` / `fragment-script` | 写了 `onclick=` / 内联 `style=` / 片段里的 `<script>` | 用 `data-action` + `actions.js`、CSS 类、外部脚本 |
| `duplicate-id` | 两个元素用了同一个 `id` | 每个 `id` 全站唯一（`ui-<区域>-<名字>`） |

---

## 5. 文件结构（`webui/`）

```
webui/
├─ index.html                 正式应用壳（Phase 2 起由本地 HTTP 服务提供；顶栏/四页签/全局日志/状态栏/模态容器）
├─ preview.html               离线静态预览页（mock 场景切换 + 模态快捷入口 + 主题切换）
├─ preview.bat / preview.ps1  双击启动本地静态预览（python -m http.server，127.0.0.1，端口 8765 起找空闲）
├─ README-UI.md               本文件
├─ styles/
│  ├─ theme.css               ★ 老板可改：主题变量覆盖（颜色/日志配色/字体），唯一允许颜色字面量的本地 CSS
│  ├─ layout.css              布局/栅格/响应式（只用变量，无颜色字面量）
│  └─ components.css          build-gui 业务补充样式（只用变量）
├─ pages/
│  ├─ build.html              构建页片段（产品列表/构建目标表/产物投递/探针/操作/日志状态骨架）
│  ├─ env.html                环境页片段（工具链表/重新检测/同步 skills/安装进度与取消）
│  ├─ vscode.html             VS Code 页片段（产品选择/变体表/预览三文件/生成恢复清理复制）
│  └─ cmake.html              CMake 页片段（文件树/编辑器/注入配置/缓存变量三子页签）
├─ dialogs/
│  ├─ products.html           产品管理    ├─ artifacts.html  产物管理
│  ├─ merge.html              合并烧录    ├─ shortcuts.html  快捷键
│  ├─ git-branch.html         切换分支    ├─ git-pull.html   拉取
│  ├─ git-commit.html         提交        ├─ git-history.html 历史
│  ├─ git-worktree.html       工作树      └─ dir-browser.html 通用目录浏览器
├─ js/
│  ├─ app.js                  启动/加载 labels+config+片段/视图切换/渲染 mock 数据/file:// 提示
│  ├─ actions.js              所有 data-action 注册表（Phase 1 占位/最小交互；不调用真实后端）
│  ├─ api.js                  call(action, payload) 适配层抽象（Phase 1 mock；Phase 2 换 fetch+token）
│  ├─ state.js                前端状态容器
│  └─ mock.js                 预览用中性示例数据 + default/empty/error 场景（无真实仓库路径/提交号）
├─ i18n/labels.zh-CN.json     ★ 全部界面文案键（build.* / env.* / vscode.* / cmake.* / dialogs / table.* 等）
├─ config/ui.config.json      默认页签/面板/表格列与宽度/快捷键默认（空）
└─ vendor/botyard-ui/         build-gui 自有 UI 基础资产（原 0.1.0 UI 基线 commit 69853f2 并入，随仓库自包含；只读；含 VERSION、VENDORED.md、tokens/、components/、js/ui-core.js、preview/、docs/、tools/ 等）
```

---

## 6. UI 基础资产来源与自包含说明

- `webui/vendor/botyard-ui/` 是 **build-gui 自有 UI 基础资产**：原共享基线 0.1.0（commit `69853f2`）的静态资产（tokens / 通用组件 / ui-core.js / 预览与检查工具 / 规范文档）已并入本仓库，随 build-gui 仓库自包含；版本号 `0.1.0`、49 个基线文件与逐文件 SHA256 锁定见 `webui/vendor/botyard-ui/VENDORED.md`。
- 按老板/PM 调整，**取消跨工具共享方案**：build-gui 与 EtherCAT Master 不再统一、不共用任何资产；无跨工具对齐 / lock 要求；原共享目录只作历史归档留档，build-gui 的运行、检查、快照与打包**不读取、不依赖任何仓库外部目录**（`tools/check_ui.py`、`tools/snapshot_ui.py` 只调用 `webui/vendor/botyard-ui/tools/` 下的内置工具）。
- 本目录不含取消前未落地的 0.2.0 草稿内容（无 canvas-panel / colorbar / diagnostic-table / virtual-table / tooltip / busy / tokens.json 等）；不引入跨工具契约参数，`check_ui.py` 使用 0.1.0 基线的 `--ui-dir/--config/--labels/--actions/--tokens` 参数即可；`data-ui` 沿用 build-gui 既有约定 `area.component[.variant]`。
- **后续由 build-gui 自己维护**：如需调整本目录，按“改前快照 → 修改 → 更新 `VENDORED.md` 哈希清单 → 跑 `python tools/check_ui.py` 与预览确认 → 提交”的流程执行；不要从任何外部目录拷贝/覆盖。
- 基线内的 `docs/BOTYARD-WEB-UI-SPEC.md`、`components/README.md` 等保留了原 0.1.0 文档措辞（含历史“共享包”字样），仅作设计约定参考；build-gui 实际按本文件与 `VENDORED.md` 的自包含约定使用与维护。
- 本工具自己的页面/样式/JS/文案/配置都在 `webui/` 下（`vendor/botyard-ui/` 之外），由 build-gui 自行维护。

---

## 7. 回退方法

1. **只改坏了样式/文案/HTML**：
   - 用快照恢复：把 `backups\webui-<时间戳>\` 下的文件覆盖回 `webui\`（`manifest.json` 记录了每个文件 SHA256，可核对）；
   - 或用 git：`git status` 看改了什么，`git diff` 看差异，`git checkout -- <文件>` 撤销单个文件（不要用 `git reset --hard` 之外的危险清理；更推荐 `git revert` / 切回提交）。
2. **Phase 1 整体回退**：Phase 1 全部是新增文件（`webui/**`、`tools/check_ui.py`、`tools/snapshot_ui.py`）加 `.gitignore` 追加几行；删掉这些新增文件并还原 `.gitignore` 即回到基线提交状态；旧 Tk 工具本身从未改动。
3. **旧工具仍可直接用**：`run.bat` / `run.ps1` / `python main.py` 与旧 `BotyardBuildTool.exe` 不受影响。

---

## 8. Phase 2 还要接什么（当前明确不做）

- 本地 HTTP/SSE 服务（`web_main.py`、`web_serv*.py`，`127.0.0.1` + 随机端口 + 随机 token + Host/Origin 校验），前端 `api.js` 从 mock 切到真实 `fetch`；
- 构建/配置/清理/烧录/调试/测试连接/取消的真实执行与日志流；
- 环境页工具链检测/安装进度/取消、`botyard-skills` 同步；
- VS Code 页 plan/apply/restore/cleanup、CMake 文件读取/保存/注入生成/缓存应用；
- Git 五对话框、产物管理、合并烧录、产品管理/添加工程、目录浏览器、快捷键配置的真实交互；
- 快捷键捕获与持久化、工程 2 秒自动重载、产品右键菜单、日志诊断行跳转 VS Code；
- 本页所有「Phase 1 仅静态骨架」占位提示对应功能。

---

## 9. 一句话备忘

> **改颜色去 `styles/theme.css`，改文字去 `i18n/labels.zh-CN.json`，调布局去 `pages/*.html` 的 `[可改]` 区；别动 `[勿改]` 和 `vendor/`；改完双击 `preview.bat` 看效果，`python tools/check_ui.py` 必须 0 错误；出问题用 `backups\` 或 git 回退。**
