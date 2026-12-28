# tools/ - 共享检查与快照工具

纯 Python 3 标准库脚本，可跨工具复用（不需要安装任何第三方包，Windows / Linux 均可直接 `python` 运行）。

## check_ui.py - 静态检查

```bash
python tools/check_ui.py --ui-dir preview
python tools/check_ui.py --ui-dir webui \
  --config webui/config/ui.config.json \
  --labels webui/i18n/labels.zh-CN.json \
  --actions webui/js/actions.js
python tools/check_ui.py --self-test
```

### 参数

| 参数 | 说明 |
|---|---|
| `--ui-dir <dir>` | 要检查的 UI 目录（默认 `.`；递归扫描 `.html/.htm/.css/.js`，默认排除 `vendor/node_modules/.git/backups/dist/__pycache__/.venv`，可用 `--exclude <目录名>` 追加） |
| `--config <ui.config.json>` | 表格列/快捷键配置；缺省自动查找 `<ui-dir>/ui.config.json`、`<ui-dir>/config/ui.config.json`；自动缺失仅警告跳过，显式缺失报错 |
| `--labels <labels.json>` | 文案表；缺省自动查找 `<ui-dir>/labels.zh-CN.json`、`<ui-dir>/i18n/labels.zh-CN.json`；同上容错 |
| `--actions <actions.js\|actions.json>` | 动作注册清单；缺省自动查找 `<ui-dir>/actions.js`、`actions.json`、`js/actions.js`、`mock.js`；同上容错 |
| `--tokens <theme.css>` | 允许颜色字面量的 tokens CSS；缺省自动识别 `<ui-dir>/tokens/theme.css`、`styles/theme.css`、`theme.css`；未发现时所有 CSS 均按非 tokens CSS 检查颜色 |
| `--exclude <DIR>` | 额外排除的目录名（可重复） |
| `--self-test` | 运行 18 项内置自测（含各类违规用例与正常用例） |

### 支持的 actions 文件格式

- JS（推荐）：`BotyardUI.registerActions({ 'area.verb': function (ctx) {...}, ... })`、`BotyardUI.registerAction('area.verb', fn)`、`window.BotyardActions = { 'area.verb': fn }`（或 `ACTIONS`/`actions` 变量对象）；静态解析对象顶层键，忽略注释/字符串内容。
- JSON：字符串数组 `["a.b", "c.d"]`、对象键 `{"a.b": "说明"}`、`{"actions": [...]}`；也接受 `[{"name": "a.b"}]`。

### 校验规则摘要

- HTML（`html.parser`）：
  - `id` 非空且整个 UI 目录唯一（重复报错并指出首次出现位置）；
  - `data-action` 非空、无空白，且存在于 actions 清单；
  - `data-i18n` / `data-i18n-placeholder` / `data-i18n-title` / `data-i18n-aria-label` 键存在于 labels；
  - 完整页面允许本地外部 `<script src="...">`；HTML 片段禁止 `<script>`；禁止内联 `<script>` 内容、内联 `<style>` 块；
  - 禁止 `on*=` 内联事件、内联 `style=`（白名单：整段均为 `--*` CSS 自定义属性且不含颜色字面量）、`bgcolor`/`color` 属性；
  - 禁止 HTML 中出现硬编码颜色（去注释后检查 `#hex` / `rgb()` / `hsl()` / `hwb()` / `lab()` / `lch()` / `oklab()` / `oklch()` / `color()`）；
  - 禁止外链资源（`http://`、`https://`、`//` 的 `src/href/poster/data/action/background/srcset`）；`<a href="https://...">` 文档链接与注释允许；
  - `data-ui` 格式校验（推荐 `<area>.<component>[.<variant>]`，兼容单段 kebab，旧写法警告）；
  - 本地 `<link rel="stylesheet">`/`<script src>` 资源不存在给警告（路径以 `/` 开头或 `data:` 等跳过）。
- CSS：非 tokens CSS 禁止颜色字面量；所有 CSS 禁止 `url(http...)`/`@import "http..."` 外链；注释内颜色/链接不检查。
- JS：`getElementById('...')`、`byId('...')`、`querySelector('#...')`/`querySelectorAll('#...')` 引用的 id 必须存在于 HTML（尽力静态检查）。
- labels：合法 JSON、顶层对象、键非空字符串、值为字符串。
- config：合法 JSON、顶层对象；`tables.<list>.columns` 校验 key 唯一；`labelKey` 必须存在于 labels；`tables.<list>` 的列键集合与 HTML `data-list="<list>"` 内 `data-column` 集合一致（缺失/多余为错误，顺序不一致警告；配置与 HTML 单边存在为警告）；`shortcuts` 的值为已注册动作（未知报错），浏览器保留键给警告。

### 输出与退出码

- 中文报告：目标目录、解析到的 config/labels/actions/tokens、排除目录、`[错误]/[警告] (规则名) 文件:行: 说明`、统计（HTML/CSS/JS 数、id 数、data-action 引用、已注册动作、data-i18n 引用、labels 键数、表格数、JS 引用 id 数）、结果。
- 退出码：`0` 通过（允许警告）；`1` 存在错误；`2` 用法错误或 `--ui-dir` 不存在。

### 确定性自测（覆盖违规用例）

```bash
# 内置自测（含：内联 onclick、硬编码颜色、未知 data-action、缺失 i18n 键、重复 id、外链 CDN 等）
python tools/check_ui.py --self-test

# unittest 回归（含 CLI 退出码验证：违规用例非 0 退出）
python -m unittest discover -s tools/tests -v
```

内置自测的 18 个用例：
干净样例通过、自动发现 config/labels/actions、内联 onclick 违规、硬编码颜色（HTML/CSS）、tokens 文件颜色白名单、未知 data-action、缺失 i18n 键、重复 id、外链 CDN、HTML 片段 script / 内联 script、内联 style 与自定义属性白名单、JS 引用不存在 id、config 列与 data-column 不一致、非法 JSON、快捷键动作与保留键、缺省输入容错、干净片段与 BotyardActions、JSON actions 清单。

## snapshot_ui.py - UI 目录快照

```bash
python tools/snapshot_ui.py --ui-dir preview --reason "调整前"
python tools/snapshot_ui.py --ui-dir preview --backup-root backups/preview --reason "改样式前"
python tools/snapshot_ui.py --ui-dir preview --name preview --exclude tmp --reason "调整前"
python tools/snapshot_ui.py --self-test
```

- 参数：`--ui-dir`（必填）、`--backup-root`（缺省为目标 UI 同级 `backups/`）、`--reason`（写入清单）、`--name`（缺省目标目录名）、`--exclude`（可重复；默认排除 `.git/__pycache__/node_modules`，并自动排除嵌套在 UI 目录内的备份根）、`--self-test`。
- 备份目录：`<backup-root>/<name>-<YYYYMMDD-HHMMSS>/`；同秒碰撞自动追加 `-2`、`-3`…；空目录报错。
- 复制后校验：文件数、总大小、逐文件大小与 SHA256 与源目录一致；失败清理半成品并退出 `1`。
- `manifest.json` 字段：`schemaVersion`、`tool`、`name`、`reason`、`source`、`backup`、`timestamp`、`fileCount`、`totalBytes`、`excludes`、`files: [{path, size, sha256}]`。
- 退出码：`0` 成功；`1` 快照/校验失败；`2` 缺少 `--ui-dir` 等用法错误。

## 测试

```bash
python -m unittest discover -s tools/tests -v
```

- `tools/tests/test_check_ui.py`：内置自测 18/18、干净样例 CLI 退出码 0、四类违规用例（内联 onclick / 硬编码颜色 / 未知 data-action / 缺失 i18n 键）CLI 退出码非 0、显式输入缺失报错、目标目录不存在退出码 2。
- `tools/tests/test_snapshot_ui.py`：内置自测 4/4、CLI 快照与 manifest 校验、缺少 `--ui-dir` 退出码 2、不存在的 UI 目录退出码 1。
