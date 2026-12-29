# build-gui HTML 版改界面指南（README-UI）

> 面向老板 / 非前端人员：**怎样安全地改界面、怎样预览、怎样检查、改坏了怎么回退**。
> 技术规范以 build-gui 自有 UI 基础资产内的 `docs/BOTYARD-WEB-UI-SPEC.md`（`webui/vendor/botyard-ui/docs/`，原 0.1.0 UI 基线并入）为参考；本文件只讲操作。

---

## 0. 现在是什么状态（Phase 2b 完成 / M2 前端）

- 本目录 `webui/` 是 build-gui HTML 版的 UI 源目录（**保持 `webui/`，不改名 `ui/`**）。
- **Phase 2a + 2b 已完成（HTML 功能 1:1 对齐）**：
  - `index.html` 正式应用壳由本地 Web 服务（`web_main.py`，`127.0.0.1` + 随机 token）提供，`js/api.js` 接通真实 `fetch`/token/SSE/心跳/退出；
  - **构建页**：产品列表（分支 @ commit）、构建目标表（Ctrl/Shift 多选）、ELF 下拉/刷新、探针与产物投递设置、操作按钮（仅配置/编译/烧录/调试/编译+烧录/编译+烧录+调试/测试连接/停止取消/清理）、删除变体、合并烧录/快捷键入口、全局日志（分级着色/诊断行点击/复制/清空/自动滚动）与状态栏都接真实后端；
  - **环境页**：工具链表格/重新检测、同步 botyard-skills、手动选择技能仓库目录（目录浏览器）、安装/修复工具链（进度/取消）接真实后端；
  - **VS Code 页**：产品上下文、变体表格（档位/优化等级/自定义/还原/LTO/printf 浮点/attach）、预览三文件、生成到工程、恢复备份、清理生成项、复制 launch.json 接真实后端；
  - **CMake 页**：编辑（文件树懒加载、行号/只读提示/轻量高亮/查找替换、保存/保存并配置/外部修改与托管文件冲突确认）、注入配置（include 目录/文件、宏定义、预览、生成/生成并配置/移除）、缓存变量（显示内部变量、BOOL 下拉/文本编辑、应用并配置）接真实后端；
  - **Git 五对话框**：分支切换（脏工作区显式确认展示全部改动文件；受保护文件 `products/common/app/src/control.c` 只提示不重试）、获取、拉取（三策略）、提交（仅提交勾选文件）、历史、工作树管理（新建/移除 force 二次确认/prune/repair/register）接真实后端；
  - **产物管理器**：范围/目录浏览器/类型/metadata/非 bin 目录/按产品树/排序/多选（复选框+Ctrl/Shift）/预览/打开/复制剪切粘贴（冲突三选）/粘贴到…/导出到…/删除/重命名/复制路径/系统剪贴板（非 Windows 提示不可用）/添加文件…接真实后端（服务端 session 剪贴板）；
  - **合并烧录**：boot 产品与变体、app 基址/重置/警告、产物与输出、合并、合并并烧录（确认/流式日志/进度/结果/重试询问）；烧录不主动触发，验证时不点真实烧录；
  - **产品管理/快捷键/目录浏览器**：产品记录表/发现/扫描/添加/编辑/删除（临时 products.json 写盘经确认）、快捷键捕获/冲突/清除/浏览器保留键提示/持久化、通用目录浏览器接入所有路径选择、最后页签与 CMake 子页签持久化（`web_ui`）；
  - **关于 / 更新检查（第 5 批设计反馈）**：操作面板「配置快捷键」下方「关于」按钮（两按钮等长等宽）→ 「关于」模态（软件版本、版本日志、更新信息、手动检查更新）；启动自动检查更新，有新版本时「关于」按钮右上角红点 + 窗口右下角更新提示（版本信息 / 更新 / 稍后 / 关闭）；更新源见 `config/ui.config.json` 的 `updates`（预览模式由 mock 场景驱动：默认=有新版本、空数据=已是最新、错误=检查失败；正式模式读配置，`source.manifestUrl` 非空时尝试 GET 线上清单，失败优雅降级；后端尚无真实升级接口时「更新」按钮只提示手动下载，不假装成功）；
  - `preview.html` 用于**离线静态预览**（mock 场景 default/empty/error，不访问后端，预览模式由 `api.js` 自动走 mock 适配）：**可直接用 `file://` 链接打开，无需本地服务/网络**；预览数据来自生成物 `js/preview-bundle.js`（由 `tools/build_preview_bundle.py` 从 `i18n/labels.zh-CN.json`、`config/ui.config.json`、`pages/*.html`、`dialogs/*.html` 生成，经典 `<script src>` 加载）。`preview.bat/ps1` 仍可用：会先自动重建这个生成物，再保留原来的本地 HTTP 静态预览能力。
- 接口契约见 `memory/wp-html/phase1-bridge-contract.md`；实现与联调记录见 `memory/wp-html/p2a-frontend-report.md` 与 `memory/wp-html/p2b-frontend-report.md`。
- **旧 Tk 工具完全没动**：`main.py`、`run.bat`、`run.ps1`、`build_exe.ps1`、`buildgui/**`、`tests/**`、`products.json`、`tools/make_manual.py` 等保持原样，可照常使用。
- 如需真实体验：在仓库根运行 `python web_main.py --dev`（自动打开窗口）或 `python web_main.py --dev --no-open --port <端口>` 后复制打印的 `http://127.0.0.1:<端口>/?token=...` 到浏览器；无 token 的 `/` 页面会提示从工具启动。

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

### 第 3 步：看效果（推荐直接用 `file://` 链接打开）

**直接用浏览器 / Orca 标签页打开这个链接即可**（不需要启动任何服务、不需要联网、不需要后端）：

```
file:///E:/Botyard-hand/botyard-build-gui/webui/preview.html
```

- 预览页是纯静态自包含的：`preview.html` 用经典 `<script src>` 加载本地 `js/preview-bundle.js`（内含 labels / config / pages / dialogs 生成数据）与 `styles/*.css`，**预览模式完全不调用 fetch/XHR/Worker、不用 ES module、无外链/CDN/网络字体、不依赖 localStorage**（场景/主题状态在内存中，可用 URL 参数 `?scenario=/?view=` 指定）；
- **只改 CSS**（`styles/theme.css` / `layout.css` / `components.css`）：改完直接刷新浏览器（F5）就能看到，无需重新生成；
- **改了文案/配置/页面/模态**（`i18n/labels.zh-CN.json`、`config/ui.config.json`、`pages/*.html`、`dialogs/*.html`）：这些是唯一编辑源，但 `file://` 不能读本地 JSON/片段，所以改完需要先刷新生成物再刷新浏览器：

  ```powershell
  # 在仓库根目录 E:\Botyard-hand\botyard-build-gui 运行（只用 Python 3 标准库）
  python tools/build_preview_bundle.py            # 重新生成 webui/js/preview-bundle.js
  python tools/build_preview_bundle.py --check    # 只校验生成物是否与源同步（同步退出 0，过期退出 1）
  ```

  也可以直接运行 `webui\preview.bat` / `preview.ps1`：它会先自动重建 `preview-bundle.js`，再启动原来的**只监听 127.0.0.1** 的本地静态服务（端口从 8765 起顺延）并打开 HTTP 预览页；
- 如果改了上述 JSON/页面却忘记重新生成，`file://` 打开的预览页会显示「未找到预览数据包」提示（不会白屏），按提示运行生成脚本后刷新即可；
- 预览页的整体骨架与正式 app（`index.html`，顶栏 → 页签 → 主区 → 日志 → 状态栏）保持一致；预览专用入口收在顶栏右侧的「预览控制」下拉菜单里（默认收起，不占布局空间），其中包括：
  - 切换 mock 场景：`默认`（完整示例数据；自动检查更新为「有新版本」→ 关于按钮红点 + 右下角更新提示）、`空数据`（检查空状态；更新检查为「已是最新」无红点/不弹窗）、`错误`（检查错误/警告分级与计数；更新检查为「失败」态）；也可用地址参数 `file:///E:/Botyard-hand/botyard-build-gui/webui/preview.html?scenario=empty` / `?scenario=error`、`?view=env` 等（file:// 下同样支持 URL 查询参数）；
  - 「打开模态骨架」按钮，可逐个打开各模态框检查（含「关于」）；
  - 顶栏右侧还可切换深色/浅色主题；
- 命令行等价：`powershell -NoProfile -ExecutionPolicy Bypass -File .\webui\preview.ps1`（可选 `-Check` 先生成并跑静态检查，`-SelfTest` 自测生成物同步与本地服务，`-NoOpen` 不弹浏览器，`-Port 8800` 指定起始端口）；
- **注意**：`webui/js/preview-bundle.js` 是生成物，**不要手改**（改了会被下次生成覆盖，`--check` 也会报过期）；老板日常只需改第 2 节的源文件。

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

# 预览数据包同步校验（检查 webui/js/preview-bundle.js 是否与 labels/config/pages/dialogs 一致）
python tools/build_preview_bundle.py --check

# 改前/改后快照（默认备份到 backups\webui-<时间戳>\，被 .gitignore 忽略）
python tools/snapshot_ui.py --reason "调整前"
python tools/snapshot_ui.py --ui-dir webui --reason "Phase 1 验收"

# 预览自测（重建预览数据包 → --check 确认同步 → 启动本地服务校验 preview.html/labels/config/片段/bundle HTTP 200 → 自动停止）
powershell -NoProfile -ExecutionPolicy Bypass -File .\webui\preview.ps1 -SelfTest
```

> 改完 `labels.zh-CN.json` / `ui.config.json` / `pages/*.html` / `dialogs/*.html` 后，若用 `file://` 预览，先运行 `python tools/build_preview_bundle.py`，再刷新浏览器；`preview.ps1` / `preview.bat` 会自动重建。`styles/*.css` 不进生成物，刷新即生效。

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
├─ preview.html               离线静态预览页（直接用 file:// 打开即可；mock 场景切换 + 模态快捷入口 + 主题切换）
├─ preview.bat / preview.ps1  可选启动器：先重建 js/preview-bundle.js，再启动本地静态预览（python -m http.server，127.0.0.1，端口 8765 起找空闲）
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
│  ├─ git-worktree.html       工作树      ├─ dir-browser.html 通用目录浏览器
│  └─ about.html              关于（版本/版本日志/更新信息/手动检查更新）+ 右下角更新提示
├─ js/
│  ├─ app.js                  启动（bootstrap→products/reload→SSE/心跳）/视图切换/SSE 事件分发/状态栏/动态确认框/视图委托/web_ui 持久化
│  ├─ actions.js              所有 data-action 注册表（全部接真实视图；预览模式本地演示/占位提示）
│  ├─ api.js                  真实 fetch + token（URL→sessionStorage→内存）+ X-Botyard-Token + 统一错误信封 + SSE 重连/since + 10s 心跳 + 退出；preview 模式走 mock
│  ├─ state.js                前端状态容器（正式 /api/bootstrap 字段与预览 mock 字段兼容）
│  ├─ components/log.js       日志面板（批量渲染、分级 .log-err/.log-warn/.log-ok/.log-cmd/.log-info/.log-out、诊断行点击、限量 DOM/状态、计数、自动滚动）
│  ├─ views/build.js          构建页真实交互（产品/目标多选/ELF/探针/投递/作业/清理/停止/删除变体入口）
│  ├─ views/env.js            环境页真实交互（工具链表格/重新检测/skills/安装进度与取消）
│  ├─ views/vscode.js         VS Code 页（context/plan/apply/restore/cleanup/launch-text/delete-variant）
│  ├─ views/cmake.js          CMake 页（tree/read/save/inject/cache 三子页签 + 轻量高亮/查找替换）
│  ├─ views/git.js            Git 五对话框（branches/switch/fetch/pull/commit/log/worktrees*）
│  ├─ views/artifacts.js      产物管理器（scan/preview/copy/cut/paste/export/delete/rename/system*/按产品树/多选/排序）
│  ├─ views/products.js       产品管理（discover/scan/add/edit/delete/open products.json）
│  ├─ views/merge.js          合并烧录（plan/merge/flash + merge_flash_done 交互）
│  ├─ views/shortcuts.js      快捷键（捕获/校验/冲突/持久化/全局触发）
│  ├─ views/about.js          关于 / 更新检查（自动+手动检查、关于按钮红点、右下角更新提示、预览模拟更新）
│  ├─ views/dir_browser.js    通用目录/文件浏览器（/api/fs/list 多选/懒加载/双击进入）
│  ├─ preview-bundle.js       [生成物/勿手改] 预览数据包（window.__PREVIEW_BUNDLE__ = labels/config/pages/dialogs），
│  │                          由仓库根 tools/build_preview_bundle.py 生成，供 file:// 直接打开的 preview.html 使用
│  └─ mock.js                 预览用中性示例数据 + default/empty/error 场景（无真实仓库路径/提交号）
├─ i18n/labels.zh-CN.json     ★ 全部界面文案键（build.* / env.* / vscode.* / cmake.* / dialogs / table.* 等）
├─ config/ui.config.json      默认页签/面板/表格列与宽度/快捷键默认（空）/updates 版本与更新源配置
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

## 8. Phase 2b 已接入内容（本轮完成）

- VS Code 页 plan/apply/restore/cleanup/delete-variant/launch-text 与三文件预览；
- CMake 文件树懒加载/编辑保存（外部修改与托管文件确认）/注入配置/缓存变量三子页；
- Git 五对话框（分支切换含脏工作区与受保护文件红线、拉取三策略、提交仅勾选文件、历史、工作树管理）与产品右键 Git 入口；
- 产物管理（服务端 session 剪贴板、预览、复制/剪切/粘贴三选冲突、粘贴到…、导出到…、删除、重命名、复制路径、添加文件…、系统剪贴板非 Windows 提示）；
- 合并烧录（`/api/merge/plan|merge|flash` 与 `merge_flash_done`/`job_done` 前端交互；不主动触发真实烧录）；
- 产品管理（发现/扫描/添加/编辑/删除）与通用目录浏览器（`/api/fs/list` 接入投递根目录、添加工程、产物粘贴/导出/添加文件、CMake include、技能仓库、工作树路径）；
- 快捷键捕获/冲突/清除/浏览器保留键提示/持久化与全局触发；`web_ui` 最后页签/CMake 子页签刷新恢复。
- 联调与验证记录见 `memory/wp-html/p2b-frontend-report.md`（真实后端 + 契约桩 + 无头浏览器）。

---

## 8.1 第 5 批设计反馈补充（关于 / 自动检查更新）

- **产品面板加宽**：`styles/layout.css` 的 `.build-layout` 列宽由 `minmax(220px, 270px) minmax(0, 1.5fr) minmax(250px, 300px)` 调整为 `minmax(260px, 320px) minmax(0, 1.5fr) minmax(250px, 300px)`（`ui.config.json` 的 `panels.build.products.width` 同步为 320）；1400×900 / 1280×800 下中间构建目标与右侧探针/操作布局、底部对齐与滚动不变，≤1100px 仍单栏。
- **第 7 批：产品面板 + 右侧探针/操作列继续加宽**：`.build-layout` 列宽调整为 `minmax(300px, 380px) minmax(360px, 1.5fr) minmax(280px, 360px)`（`ui.config.json` 的 `build.products.width` 同步 380、`build.probe.width` 同步 360）；1920/1400/1280 下左列 380、右列 360（各 +60px），1101 下约 352.5 / 360 / 332.5（仍各加宽约 32.5px，中间列最小 360px 兜底、表内横向滚动）；三栏底部对齐、右列内部滚动与标题吸顶、≤1100px 单栏行为不变。
- **版本 / 版本日志 / 更新信息数据来源**：正式模式读 `config/ui.config.json` 的 `updates`（`currentVersion` / `channel` / `checkOnStart` / `source` / `latest` / `changelog`；说明与日志文本以 labels 键存于 `labels.zh-CN.json` 的 `about.*`）。无真实远程更新源时 `source.manifestUrl` 留空，只在本地比较配置版本；填了 http/https 清单地址时自动检查会尝试 GET 该 JSON 清单（5 秒超时），失败降级为「检查失败」态。后续接入真实升级服务：在后端实现 `/api/update/check|apply`、`api.js` 注册动作，再替换 `views/about.js` 的检查/更新逻辑。
- **预览模式**：不联网、不读远程清单，由 `mock.js` 三个场景的 `updates` 驱动（默认=有新版本 v0.2.0 / 空数据=已是最新 v0.1.0 / 错误=检查失败）；「更新」按钮只本地模拟（0.7 秒后当前版本变为最新版本并提示）。手动「检查更新」与红点/弹窗联动：查出已是最新或失败时清除红点并收起提示；「稍后/关闭」只收起右下角提示并记住版本号（同版本不重复弹），红点保留。
- **正式模式「更新」按钮**：后端尚无真实升级接口，点击后如实提示手动下载新版本（不假装升级成功）；后续接入点写在 `ui.config.json` 的 `updates.source.note`。

---

## 9. 一句话备忘

> **改颜色去 `styles/theme.css`（改完刷新即生效），改文字去 `i18n/labels.zh-CN.json`，调布局去 `pages/*.html` 的 `[可改]` 区；别动 `[勿改]`、`vendor/` 和生成物 `js/preview-bundle.js`；看效果直接打开 `file:///E:/Botyard-hand/botyard-build-gui/webui/preview.html`，改了 JSON/配置/页面片段先运行 `python tools/build_preview_bundle.py`（或运行 `preview.bat` 自动重建）；`python tools/check_ui.py` 必须 0 错误；出问题用 `backups\` 或 git 回退。**
