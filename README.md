# X-build-tool

按 `team-dev-config` 的约定，把 CMake 工程的**编译 / 烧录 / 调试**收到一个窗口里：选产品 → 选变体和档位 → 点按钮。HTML/Web 版（`web_main.py` + `webui/`）是当前正式版本。

> 详细用户手册（Word，10 页，带界面截图）：[`docs/用户手册.docx`](docs/用户手册.docx)
> Markdown 源：[`docs/用户手册.md`](docs/用户手册.md)，由 [`tools/make_manual.py`](tools/make_manual.py) 生成。

- 只读产品工程：`team-dev.json`、`CMakePresets.json`、`build/` 默认不写。例外只有三处，且都会先备份：`VS Code` 页签生成配置、`调试` 写一条 launch 配置、工具链装好后补写 `.vscode/settings.json`。
- 轻依赖：Python 3.9+ 标准库（Web 版入口 `web_main.py` 不依赖 tkinter）；前端在 `webui/`，本地 HTTP/SSE 服务只监听 `127.0.0.1` 并用随机 token 校验；打包后的单文件 exe 目标机无需 Python。
- 工具链按 `toolchain.lock.json` 解析绝对路径，不信任 `PATH`（本机 PATH 上的 cmake 是 4.4.2，锁里是 4.4.4）。优先用产品自己的锁表；产品没有时用工具自带的 `tools/setup/toolchain.lock.json`（打包后的 exe 用内嵌副本），所以没有 `tools/setup/` 的工程也能编译。
- **工具链自动安装**：启动时自检，缺 cmake / ninja / gcc / openocd 就按锁表下载 → 校验 SHA256 → 解压 → 验证版本；状态栏进度条显示整体百分比与当前步骤（下载某组件 / 校验 / 解压 / 验证）；锁表里有 `host-gcc`（宿主机测试用的原生 MinGW-w64 GCC）时也一并安装，不需要 PowerShell，也不依赖各工程的 `install-toolchain.ps1`。

![构建页](docs/ui-build.png)

![环境页](docs/ui-env.png)

## 快速开始

```powershell
# 1) 源码运行（开发/调试用，工程目录里就能用；自动打开浏览器窗口）
python web_main.py
python web_main.py --dev              # 开发模式：静态资源禁缓存 + 监听 webui/ 变更
python web_main.py --no-open          # 只启动服务并打印带 token 的 URL

# 2) 打包：单文件 exe + 安装包 + 免安装软件包（输出到 release/）
pwsh -File .\build_exe_web.ps1
```

启动后：左边选产品 → 中间选构建目标 → 右边点操作。第一次运行会做一次工具链自检；缺了会**自动在后台装**（联网下载约几百 MB），进度打在日志里。`products.json` 放在 exe 同目录（或工具根目录）即生效。

- `build_exe_web.ps1` 默认把 `web_main.py` + `webui/` + `tools/setup/toolchain.lock.json` 打成单文件 exe，并生成 Windows 安装包与 zip 软件包（详见下方「HTML/Web 版打包」）。
- 旧 Tk 入口 `main.py` / `run.bat` / `run.ps1` / `build_exe.ps1` 已删除。

### 工具链与离线安装

- 默认装到 `%USERPROFILE%\.botyard\toolchains`（版本由 `tools/setup/toolchain.lock.json` 锁死）。
- 网络受限：把官方压缩包（cmake / ninja / gcc / openocd / host-gcc 的压缩包）放进一个目录，设环境变量 `BOTYARD_TOOLCHAIN_ARCHIVE` 指向它即可离线安装；文件名和 SHA256 必须与锁表一致。
- 下载优化：大文件自动用 4 个连接分段下载（HTTP Range，默认 `BOTYARD_DOWNLOAD_THREADS`=4，可设 1–8），中途断开会自动重试；状态栏显示百分比与实时速度；用镜像可设 `BOTYARD_TOOLCHAIN_MIRROR`（前缀拼接或含 `{url}` 的模板，下载后仍校验锁表 SHA256）。
- 日志区工具栏有「复制命令」（只复制最近一次命令）和「复制日志」（一键复制全部日志）。
- 「环境」页的「安装/修复工具链」按钮可以手动重跑；安装完成后会自动把工具路径写进各产品的 `.vscode/settings.json`（有备份），VS Code 里的构建/调试直接可用。

### 同步 botyard-skills（自动）

- **自动**：启动时后台扫描含 `skills/active/keil-to-cmake/scripts/sync-project.py` 的 `botyard-skills` 仓库（旧名 `team-dev-config` 不自动使用，只提示）；`git fetch` 发现落后提交或锁表有变化就自动同步。**手动**：环境页「同步 botyard-skills」按钮；找不到仓库时会弹目录选择并记住。
- 动作依次是：`git pull --ff-only`（仓库脏或拉取失败就跳过 pull，用本地内容继续）→ 锁表复制到工具目录 `tools/setup/toolchain.lock.json`（不同才写，旧锁备份到 `%LOCALAPPDATA%\botyard-build-gui\backups\skills`）→ 对每个有 `team-dev.json` 的产品跑 `sync-project.py` 和 `sync-agent-rules.py` → 跑 `scripts/install-skills.py install` 更新用户 agent 目录里的 skills 链接 → 刷新环境页并按新锁表补装缺失组件（如 host-gcc）。
- **本地修改冲突（自动解决，不跳过、不丢本地定制）**：`sync-project.py` 默认不加 `--adopt`，发现产品里的 `.vscode/tasks.json`、`.vscode/launch.json`、`CMakePresets.json`、调试 cfg、安装脚本等托管文件被本地改过/未托管时会拒绝覆盖。工具会正面解决：
  1. 先把被本地改过的托管文件（按同步前 `.team-dev-version.json` 摘要与当前内容比对判定，单纯过期的模板文件不算）原样备份到 `%LOCALAPPDATA%\botyard-build-gui\backups\skills\<产品>-<时间戳>\`；
  2. 运行 `sync-project.py --adopt`，让所有托管文件采用 botyard-skills 新模板；
  3. 把本地定制合并回新模板：
     - `.vscode/tasks.json`：按 `label` 合并，本地额外任务与 `group` 等定制字段保留，新模板字段/任务补齐；
     - `.vscode/launch.json`：按 `request + executable` 匹配，本地名称/`liveWatch`/`postLaunchCommands`/ST-Link 等配置保留，本地额外配置全部保留，新模板新增配置（如 attach）追加；
     - `CMakePresets.json`：模板管理的 preset 用新版，本地额外 preset（如 `-Og` 变体）保留；
     - 其它非 JSON 文件（调试 cfg、安装脚本等）：本地版本原样保留；未被本地修改的过期文件才采用新模板；
  4. 日志写明检测到的本地修改文件、备份目录、合并保留的文件；汇总显示「产品 ok/total；合并保留本地修改 N 个（已备份）」。备份/合并失败时按失败记录，不会静默丢弃本地修改。
  - 说明：手工改过的 JSONC（带 `//` 注释）合并后会规范化为标准 JSON，原始文件完整保存在上述备份目录。
- 需要系统 PATH 里有 Python 3 才能跑这些脚本；没有 Python 时锁表仍会更新，但产品同步、AGENTS 和 skills 安装会报错跳过。

### 工程更新后自动同步

- 每 2 秒对比产品清单以及各工程的 `CMakePresets.json`、`team-dev.json`、`CMakeLists.txt`、`cmake/**/*.cmake`、`*.ld` 和 `tools/setup/toolchain.lock.json` 的快照。`git pull`、切分支或手工改动工程文件后，工具会自动重新加载产品与构建目标（编译/烧录中不打断，结束后再刷新），不需要重启。
- `products.json` 里过期的 `kind`（如已经切到有 CMake 的分支仍写着 `git-only`）会自动写回实际类型；旧的 `当前没有 CMake 配置` 说明随之一并清掉。
- 未在 `products.json` 手写 `debug.targetRules` 时，会从 `cmake/botyard-firmware.cmake` 的 `BOTYARD_VARIANT_FAMILY_*`（g0/g4/h7）自动推断各变体的 OpenOCD target。工程更新家族表后自动生效；`targetRules` 仍作为显式手工覆盖，优先于自动推断。
- 工程默认的 interface / transport / target / speed 变了，`.gui-state.json` 里仍在沿用旧默认值的探针设置会自动跟随新默认值；用户改过的非默认值保留。
- 合并对话框记住的 boot 变体如果已不存在，会回退到按 App 变体自动配对；app 基址若仍沿用链接脚本默认值，链接脚本更新后跟着更新，手动改过的基址保留。

### 这台机器上的 Low 标签（重要）

`E:\Botyard-hand\Botyard-hand4` 整个目录带 **Low 完整性标签**（沙箱 ACL 的遗留）。**在目录里直接复制/新建的 exe 会继承 Low 标签**，运行时会被降权：轻则 PyInstaller 解压失败（`Could not create temporary directory!`），重则 `cmake` 写不了 `build/`。

`build_exe_web.ps1` 已经绕开了这个坑，流程是：

1. 在工作区里 PyInstaller 打包；
2. 把 exe / 安装包 / zip 复制到上级 Medium 中转目录，换掉 Low 标签；
3. 再 **Move** 到 `release/`——同卷 Move 会保留文件自己的标签，所以最终产物是 Medium；脚本还会对每个产物检查不得带 Low 标签。

所以：**发布用产物统一由 `build_exe_web.ps1` 生成；不要用复制/另存的方式覆盖 release 里的 exe**，否则会被降权。升级/改代码后重新跑一次 `build_exe_web.ps1` 即可。

排查命令：`X-build-tool.exe --env`（或 `python web_main.py --env`）会打印「进程完整性」，Medium 正常，Low 说明被复制坏了。

`python.exe` 装在用户目录，不受这些标签影响，所以源码版（`python web_main.py`）随便跑。

### 分发 exe

`build_exe_web.ps1` 会输出到 `release/X-build-tool-<版本>-win-x64/`：单文件 `X-build-tool-<版本>-win-x64.exe`（与 `products.json` 同目录直接运行）、`...-Setup.exe` 安装包和 `...zip` 免安装软件包。

目标机第一次启动会自检工具链，缺了自动下载安装（联网）或读 `BOTYARD_TOOLCHAIN_ARCHIVE` 做离线安装；`products.json` 的 `path` 按目标机的工程位置改成相对或绝对即可。注意 exe 没签名，首次运行 Windows 会弹 SmartScreen（更多信息 → 仍要运行）。

### HTML/Web 版打包（安装包 + 软件包）

```powershell
# 默认产品名 X-build-tool，版本读取 buildgui/__init__.py 的 __version__，输出到 release/X-build-tool-<版本>-win-x64/
pwsh -File .\build_exe_web.ps1
# 指定版本（例如 1.1.0）
pwsh -File .\build_exe_web.ps1 --version 1.1.0
# 只打包不做最后的安装/解压自检
pwsh -File .\build_exe_web.ps1 -SkipVerify
```

- `release/<product>-<version>-win-x64/<product>-<version>-win-x64.exe`：单文件免安装可执行程序（当前默认 `X-build-tool-1.1.0-win-x64.exe`）；与同目录的 `products.json` 一起直接运行即可，无需安装。发布目录也会附带 `products.json` 与 `README.md`。
- `release/<product>-<version>-win-x64/<product>-<version>-win-x64-Setup.exe`：Inno Setup 安装包（默认 product 为 `X-build-tool`）。按当前用户安装到 `%LOCALAPPDATA%\Programs\X-build-tool`（不弹 UAC；默认不装到 Program Files，因为工具运行时要写 exe 同级的 `.gui-state.json` 和 `tools/setup`），创建开始菜单/桌面快捷方式与卸载项；覆盖安装保留已有 `products.json`。
- `release/<product>-<version>-win-x64/<product>-<version>-win-x64.zip`：免安装软件包。解压后运行 `X-build-tool\X-build-tool.exe`，`products.json` 与 exe 同级；`webui/` 与 `tools/setup/toolchain.lock.json` 已内嵌进单文件 exe。
- 发布目录同时生成 `release-notes.md`、`SHA256SUMS`、`manifest.json`；同版本重打会先把旧目录归档到 `release/archive/` 再做回退检查。首次打包时如果机器上没有 Inno Setup，脚本会自动下载官方 6.7.3 并按当前用户装到 `%LOCALAPPDATA%\botyard-build-tools\innosetup-6.7.3`（也可用 `BOTYARD_INNO_ISCC` 指向已有的 `ISCC.exe`）。
- 本机工具目录带 Low 完整性标签：脚本使用上级 Medium 中转目录换标签（仓库内 PyInstaller 打包 → 复制到上级 Medium 中转目录 → 同卷 Move 到 `release/`），并对最终产物检查不得带 Low 标签。
- 打包前自动运行 `python tools/check_ui.py` 与 `python tools/build_preview_bundle.py --check`；打包后默认解压 zip 并静默安装/卸载安装包，各跑一次 `--web-smoke` 验证（`-SkipVerify` 可跳过）。
- 品牌图标：`webui/assets/app-icon.svg` / `.png` / `.ico` 由 `python tools/make_icon.py` 生成，页面 `index.html` / `preview.html` 用作 favicon（错误风格页面/应用窗口图标），打包时同时作为 exe 图标（PyInstaller `--icon`）与安装包图标（Inno `SetupIconFile`）。

## 操作矩阵

| 按钮 | 做什么 | 用哪个档 |
|---|---|---|
| 仅配置 | `cmake --preset <p>` | 选中的 |
| 编译 | configure + `cmake --build --preset <p>` | 选中的 |
| 烧录 | 只烧现有 ELF（不编译） | 选中的 |
| 调试 | 确保 `.vscode/launch.json` 里有当前目标的配置，然后**打开 VS Code**；按 F5 进源码调试 | 选中的 |
| 编译+烧录 | 编译后烧 | 选中的 |
| 清理 | 删掉该 preset 的构建目录 | — |
| 停止 / 取消 | 中断正在跑的编译 / 烧录（按进程树杀） | — |
| 测试连接 | `openocd -c "init; shutdown"`，2 秒判断探针在不在 | — |
| 选项字节… | 读取 / 修改目标芯片的 STM32 选项字节（RDP/BOR/看门狗/复位/启动/写保护等） | 见「STM32 选项字节」 |

「调试」不在 GUI 里开 GDB 控制台了——没有源码窗口的单步没意义。GUI 写一条 `[Botyard] <变体> — 烧写并调试` 的 cortex-debug 配置（指向当前 ELF 和 OpenOCD cfg，不挂 `preLaunchTask`），然后用 `code` 打开产品目录；调试由 VS Code 的 cortex-debug 负责（源码、断点、寄存器、调用栈都有）。

「调试」强制 `-debug` 档（LTO 关、带完整调试信息）。core/head 有 `<variant>` 和 `<variant>-debug` 两档；`botyard-hand-boot` 没有 `-debug` 档，就用该 preset 自己的 ELF，日志里会提示。

`all` 是「全部变体（Release）」汇总构建：可以编译、可以烧录（从产物下拉里挑一条），**不能调试**——调试请选具体变体的 Debug 档。

编译是增量的：源码、Git 状态和构建配置都没变时，工程自己的 APP 元数据脚本会复用旧时间戳，Ninja 不重新链接，`最近产物` 的日期也就保持不变（那是上次真正生成它的时间，不是漏刷新）。这时日志会提示「没有重新链接：源码和 Git 状态都没有变化，现有产物已是最新」，状态栏显示「已是最新（未重新链接）」。想要一份新时间的产物：改源码后再编译，或先「清理构建目录」再编译。

**删除变体**：VS Code 页签生成的 preset 在 `CMakePresets.json` 里带 `vendor.botyard.generated` 标签（团队变体没有，GUI 不展示这个标签）。构建目标表支持 Ctrl/Shift 多选；选中项全部带标签时「构建目标」面板里（「烧录/调试产物」下拉框右侧）的「删除变体」才可点（含团队变体则置灰），点击后二次确认，只删这些条目的 configure preset / buildPreset / task / launch 配置（产品与外层工作区镜像里的 launch 配置一并删除，写前备份），工程原有配置和其他追加项不动；构建目录用「清理构建目录」单独删。旧版本生成、还没标签的 preset 第一次被选中时会自动补标签。

### 编译后自动投递 Release 产物（firmware_packet）

构建页「构建目标」下方「产物投递」小框默认勾选「编译后自动投递 Release」：本工具发起的编译成功（返回码 0）后，把 Release 档产物自动复制到 `..\firmware_packet`（相对工具目录，即 `E:\Botyard-hand\firmware_packet`）的 `S1` / `S2` 目录。同一处显示当前根目录，可直接输入相对工具目录的路径或绝对路径（回车/失焦生效），`更改…` 选文件夹后同盘会自动存成相对路径，`默认` 恢复 `..\firmware_packet`；开关与路径记在 `.gui-state.json` 的 `firmware_packet` 项（`root` 为空表示默认路径）。命令行的 `--smoke` 也遵循同一设置。

> 打包后的 exe 位于仓库 `release/<product>-<version>-win-x64/` 时，默认投递根目录会自动按仓库根解析（仍指向仓库上一级的 `firmware_packet`，不会落到 `release/firmware_packet`）；安装版（如 `%LOCALAPPDATA%\Programs\X-build-tool`）默认相对 exe 所在目录，可在界面改成绝对路径。

- **哪些编译投**：team-dev 的 Release 档、`all`（全部变体 Release）、boot 的单档、VS Code 页生成的 `<variant>-release-<O>`；不投 `-debug` / `<variant>-debug-<O>` / `host-tests`。
- **投哪些文件**：只收该 preset 构建目录 `bin/` 下的 `app-*.bin` 和 `boot-*.bin`，跳过 `.metadata.bin`、`.hex`、`.elf`、`.map`、`merged-*.bin`；每个产物家族（去掉末尾 `-v<版本>`）只取 `bin/` 里最新的一份，历史版本不带过去。
- **目录映射**：文件名含 `s1` → `S1`，含 `s2` → `S2`；`common` 系列（`app-`/`boot-drive-common-*`）同时进 `S1` 和 `S2`，但 `drive-common-rope_dual`（app / boot）只进 `S1`（S2 没有 dual 产品）；匹配不到 S1/S2 的（如 d22 产物）跳过并在日志说明。根目录以及缺少的 `S1` / `S2` 按需自动创建。
- **文件名与覆盖**：保持原名（版本号已在名字里），唯一固定别名 `app-drive-pushrod-*` → `app-drive-common-pushrod-*`；目标同名文件内容相同就跳过（日志记「已是最新」，不刷新修改时间），内容不同才覆盖；若新版本号比目标目录里同家族旧文件高，新版本就绪后自动删除那些低版本文件（更高版本和其他文件名不动，删除失败只记警告）。
- **日志与失败**：每次投递逐条写日志，不弹窗；失败（目录建不了、文件被占用等）只记警告，不影响编译成功；增量编译未重新链接也会同步。只对之后的编译生效，不回填现有产物。

### 合并 BootLoader + App

![合并对话框](docs/ui-merge.png)

选中 **App 产品及其变体** 后，点构建页右侧「合并烧录…」打开对话框：工具优先用 `botyard-hand-boot`（也兼容旧的 `botyard-hand3-bootloader`），按变体名自动配对 boot 变体（core 的 legacy `core` 默认配 `ctrl-s2-core_h7`），可手动改。**不要从 BootLoader 工程里点这个按钮**，当前选的是 boot 工程时工具会提示改选 App 产品。地址默认读 app 链接脚本的 `FLASH ORIGIN`（H7 `0x08020000`、G0/G4 `0x08003000`），也可以手输 app 基址（要求 4 字节对齐、≥ boot 产物、≤ app 区末尾；和链接脚本不一致会警告）。合并 = boot.bin + `0xFF` 填充 + app.bin，写到 `<app build>/bin/merged-<artifact>-bl<版本>.bin`。

「合并并烧录」用构建页当前的探针参数把合并文件写到 `0x08000000`，然后 `dump_image` 读回、逐字节比对；不一致会报首个地址并可重试。烧前全片擦除沿用构建页的勾选。

### STM32 选项字节（读取 / 修改）

构建页「探针 / 目标」面板标题栏右侧的「选项字节…」打开对话框，用当前探针 / OpenOCD 配置读取并修改目标芯片的选项字节（支持 STM32G0 / G4 / H7，按当前「目标」配置里的 `target/stm32g0x.cfg` / `stm32g4x.cfg` / `stm32h7x.cfg` 自动识别；不走 `target` 里的其它系列会提示暂不支持）。

- **读取**：点「读取当前值」后，工具在一次 OpenOCD 会话里读取该系列的选项寄存器并用 `option_read` 显示当前原始 32 位值（兼容 OpenOCD 带 `Option Register: <地址> = 值` 前缀与 xPack 0.12.0-7 仅打印裸 `0x...` 两种输出格式）；同时解析 `device idcode`、RDP、`flash size` 与 `flash mode` 显示在系列信息里。上方「常用选项」把 `FLASH_OPTR`（G0/G4）或 `FLASH_OPTSR` / `FLASH_OPTSR2`（H7）解码成 RDP、BOR、看门狗、复位行为、BOOT、安全位等字段，下方「全部选项寄存器」列出 WRP / PCROP / SEC / PRAR / SCAR / WPSN / BOOT 等寄存器，可直接改原始 hex；G4 单 Bank 型号（如 G431）自动隐藏不存在的 Bank2 寄存器。
- **写入**：修改字段或原始值后点「写入选项字节…」。前端先弹出确认框（列出每个变化的寄存器旧值→新值）；后端会重新读取一次当前值，若与读取时不一致会拒绝（`option_changed`）并让你重读，防止目标被换过或状态漂移。写入前把当前全部寄存器原样备份到 `%LOCALAPPDATA%\botyard-build-gui\backups\option-bytes\<产品>-<preset>-<时间>.json`，备份失败则中止写入。
- **生效方式**：勾选「写入后立即加载并复位」（默认）时，G0/G4 执行 OpenOCD `option_load`（触发 OBL_LAUNCH / 选项重载复位），H7 执行 `reset run`；部分读保护变更需要断电再上电（POR）才完全生效。取消勾选则只写不加载，需手动复位/断电。写入成功后自动重新读取并显示回读值。
- **安全限制**：RDP Level 2（0xCC）不可逆，界面和后端都要求额外确认（`confirm_level2`）；从 RDP Level 1 降到 Level 0 会触发全片擦除，要求 `confirm_erase`；目标已在 RDP Level 2 时直接拒绝写入。写操作复用前台 `busy` 锁，编译/烧录等任务运行时返回 409。写只按字段定义的 `write_mask` 掩码，保留保留位和只读位（如 H7 的 `OPT_BUSY` / `OPTCHANGEERR`）。
- **DAPLink / HID**：OpenOCD 生成的 CMSIS-DAP 配置与 `daq-palm` 工程自带配置都会加 `cmsis-dap backend hid`，避免 Windows 下 CMSIS-DAPv2 USB bulk 接口打不开或连接 DP 失败。

## 产物管理（bin / hex）

![产物管理窗口](docs/ui-artifacts.png)

构建页左下「管理产物…」打开产物管理模态框：可按范围与目录浏览器扫描产物，收集 `*/build/**/bin/*.bin|hex`，按产品分树，列出名称 / 大小 / 修改时间 / **变体** / **档位**（按 preset 映射，同名文件用「Release / Debug / 全部」区分；「打开所在目录」仍跳到实际 bin 目录），支持排序与多选（复选框 + Ctrl/Shift）。

- **查看**：hex 显示文本，bin 显示十六进制 dump（前 64 KB，超出截断）；双击或「打开」用系统默认程序打开。
- **复制 / 剪切 / 粘贴**、删除、重命名（F2）、复制路径、粘贴到…、导出到…；粘贴冲突时问「覆盖 / 自动改名 / 取消」。
- **剪贴板**：保存在服务端会话（切换页面后仍可粘贴）；「系统复制 / 系统粘贴」调用 Windows 文件剪贴板（非 Windows 提示不可用）；「添加文件…」通过文件浏览器多选把文件加入剪贴板，再粘贴到目标目录。
- **过滤**：默认只看 `.bin`；顶部「类型」可切 `bin` / `hex` / `全部`，默认还跳过 `.metadata.bin`；勾「显示 metadata」「包含非 bin 目录」放宽。
- **多选**：复选框逐项勾选，或 Ctrl/Shift 多选；「全选当前」「清空选择」；顶部显示已选数量；复制/剪切/删除/复制路径/系统复制作用于已选集合。

### 快捷键

构建页右侧「配置快捷键」（「调试：交给 VS Code」提示下方）打开设置窗口，可给「仅配置 / 编译 / 烧录 / 调试 / 编译+烧录 / 编译+烧录+调试 / 测试连接 / 停止 / 取消」分别绑定按键（「编译+烧录+调试」按钮已从布局移除，仍可通过快捷键触发）。

- 只接受 F1–F12，或带 Ctrl/Alt 的组合键（避免打字误触）；F2/F3 与编辑器常用 Ctrl 键（S/C/X/V/F/A/Z/Y）保留；
- 保存在 `.gui-state.json`，冲突时询问是否改给当前动作；可单项清除或全部清除；
- 焦点在输入框时 Ctrl 组合键不触发（F 键全局可用）；弹窗/子窗口打开时不触发；
- 默认不绑定任何键。

## VS Code 页签：生成 launch.json / tasks.json / preset

给不想在 GUI 里点的人准备的第二条路：在 VS Code 里按 F5 就能「重编 + 烧写 + 调试」。

![VS Code 页签](docs/ui-vscode.png)

**怎么用**：选产品 → 表格里给每个变体设档位（`Debug` / `Release`，也能手输自定义档位）和优化等级（下拉 `-O0/-O1/-O2/-O3/-Og/-Os/-Ofast`，也能手输）、LTO、printf 浮点、是否额外生成 attach → 「预览」看三个文件的结果 → 「生成到工程」。生成的 preset 名是 `<变体>-<档位>-<等级>`（Debug 档仍是 `<变体>-debug-<等级>`，Release 是 `<变体>-release-<等级>`）。

**生成什么**

| 文件 | 改动 |
|---|---|
| `CMakePresets.json` | **追加** `<variant>-debug-<tag>`（如 `ctrl-s2-core_h7-debug-O2`）的 configure preset + buildPreset，继承 `base`、独立构建目录；团队默认的 `<variant>-debug` 不动 |
| `.vscode/tasks.json` | 追加 `configure <preset>` / `build <preset>` 两个任务（形状与 team-dev 生成的一致） |
| `.vscode/launch.json` | 追加 `<variant> [O2] — 烧写并调试`（`preLaunchTask` 指向上面的 build 任务）和可选的 `— 连接现有固件` |

- 优化变量按产品自动识别：core/head 是 `BOTYARD_OPTIMIZATION`，finger/palm 是 `BOTYARD_OPT_FLAGS`（`products.json` 里也可显式指定）。所有工程都恒定带 `-g3`，选 `-O2` 也有调试符号。
- 写盘前把原文件备份到 `%LOCALAPPDATA%\botyard-build-gui\backups\<产品>\`（不往工程里丢 `.bak`）；生成记录记在 `.gui-state.json` 里，支持「恢复备份」和「清理本工具生成项」。
- 重复生成是幂等的：先按记录删掉上次生成的条目，再写当前表格的，不会堆重复项。
- **注意**：这三个文件由 team-dev-config 生成，重跑 `sync-project.py` 会覆盖本次修改；生成时会提示。
- 没有可编辑优化变量的工程（如 `botyard-hand-boot`）：按现有 preset 生成 configure/build task + launch（不新增 preset，F5 仍可构建）；`botyard-hand-d22-palm` 的 `-O2` 有运行异常风险，表格里会标黄提示。

## CMake 页签：读/改配置、注入 include 与宏、缓存变量

![CMake 页签](docs/ui-cmake.png)

左边是产品文件树（懒加载，跳过 `.git` / `build` / `__pycache__`），双击打开；右边三个子页签：

**编辑**
- 行号、CMake 语法高亮、`Ctrl+F` 查找、`F3` 下一个、替换/全部替换、`Ctrl+S` 保存。
- 打开时保持原文件的编码（UTF-8/BOM）和换行（CRLF/LF）；保存前自动备份到 `%LOCALAPPDATA%\botyard-build-gui\backups\<产品>\`。
- 文件在外部被改过（mtime/size 变了）时，保存会先问你「覆盖/放弃」。
- 可编辑白名单：`CMakeLists.txt`、`cmake/**/*.cmake`、`CMakePresets.json`、`CMakeUserPresets.json`、`tools/debug/*.cfg`；其他文件只读（生成的 `cmake/botyard-gui.cmake` 也只读）。
- 保存 `CMakePresets.json` 会提示「sync 会覆盖」；「保存并配置」= 保存后跑一次当前 preset 的 configure。

**注入配置**（类似 Keil 的 Folder Setup，但不手写 CMake）
- 「添加目录…」把 include 目录加入列表（工程内写成相对路径，工程外写绝对路径并校验存在）；「添加文件…」选单个/多个文件，取它所在的目录作为 include 路径。重复检测按目录覆盖关系：和已添加项相同、已在已添加目录下、或新目录包含已添加项，都会判为重复并跳过。「添加定义…」加宏（`NAME` 或 `NAME=VALUE`）。
- 支持上移/下移/删除，顺序即写入顺序；配置按产品记在 `.gui-state.json`。
- 「预览」看生成结果；「生成」写 `cmake/botyard-gui.cmake` 并在 `CMakeLists.txt` 里插一行 `include(cmake/botyard-gui.cmake)`（带 `# [botyard-gui]` 标记，插在第一个 `add_executable`/`add_subdirectory` 之前）；「生成并配置」再多跑一次 configure；「移除工具配置」删生成文件并去掉那行 hook。
- 只追加，不改工程原有 include/宏；生成文件重跑会覆盖，别手改它（改 CMakeLists 或回到 GUI）。

**缓存变量**（cmake-gui 风格）
- 跟随「构建」页当前构建目标的 `CMakeCache.txt`；没有 cache 时提示先 configure。
- 默认隐藏 `INTERNAL` 和 `CMAKE_` 开头的内部变量，勾「显示内部/CMAKE_ 变量」可全看；双击编辑（BOOL 下拉、PATH 输入）。
- 「应用并配置」= 用 `cmake -S <根> -B <构建目录> -D<变量>=<值>` 重新配置（保留其余 cache）。注意 preset 里定义的变量下一次 `cmake --preset` 会被覆盖；想长期生效改 preset（VS Code 页签那套）。

## 调试是怎么跑的（VS Code）

GUI 不再起 GDB 控制台——没有源码窗口的单步没意义。点「调试」时：

1. 检查当前目标有没有 ELF（没有就提示先编译）；
2. 往产品的 `.vscode/launch.json` 写一条 `[Botyard] <变体> — 烧写并调试` 的 cortex-debug 配置：`request: launch`、指向当前 preset 的 ELF、`configFiles` 指向工程的 OpenOCD cfg（没有就生成到缓存目录）、`runToEntryPoint: main`、**不挂 `preLaunchTask`**（编译/烧录归 GUI 管）；同名替换，不会堆重复项；第一次写之前把 launch.json 备份到 `%LOCALAPPDATA%\botyard-build-gui\backups\<产品>\`；
3. 用 `code <产品目录>` 打开 VS Code，日志里告诉你「按 F5（或 Ctrl+Shift+D 选 `[Botyard] <变体> — 烧写并调试`）」。

VS Code 那边需要 `cortex-debug` 扩展和 `.vscode/settings.json` 里的 `cortex-debug.openocdPath` / `gdbPath`：打开「VS Code」页或点「生成到工程」时会自动补写这些键（带备份），不用手填；补写失败才需要去「环境」页检查工具链。端口 3333 被残留 OpenOCD 占着时 GUI 会在日志里警告，先关掉它再按 F5。

**VS Code 打开的是外层仓库（如 `Botyard-hand4`）而不是产品子目录时**：VS Code 只读工作区根目录的 `.vscode/launch.json` / `tasks.json`，所以本工具除了写产品自己的 `.vscode`，还会自动把这些任务/调试配置**镜像到外层工作区**：名称加 `<产品id> · ` 前缀、`${workspaceFolder}` 改写成 `${workspaceFolder}/<产品目录>`、任务 `cwd` 指向产品目录，并把这些工具路径补进外层 `.vscode/settings.json`（写前备份到缓存目录）；重复生成会替换旧镜像，恢复备份/清理生成项时也会从外层移除。启动时会自动把已生成过的配置补同步到外层；已经打开的 VS Code 没刷新时执行一次「开发人员: 重新加载窗口」或重新打开该文件夹即可在运行和调试图标里看到。产品目录自己的 `.vscode` 配置照旧生成。

## 命令行（不用 GUI 也能验）

```powershell
python web_main.py --list                 # 列出产品和构建目标
python web_main.py --env                  # 工具链解析结果
python web_main.py --env -p botyard-hand-ctrl-core
python web_main.py --smoke -p botyard-hand-ctrl-core -t <preset>   # 真跑 configure + build
python web_main.py --web-smoke            # 无界面冒烟：8 项检查（启动/静态页/token/SSE/heartbeat/shutdown）
```

`--smoke` 不烧录、不动探针，适合确认编译链路；`--web-smoke` 只验证本地 Web 服务链路，不写真实状态和 `products.json`。

## 产品清单

`products.json` 是唯一入口，`path` 支持相对本文件或绝对路径：

| id | 类型 | 说明 |
|---|---|---|
| `botyard-hand-ctrl-core` | team-dev | S1/S2 主控（H723），3 变体 × 2 档 + `all` |
| `botyard-hand-daq-palm` | team-dev | S2 手掌（G474），单变体 `daq-s2-palm`；Release 刻意 `-O0` |
| `botyard-hand-daq-finger` | team-dev | S2 手指（G031），单变体 `daq-s2-finger` |
| `botyard-hand-drive-bdc` | team-dev | 有刷电机驱动（CMake 工程） |
| `botyard-hand-drive-bldc` | team-dev | 无刷电机驱动（CMake 工程） |
| `botyard-hand-boot` | presets-only | 引导程序（G0/G4/H7）；探针目标按变体的家族表自动推断 |
| `botyard-hand-d22-core-h7` | git-only | H3 主控（当前无 CMake 配置，只读展示 git 信息） |
| `botyard-hand-d22-finger` | team-dev | H3 手指（CMake 工程） |
| `botyard-hand-d22-palm` | team-dev | H3 手掌（CMake 工程） |

> 上表与 `products.json` 当前登记的 9 个产品保持一致（2026-12-28 同步）。

启动时会递归扫工具目录附近（自身、上一层、上两层，最深 4 层，跳过 build/.git 等），发现没登记的 `team-dev.json` / `CMakePresets.json` 就在日志里提示，但不会自动改 `products.json`。`products.json` 里路径失效的记录会按目录名在扫描结果里自动重定位；工具被放到别的目录/别的盘也能找到工程。

### 在工具里管理产品

构建页左下角「管理产品…」打开编辑窗口：

- **添加未登记工程…**：列出扫到、但还没登记的 CMake 工程，可多选添加（自动推断 `team-dev` / `presets-only`，id 撞了就加后缀）。
- **扫描目录…**：指定任意目录（如 `F:\01_Working`），递归最多 8 层找工程，再从中挑要登记的；工具放在哪都不影响。
- **编辑…**（或双击一行）：改 id、显示名、路径、类型、说明、优化变量；路径支持相对本文件（`../my-board`）或绝对路径，保存前校验目录存在。
- **删除**：只从清单里移除，不动工程目录。
- **打开 products.json**：用 VS Code 打开原文件，手改也行。

失效的工作树（`.git` 文件指向的仓库已不存在）会自动跳过，不出现在产品列表，也不会被当作未登记工程提示。保存是原子写、保留 `_comment` 和既有字段，写完自动重新加载产品列表。`products.json` 结构就是：`schemaVersion` + `products[]`，每条含 `id` / `displayName` / `path` / `kind` / `note` / `optimizationVariable`，需要按 `debug` 覆盖探针或 target 的（比如 bootloader）仍建议手改。

### Git 与工作树

产品面板底部有「添加工程…」和「工作树…」；在「产品」表格里右键产品，可进行：

- **切换分支…**：列出本地分支 + 远端跟踪分支（选远端会用 `git switch --track` 建本地分支）；工作区有未提交修改时先问是否 `git stash push -u` 再切，取消则不动。
- **获取（fetch）**：`git fetch --all --prune`。
- **拉取…**：可选仅快进（默认）/ 合并 / 变基；脏工作区直接拦下。
- **提交…**：列出 `git status` 的改动文件（默认全选），填提交信息；流程是 `git reset` → `git add -- <勾选>` → `git commit -m`。
- **查看历史…**：只读窗口显示 `git log --graph --decorate --oneline --all -n 300`。
- **工作树管理…**：列出 worktree（路径 / 分支 / HEAD / 损坏或可清理 / 是否已登记产品），可新建（新建分支或检出已有分支，默认 `<仓库>-<分支>` 并自动登记为产品）、移除（默认不强删，失败后确认才 `--force`）、清理（`git worktree prune`）、修复（`git worktree repair`）、登记为产品。
- **添加工程…**：弹出多选目录窗口（按住 Ctrl 点选多个 / Shift 连选，或「添加当前目录」），可一次登记多个目录；已登记的工程目录和失效工作树会自动隐藏；任何目录都能登记（不要求先有 CMake）。有 `team-dev.json` 记 `team-dev`、有 `CMakePresets.json` 记 `presets-only`，都没有记 `git-only`；`git-only` 产品当前没有构建目标，切到有 CMake 的分支后会重新扫描并出现构建目标。
- 不包含 push；获取/拉取/提交在工作线程里跑，输出进日志区，完成后自动重扫产品与构建目标。损坏的工作树（例如 head 的 `.git` 仍指向改名前的旧目录）会显示 `- @ -`，操作前提示不是有效 git 仓库。

### 探针 / 目标

- core / head：默认值来自 `team-dev.json` 的 `debug`（`cmsis-dap` + `stm32h7x` + SWD + 1000 kHz）。
- bootloader：默认写在 `products.json` 的 `debug` 里，按变体名做目标映射——含 `_h7` 用 `stm32h7x`，其余 G4 板用 `stm32g4x`。
- 界面上的接口 / 传输 / 目标 / 速度可以改，按「产品:preset」记住。
- 工程自带 `tools/debug/*.cfg` 就直接用；没有就在 `%LOCALAPPDATA%\botyard-build-gui\openocd\` 生成临时 cfg，**不往产品目录写**。

### 加一个产品

在 `products.json` 的 `products` 里加一条：

```json
{
  "id": "my-board",
  "displayName": "my-board",
  "path": "../my-board",
  "kind": "team-dev",
  "debug": { "interface": "interface/stlink.cfg", "target": "target/stm32g4x.cfg",
             "transport": "swd", "speedKHz": 1000 }
}
```

`kind: team-dev` 走 `team-dev.json` 的变体；`kind: presets-only` 走 `CMakePresets.json` 的全部可见 preset。`debug` 是可选的覆盖项，`targetRules` 可以按变体名后缀改目标。VS Code 生成器用 `optimizationVariable` 指定优化等级变量（不填则从 profiles / CMakeLists 自动推断）。

## 目录

```
X-build-tool/
├─ web_main.py           Web 版入口（本地 HTTP/SSE 服务 / --list / --env / --smoke / --web-smoke）
├─ build_exe_web.ps1     打包：单文件 exe + 安装包 + 免安装软件包（Inno Setup）
├─ products.json         产品清单
├─ README.md
├─ buildgui/             后端逻辑（预设/编译/烧录/VS Code/工具链/Web 服务等）
├─ webui/                HTML/Web 前端（页面、样式、JS、文案、配置、预览）
├─ tools/                检查/快照/预览包/手册/工具链锁表/安装包脚本（tools/installer/）
├─ docs/                 用户手册与界面截图
├─ tests/                unittest（不需要板子和探针）
└─ release/              打包产物（本地生成，不入库）
```

运行期写入只有两处：工具目录下的 `.gui-state.json`，和 `%LOCALAPPDATA%\botyard-build-gui\`（openocd 临时 cfg、gdb 脚本、日志）。

## 已知限制

- 只覆盖 CMake 工程；Keil（bdc / bldc / hand4-bootloader / d22-finger / d22-palm）不在范围内。代码里预留了 `kind`，以后加适配器。
- 不做 `botyard-flash.exe` 那条串口/CAN 现场升级线。
- 不做内嵌调试器：调试交给 VS Code 的 cortex-debug（源码、断点、调用栈都在那边）。
- 安装包仅支持 Windows x64；exe 未签名，首次运行可能弹 SmartScreen。

## 测试

```powershell
python -m unittest discover -s tests -v
```

覆盖预设展开、变体/档位识别、目标映射、产物选择、cfg 生成、烧录命令、gdb 脚本、状态读写。测试用的临时目录放在 `tests/.tmp/`（DSH 沙箱下 `tempfile.mkdtemp` 建的 0o700 目录不可访问）。


















