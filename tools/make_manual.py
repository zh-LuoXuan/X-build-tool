"""生成 X-build-tool 的用户手册（Markdown + Word）。

用法：
    python tools/make_manual.py
输出：
    docs/用户手册.md
    docs/用户手册.docx
"""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
MD_PATH = DOCS / "用户手册.md"
DOCX_PATH = DOCS / "用户手册.docx"

FONT = "Microsoft YaHei"
MONO = "Consolas"

# ------------------------------------------------------------------ 内容

BLOCKS: list[tuple] = []


def h(level: int, text: str) -> None:
    BLOCKS.append(("h", level, text))


def p(text: str) -> None:
    BLOCKS.append(("p", text))


def bullets(items: list[str]) -> None:
    BLOCKS.append(("bullets", items))


def numbered(items: list[str]) -> None:
    BLOCKS.append(("numbered", items))


def table(headers: list[str], rows: list[list[str]]) -> None:
    BLOCKS.append(("table", headers, rows))


def code(text: str) -> None:
    BLOCKS.append(("code", text.strip("\n")))


def image(name: str, caption: str) -> None:
    BLOCKS.append(("image", DOCS / name, caption))


h(1, "X-build-tool 用户手册")
p("面向 Botyard 灵巧手固件团队的 CMake 构建 / 烧录 / 调试工具（HTML/Web 版）。"
  "本手册按界面页签逐个说明功能、操作步骤和注意事项，最后一节是常见问题。")
p("适用版本：X-build-tool 1.1.0（2026-12）；运行环境：Windows 10/11 x64（界面在 Edge / Chrome 等浏览器中打开）。")

h(2, "目录")
numbered([
    "功能概览",
    "安装与首次运行",
    "界面总览",
    "构建页：编译、烧录、测试探针",
    "环境页：工具链自检与自动安装",
    "VS Code 页签：生成优化等级配置",
    "CMake 页签：读改配置、注入 include 与宏、缓存变量",
    "调试流程",
    "产品管理（products.json）",
    "命令行用法",
    "打包 exe 与分发",
    "文件与数据位置",
    "常见问题（FAQ）",
    "已知限制",
])

h(2, "1. 功能概览")
p("工具围绕 team-dev-config 的约定工作：读取产品工程里的 team-dev.json / CMakePresets.json，"
  "用锁定的工具链编译，用 OpenOCD 烧录，用 VS Code 做源码级调试。主要能力：")
table(["能力", "说明"], [
    ["多产品", "products.json 登记产品，当前登记 9 个工程（主控 / 手掌 / 手指 / 驱动 / 引导等，见 §9）"],
    ["Web 界面", "本地 127.0.0.1 HTTP/SSE 服务 + 浏览器窗口；带随机 token 校验，不对外监听"],
    ["编译 / 烧录", "按 configure preset 编译；OpenOCD 烧录 ELF，支持校验、烧前全擦"],
    ["选项字节", "读取 / 修改 STM32G0/G4/H7 的选项字节：RDP/BOR/看门狗/复位/启动等字段与 WRP/PCROP 等原始寄存器；写前备份、写后回读，RDP 高风险二次确认"],
    ["调试", "写 launch.json 里的 cortex-debug 配置并打开 VS Code，按 F5 进入源码调试"],
    ["工具链", "按 toolchain.lock.json 解析绝对路径；缺失时自动下载、校验 SHA256、解压、验证"],
    ["VS Code 配置", "按变体设置优化等级 / LTO / printf / attach，追加 preset、tasks、launch 配置"],
    ["CMake 配置", "文件树 + 内嵌编辑器；界面上选目录/宏后生成 cmake/botyard-gui.cmake；"
                   "cmake-gui 式缓存变量表"],
    ["产物投递", "编译成功后自动把 Release 产物复制到 ..\\firmware_packet（相对工具目录）的 "
                 "S1 / S2 目录（可改路径、可关闭）"],
    ["产物管理", "按产品树浏览/预览 bin/hex，复制/剪切/粘贴/导出/删除/重命名与系统剪贴板"],
    ["合并烧录", "boot + app 合并与烧录（校验、dump_image 读回逐字节比对）"],
    ["Git / 工作树", "分支切换、获取、拉取、提交、历史、工作树管理"],
    ["关于 / 更新检查", "软件版本、版本日志、更新信息与手动/自动检查更新"],
])

h(2, "2. 安装与首次运行")
p("发布目录 release/X-build-tool-<版本>-win-x64/ 提供三种形态：单文件可执行程序 "
  "X-build-tool-<版本>-win-x64.exe、Windows 安装包 X-build-tool-<版本>-win-x64-Setup.exe、"
  "免安装软件包 X-build-tool-<版本>-win-x64.zip。目标机不需要安装 Python。")
numbered([
    "安装：双击安装包按向导安装（按当前用户默认装到 %LOCALAPPDATA%\\Programs\\X-build-tool，不弹 UAC，"
    "创建开始菜单/桌面快捷方式与卸载项）；也可以直接解压 zip 运行 X-build-tool\\X-build-tool.exe，"
    "或把单文件 exe 与 products.json 放在同一个可写目录。首次运行 Windows 可能弹 SmartScreen，点「更多信息 → 仍要运行」。",
    "启动后工具在 127.0.0.1 随机端口启动本地 Web 服务并用 Edge/浏览器窗口打开界面；"
    "同时自动做工具链自检：缺 cmake / ninja / arm-none-eabi-gcc / openocd（以及锁表里的 host-gcc 宿主机编译器）"
    "会在后台自动下载安装，进度显示在日志里。默认装到 %USERPROFILE%\\.botyard\\toolchains。",
    "网络受限：提前把官方压缩包放进一个目录，设置环境变量 BOTYARD_TOOLCHAIN_ARCHIVE 指向它，"
    "即可离线安装（文件名与 SHA256 必须和锁表一致）。",
    "装好工具链后，工具会自动把 cmake / gdb / OpenOCD 路径写进各产品的 .vscode/settings.json（带备份）。",
    "在「管理产品…」里确认 products.json 中产品路径都能解析（当前登记 9 个产品）；然后选一个产品点「编译」验证链路。",
])
p("也可以直接用 Python 源码运行：python web_main.py（需要 Python 3.9+ 标准库，不依赖 tkinter；"
  "--dev 开发模式、--no-open 只启动服务并打印带 token 的地址）。")

h(2, "3. 界面总览")
p("工具启动后在本机 127.0.0.1 随机端口提供 Web 界面，并用 Edge/浏览器窗口打开；页面顶部是四个页签，"
  "底部是日志区与状态栏（提示当前操作 / 错误与警告计数）。仅带启动 token 的地址可访问，不对外监听。")
table(["页签", "用途"], [
    ["构建", "选产品、选构建目标（configure preset）、编译/烧录/调试、看日志"],
    ["环境", "工具链逐项校验、安装/修复工具链"],
    ["VS Code", "按变体设置优化等级，生成 launch/tasks/preset 配置，恢复或清理"],
    ["CMake", "读改 CMake 文件、注入 include/宏、编辑缓存变量"],
])
image("ui-build.png", "构建页")

h(2, "4. 构建页：编译、烧录、测试探针")
p("左侧选择产品（显示当前分支与 commit），中间选择构建目标。目标是 team-dev 生成的 configure preset："
  "core/head 每个变体有 Release 与 Debug 两档；finger/palm 各一个变体；bootloader 是一组单档 preset。"
  "「all」是全部变体的 Release 汇总构建，不能调试。")
p("右侧「探针 / 目标」默认从 team-dev.json 读取（CMSIS-DAP / SWD / 1000 kHz），可改接口、传输、目标、速度，"
  "按「产品:preset」记住。工程自带 tools/debug/*.cfg 时直接用；没有时自动在缓存目录生成临时 cfg，"
  "不会写进产品工程。")
table(["按钮", "行为", "备注"], [
    ["仅配置", "cmake --preset <目标>", "只生成构建系统"],
    ["编译", "configure + cmake --build --preset", "增量编译"],
    ["烧录", "OpenOCD program <ELF> verify reset exit", "不编译，烧当前 ELF"],
    ["调试", "写 launch 配置并打开 VS Code", "按 F5 进入源码调试"],
    ["编译+烧录", "编译后烧录", "—"],
    ["停止 / 取消", "按进程树中断编译或烧录", "不结束 VS Code 调试"],
    ["测试连接", "OpenOCD init + shutdown", "判断探针是否在线"],
    ["清理构建目录", "删除该 preset 的 build 目录", "需要确认"],
    ["合并烧录…", "boot + app 合并与烧录", "见 4.1"],
    ["选项字节…", "读取 / 修改 STM32 选项字节", "见 4.2"],
    ["配置快捷键 / 关于", "打开快捷键设置 / 关于与更新检查", "默认不绑定快捷键"],
])
p("日志区实时显示命令和输出；GCC 报错行可点击跳到 VS Code；顶部有错误/警告计数；"
  "工具栏含清空、复制命令、复制日志、日志目录与自动滚动；日志按时间保存到缓存目录。")
p("**删除变体**：VS Code 页签生成的 preset 在 CMakePresets.json 里带 "
  "`vendor.botyard.generated` 标签（团队变体没有；GUI 不展示这个标签）。构建目标表支持 "
  "Ctrl/Shift 多选；选中项全部带标签时「构建目标」面板里（「烧录/调试产物」下拉框右侧）的「删除变体」才可点（含团队变体则置灰）。"
  "点击后二次确认，只删这些条目的 configure preset / buildPreset / task / launch 配置（产品与外层工作区镜像里的 launch 配置一并删除），"
  "构建目录不删（用「清理构建目录」）。旧版本生成、还没标签的 preset 第一次被选中时会自动补标签。")

h(3, "4.1 合并 BootLoader + App")
p("构建页右侧「合并烧录…」打开合并对话框，用于「boot + app 一次烧完」。boot 变体按 app 变体名"
  "自动配对（core 的 legacy `core` 默认配 ctrl-s2-core_h7），也可以手动选；地址默认读 app 链接脚本的 "
  "FLASH ORIGIN（H7 0x08020000、G0/G4 0x08003000），也可以手输 app 基址。")
bullets([
    "合并 = boot.bin + 0xFF 填充到 app 基址 + app.bin，写到 "
    "<app build>/bin/merged-<artifact>-bl<boot 版本>.bin；",
    "校验：boot 大小不超过 app 基址、app 不超出 Flash 区、基址 4 字节对齐；手改地址与链接脚本不一致会警告；",
    "「合并并烧录」用当前探针参数写到 0x08000000，烧完 dump_image 读回并逐字节比对，不一致会报首个地址、可重试；",
    "「烧前全片擦除」沿用构建页的勾选；产物缺失时对话框会提示先编译，不会自动编译。",
])
image("ui-merge.png", "合并 BootLoader + App 对话框")

h(3, "4.2 STM32 选项字节（读取 / 修改）")
p("构建页「探针 / 目标」面板标题栏右侧的「选项字节…」打开选项字节对话框：用当前探针和 OpenOCD 配置读取 / 修改目标芯片的"
  "选项字节；按当前 target 配置自动识别 STM32G0 / G4 / H7（其它系列会提示暂不支持）。")
bullets([
    "「读取当前值」在一次 OpenOCD 会话里读取该系列的全部选项寄存器（兼容带 \"Option Register: <地址> = 值\" 前缀"
    "与 xPack 0.12.0-7 仅输出裸 0x... 两种格式），并解析 device idcode / RDP / flash size / flash mode 显示；"
    "上方「常用选项」把 FLASH_OPTR（G0/G4）或 FLASH_OPTSR / FLASH_OPTSR2（H7）解码成读保护 RDP、BOR、"
    "IWDG/WWDG、复位行为、BOOT、安全位等字段，下方「全部选项寄存器」列出 WRP/PCROP/SEC/PRAR/SCAR/WPSN/BOOT 等寄存器，"
    "可直接编辑 32 位原始 hex；G4 单 Bank 型号（如 G431）自动隐藏不存在的 Bank2 寄存器；",
    "「写入选项字节…」先弹出确认框列出每个变化的寄存器旧值→新值；后端重读当前值，与读取时不一致会拒绝并要求重读；"
    "写入前自动把当前全部寄存器备份到 %LOCALAPPDATA%\\botyard-build-gui\\backups\\option-bytes\\<产品>-<preset>-<时间>.json；",
    "默认勾选「写入后立即加载并复位」：G0/G4 用 option_load（OBL_LAUNCH），H7 用 reset run；"
    "部分 RDP 变更需断电再上电（POR）才完全生效；取消勾选则只写不加载。写入成功后自动重新读取并显示回读值；",
    "安全限制：RDP Level 2（0xCC）不可逆、RDP Level 1 降到 Level 0 会触发全片擦除，二者都需要额外确认；"
    "目标已在 Level 2 时拒绝写入；只改 write_mask 允许的字段位，保留只读/保留位；写操作与编译/烧录互斥（busy）。",
    "写选项字节前请确认芯片型号、探针与供电正常；误改 RDP/WRP/PCROP/SECURITY 可能导致调试口不可用或需要全片擦除。",
])
p("CMSIS-DAP 生成的 OpenOCD 配置会自动加 cmsis-dap backend hid（当前 DAPLink 在 Windows 下 bulk 接口不可用）；"
  "如仍报 cannot read IDR，请检查目标板供电、SWD 接线与复位脚。")

h(3, "4.3 产物管理（bin / hex）")
p("构建页左下「管理产物…」打开产物管理模态框：可按范围与目录浏览器扫描产物，收集 "
  "`*/build/**/bin/*.bin|hex`，按产品分树，列出名称 / 大小 / 修改时间 / 变体 / 档位；"
  "支持排序与多选（复选框 + Ctrl/Shift），「打开所在目录」跳到实际 bin 目录。")
bullets([
    "「查看」预览 hex/bin 内容（bin 为十六进制 dump，前 64 KB，超出截断）；双击或「打开」用系统默认程序打开；",
    "复制 / 剪切 / 粘贴（冲突时选「覆盖 / 自动改名 / 取消」）、「粘贴到…」、「导出到…」、删除、重命名（F2）、复制路径；",
    "剪贴板保存在服务端会话，切换页面后仍可粘贴；「系统复制 / 系统粘贴」调用 Windows 文件剪贴板（非 Windows 提示不可用）；",
    "「添加文件…」通过文件浏览器多选把文件加入剪贴板，再粘贴到目标目录；",
    "过滤：默认只看 .bin；顶部「类型」可切 bin / hex / 全部；可勾选显示 metadata、包含非 bin 目录。",
])
image("ui-artifacts.png", "产物管理窗口")

h(3, "4.4 编译后自动投递 Release 产物（firmware_packet）")
p("构建页「构建目标」下方「产物投递」小框默认勾选「编译后自动投递 Release」：本工具发起的编译成功（返回码 0）后，"
  "把 Release 档产物自动复制到 ..\\firmware_packet（相对工具目录，即 E:\\Botyard-hand\\firmware_packet）的 S1 / S2 目录。"
  "同一处显示当前根目录，可直接输入相对工具目录的路径或绝对路径（回车/失焦生效），`更改…` 选文件夹后同盘会自动存成相对路径，"
  "`默认` 恢复 ..\\firmware_packet；开关与路径记在 .gui-state.json 的 firmware_packet 项"
  "（root 为空表示默认路径）。命令行的 --smoke 也遵循同一设置。"
  "打包后的 exe 放在仓库 release/<product>-<version>-win-x64/ 时，默认投递根目录会自动按仓库根解析"
  "（仍指向仓库上一级的 firmware_packet）；安装版默认相对 exe 所在目录，可在界面改成绝对路径。")
bullets([
    "哪些编译投：team-dev 的 Release 档、all（全部变体 Release）、boot 的单档、VS Code 页生成的 "
    "<variant>-release-<O>；不投 -debug / <variant>-debug-<O> / host-tests。",
    "投哪些文件：只收该 preset 构建目录 bin/ 下的 app-*.bin 和 boot-*.bin，跳过 .metadata.bin、"
    ".hex、.elf、.map、merged-*.bin；每个产物家族（去掉末尾 -v<版本>）只取 bin/ 里最新的一份，历史版本不带过去。",
    "目录映射：文件名含 s1 → S1，含 s2 → S2；common 系列（app- / boot-drive-common-*）同时进 S1 和 S2，"
    "但 drive-common-rope_dual（app / boot）只进 S1（S2 没有 dual 产品）；"
    "匹配不到 S1/S2 的（如 d22 产物）跳过并在日志说明。根目录以及缺少的 S1 / S2 按需自动创建。",
    "文件名与覆盖：保持原名（版本号已在名字里），唯一固定别名 app-drive-pushrod-* → "
    "app-drive-common-pushrod-*；目标同名文件内容相同就跳过（日志记「已是最新」，不刷新修改时间），"
    "内容不同才覆盖；若新版本号比目标目录里同家族旧文件高，新版本就绪后自动删除那些低版本文件"
    "（更高版本和其他文件名不动，删除失败只记警告）。",
    "日志与失败：每次投递逐条写日志，不弹窗；失败（目录建不了、文件被占用等）只记警告，不影响编译成功；"
    "增量编译未重新链接也会同步。只对之后的编译生效，不回填现有产物。",
])

h(2, "5. 环境页：工具链自检与自动安装")
p("环境页按 toolchain.lock.json 逐项显示期望版本、实际版本、绝对路径和状态。工具链版本被锁死，"
  "不依赖 PATH（本机 PATH 上的 cmake 往往版本不对）。")
bullets([
    "缺失项会标红；「安装/修复工具链」可手动重跑安装（启动时已自动尝试一次）。状态栏进度条会显示安装百分比（下载/校验/解压/验证），不再只有“正在安装工具链”文字。",
    "大文件下载默认 4 个连接分段（HTTP Range，环境变量 BOTYARD_DOWNLOAD_THREADS 可改 1–8），断线自动重试，并显示实时速度；镜像用 BOTYARD_TOOLCHAIN_MIRROR（前缀或 {url} 模板），下载后仍校验 SHA256。",
    "安装过程：下载 → SHA256 校验 → 解压 → 执行 --version 校验版本；任一步失败都会在日志说明原因。",
    "离线安装：设置 BOTYARD_TOOLCHAIN_ARCHIVE 指向压缩包目录。",
    "安装完成后自动同步各产品的 .vscode/settings.json；之后打开 VS Code 页或生成配置时也会自动补写，VS Code 的构建与调试立即可用。",
])
image("ui-env.png", "环境页")

h(3, "5.1 同步 botyard-skills")
p("环境页右上角有「同步 botyard-skills」按钮；启动时也会自动检查更新并在有更新时自动执行。")
bullets([
    "扫描工作区附近的 botyard-skills（含 skills/active/keil-to-cmake/scripts/sync-project.py）；旧名 team-dev-config 只提示不使用；",
    "git pull --ff-only（仓库脏或失败就跳过更新，用本地内容继续）；",
    "锁表同步到工具目录 tools/setup/toolchain.lock.json，旧锁备份到 %LOCALAPPDATA%\\botyard-build-gui\\backups\\skills；",
    "对每个有 team-dev.json 的产品执行 sync-project.py 和 sync-agent-rules.py；sync-project.py 默认不加 --adopt；",
    "本地修改/未托管冲突自动解决：先把本地改过的托管文件备份到 %LOCALAPPDATA%\\botyard-build-gui\\backups\\skills\\<产品>-<时间戳>\\，再 --adopt 采用 botyard-skills 新模板，然后把本地定制合并回来（tasks 按 label 合并、launch 按 request+executable 匹配并保留名称/liveWatch/ST-Link 等配置、CMakePresets 保留本地额外 preset、cfg/脚本等非 JSON 本地版本原样保留）；未被本地修改的过期模板文件才直接更新；",
    "日志写明检测到的本地修改文件、备份目录与合并保留的文件，汇总显示产品 ok/total 与「合并保留本地修改 N 个（已备份）」；备份或合并失败时按失败记录，不静默丢弃本地修改；手工 JSONC 注释在合并后规范化为标准 JSON，原件在备份目录；",
    "执行 scripts/install-skills.py install 更新用户 agent 目录中的 skills 链接；",
    "刷新环境页，并按新锁表补装缺失组件（例如 host-gcc）；",
    "运行这些脚本需要 PATH 里有 Python 3；没有 Python 时只更新锁表并报错提示。",
])

h(2, "6. VS Code 页签：生成档位与优化等级配置")
p("这个页签解决「想用不同档位/优化等级调试」的问题。表格每个变体一行，可设置档位（Debug / Release，"
  "也可手输自定义档位）和优化等级（-O0/-O1/-O2/-O3/-Og/-Os/-Ofast，也可手输）、LTO、printf 浮点、"
  "是否额外生成 attach 配置。所有工程恒定带 -g3，任何优化等级都有调试符号。")
p("点「预览」查看将要写入的三个文件，点「生成到工程」后：")
bullets([
    "在 CMakePresets.json 追加 <variant>-<档位>-<tag> 预设（Debug 档即 <variant>-debug-<tag>，"
    "继承 base、独立构建目录），并追加 buildPreset；",
    "在 .vscode/tasks.json 追加 configure/build 任务；",
    "在 .vscode/launch.json 追加「烧写并调试」和可选的「连接现有固件」配置；没有优化变量的工程复用现有 preset，也会生成 configure/build 任务；",
    "写前把原文件备份到 %LOCALAPPDATA%\\botyard-build-gui\\backups\\<产品>\\，生成记录记在 .gui-state.json。",
])
p("注意：这三个文件由 team-dev-config 生成，重跑 sync-project.py 会覆盖本次修改；重复生成是幂等的，"
  "只替换本工具生成过的条目。「恢复备份」回到第一次生成之前的状态；「清理本工具生成项」只删除本工具加进去的条目；"
  "「复制 launch.json」把当前预览内容复制到剪贴板。")
p("如果 VS Code 打开的是整个仓库（例如 Botyard-hand4，而产品只是它的子目录），VS Code 只读外层工作区的 .vscode。"
  "工具在生成时还会把任务 / 调试配置镜像到外层工作区：名字加「<产品id> · 」前缀、${workspaceFolder} 改写成 "
  "${workspaceFolder}/<产品目录>、任务的 cwd 指向产品目录、外层 settings.json 补齐 cmake / 工具链 / cortex-debug 路径；"
  "重新生成先删旧镜像，恢复备份 / 清理生成项时也会从外层移除。已经打开的外层 VS Code 没刷新时，执行一次 "
  "「开发人员: 重新加载窗口」或重新打开文件夹即可在运行和调试图标里看到配置。")
image("ui-vscode.png", "VS Code 页签")

h(2, "7. CMake 页签：读改配置、注入 include 与宏、缓存变量")
p("左侧是产品文件树（懒加载，跳过 .git / build / __pycache__），双击打开文件；右侧三个子页签。")
image("ui-cmake.png", "CMake 页签")

h(3, "7.1 编辑")
bullets([
    "行号、CMake 语法高亮、Ctrl+F 查找、F3 下一个、替换 / 全部替换、Ctrl+S 保存。",
    "打开时保持原文件编码（UTF-8/BOM）与换行（CRLF/LF）；保存前自动备份到缓存目录。",
    "文件在外部被改过（mtime/size 变化）时，保存会先询问「覆盖 / 放弃」。",
    "可编辑白名单：CMakeLists.txt、cmake/**/*.cmake、CMakePresets.json、CMakeUserPresets.json、"
    "tools/debug/*.cfg；其他文件只读，生成的 cmake/botyard-gui.cmake 也只读。",
    "保存 CMakePresets.json 会提示「sync 会覆盖」；「保存并配置」保存后跑一次当前 preset 的 configure。",
])

h(3, "7.2 注入配置（类似 Keil 的 Folder Setup）")
p("不需要手写 CMake：在 GUI 里选目录和宏，工具把它们生成到 cmake/botyard-gui.cmake，并在 CMakeLists.txt"
  "第一个 add_executable / add_subdirectory 之前插入一行 include（带 # [botyard-gui] 标记）。")
bullets([
    "「添加目录…」把 include 目录加入列表：工程内写相对路径，工程外写绝对路径并校验存在。",
    "「添加文件…」选单个/多个文件，取它所在的目录作为 include 路径（文件本身不单独生成语句）。",
    "重复检测按目录覆盖关系：和已添加项相同、已在已添加目录下、或新目录包含已添加项，都会判为重复并跳过。",
    "「添加定义…」添加宏，格式 NAME 或 NAME=VALUE；带空格的值需要加引号。",
    "支持上移 / 下移 / 删除，顺序即写入顺序；配置按产品保存在 .gui-state.json。",
    "「预览」查看生成结果；「生成」写文件并插 hook；「生成并配置」再跑一次 configure；"
    "「移除工具配置」删除生成文件并移除 hook。",
    "只追加，不改工程原有的 include / 宏；生成文件重跑会覆盖，不要手改它。",
])

h(3, "7.3 缓存变量（cmake-gui 风格）")
p("读取当前构建目标（构建页选中的 preset）的 CMakeCache.txt，以表格展示变量、类型、值、说明。")
bullets([
    "默认隐藏 INTERNAL 类型和以 CMAKE_ / _ 开头的内部变量；勾选「显示内部/CMAKE_ 变量」可全部显示。",
    "双击编辑：BOOL 用下拉（ON/OFF），PATH/STRING 用输入框。",
    "「应用并配置」用 cmake -S <根> -B <构建目录> -D<变量>=<值> 重新配置，保留其余缓存。",
    "preset 里定义的变量（如 BOTYARD_VARIANT、BOTYARD_OPTIMIZATION）下一次 cmake --preset 会被覆盖；"
    "想长期生效请改 preset（VS Code 页签）。",
    "构建目录里还没有 CMakeCache.txt 时，先点「编译」或「仅配置」再回来读取。",
])

h(2, "8. 调试流程")
p("GUI 不再起 GDB 控制台——没有源码窗口的单步没有意义，调试交给 VS Code 的 cortex-debug。")
numbered([
    "在构建页选好产品和构建目标，点「调试」（「编译+烧录+调试」按钮已移除，快捷键仍保留）。",
    "工具检查当前目标是否有 ELF（没有会提示先编译），然后往产品的 .vscode/launch.json 写一条"
    "「[Botyard] <变体> — 烧写并调试」配置：指向当前 preset 的 ELF 和 OpenOCD cfg，runToEntryPoint=main，"
    "不挂 preLaunchTask（编译/烧录由 GUI 负责）。首次写入前会备份 launch.json。",
    "工具用 code 打开产品目录。VS Code 需要 cortex-debug 扩展，并且 .vscode/settings.json 里有"
    "cortex-debug.openocdPath / gdbPath（工具链装好后会自动补写）。",
    "在 VS Code 里按 F5（或 Ctrl+Shift+D 选择该配置）进入源码调试：断点、变量、调用栈、寄存器都在 VS Code 里。",
])
p("如果 3333 端口被残留的 OpenOCD 占用，日志会警告，先关掉它再按 F5。")

h(2, "9. 产品管理（products.json）")
p("products.json 是产品清单，位于工具目录，和 exe 同级（当前登记 9 个产品：主控 / 手掌 / 手指 / 驱动 / 引导等）。"
  "构建页左下「管理产品…」可以图形化编辑：")
bullets([
    "「添加未登记工程…」列出扫描到的 CMake 工程（工具附近递归 4 层），可多选添加；"
    "kind 自动推断，id 冲突自动加后缀。",
    "「扫描目录…」指定任意目录（最多 8 层）找工程，再挑要登记的；products.json 路径失效时"
    "按目录名自动重定位，工具换目录/换盘也能找到。",
    "「编辑…」修改 id、显示名、路径、类型、说明、优化变量；路径支持相对（相对本文件）或绝对，保存前校验目录存在。",
    "「删除」只从清单移除，不动工程目录；「打开 products.json」用 VS Code 打开原文件。",
    "保存是原子写，保留 _comment 和未在界面暴露的字段（如 bootloader 需要的 debug / targetRules）。",
])
p("手工编辑也可以。每条记录的关键字段：id、displayName、path、kind（team-dev / presets-only）、note、"
  "optimizationVariable，以及可选的 debug 覆盖（interface / target / speedKHz / targetRules / configFile）。")
image("ui-products.png", "管理产品（products.json）")

h(3, "9.1 Git 与工作树")
p("产品面板底部有「添加工程…」「工作树…」；在产品表格里右键产品弹出 git 菜单：")
bullets([
    "切换分支…：本地分支 + 远端跟踪分支（选远端用 git switch --track）；工作区有未提交修改时先问是否 stash -u 再切；",
    "获取（fetch）：git fetch --all --prune；",
    "拉取…：仅快进（默认）/ 合并 / 变基；脏工作区直接拦下；",
    "提交…：列出改动文件（默认全选），填提交信息，执行 reset → add 勾选项 → commit；",
    "查看历史…：只读窗口显示 git log --graph --decorate --oneline --all -n 300；",
    "工作树管理…：列出 worktree（路径/分支/HEAD/损坏/登记状态），可新建（新分支或已有分支，默认路径 <仓库>-<分支> 并自动登记）、"
    "移除（默认不强删，失败后确认才 --force）、清理（prune）、修复（repair）、登记为产品；",
    "添加工程…：弹出多选目录窗口（按住 Ctrl 点选多个 / Shift 连选，或「添加当前目录」），已登记目录和失效工作树自动隐藏；可一次添加多个目录；任何目录都能登记；有 team-dev.json / CMakePresets.json 按对应类型登记，都没有记 git-only（当前无构建目标，切到有 CMake 的分支后自动出现）；",
    "不含 push；获取/拉取/提交在后台线程运行，输出写入日志区，完成后自动重扫。",
])
image("ui-git.png", "切换分支")

image("ui-add-projects.png", "多选添加工程目录")

h(2, "10. 命令行用法")
code("""
python web_main.py                # 启动本地 Web 服务并打开界面
python web_main.py --no-open      # 只启动服务并打印带 token 的地址
python web_main.py --dev          # 开发模式：静态资源禁缓存 + 监听 webui/ 变更
python web_main.py --list         # 列出产品和构建目标
python web_main.py --env          # 工具链解析结果 + 进程完整性 + 锁表路径
python web_main.py --env -p botyard-hand-ctrl-core
python web_main.py --smoke -p botyard-hand-ctrl-core -t ctrl-s2-core_h7-debug
python web_main.py --web-smoke    # 无界面冒烟：8 项检查（不写真实状态与 products.json）
""")
p("--smoke 不烧录、不动探针，只跑一次 configure + build，适合确认编译链路；--web-smoke 只验证本地 Web 服务"
  "（启动/静态页/token/SSE/heartbeat/shutdown 等）。打包后的 exe 是窗口程序，命令行模式建议用 Python 版；"
  "装好的 exe 从终端运行也能看到输出。")

h(2, "11. 打包 exe 与分发")
p("打包命令：pwsh -File .\\build_exe_web.ps1（默认读取 buildgui/__init__.py 的 __version__，可用 --version 指定版本）。"
  "脚本会先跑 tools/check_ui.py 与预览数据包同步检查，再用 PyInstaller 把 web_main.py + webui/ + "
  "tools/setup/toolchain.lock.json 打成单文件 exe，并生成 Inno Setup 安装包和 zip 软件包，统一输出到 "
  "release/X-build-tool-<版本>-win-x64/。")
p("因为工作区目录带 Low 完整性标签，脚本会先把产物复制到上级 Medium 中转目录换标签，再同卷 Move 到 release/"
  "（保留 Medium 标签），并检查最终产物不得带 Low 标签。首次打包若机器上没有 Inno Setup，会自动下载官方 6.7.3 "
  "按当前用户装到 %LOCALAPPDATA%\\botyard-build-tools\\innosetup-6.7.3。")
bullets([
    "发布产物：X-build-tool-<版本>-win-x64.exe（单文件 exe，与 products.json 同目录直接运行）、"
    "X-build-tool-<版本>-win-x64-Setup.exe（安装包）、X-build-tool-<版本>-win-x64.zip（免安装软件包）；"
    "同目录附带 products.json、README.md、release-notes.md、SHA256SUMS、manifest.json。",
    "安装包默认按当前用户安装到 %LOCALAPPDATA%\\Programs\\X-build-tool，不弹 UAC；覆盖安装保留已有 products.json。",
    "不要手工复制覆盖 release 里的 exe（会被降权成 Low）；改代码后重新运行 build_exe_web.ps1。",
    "排查命令：X-build-tool.exe --env（或 python web_main.py --env）会打印「进程完整性」，Medium 正常。",
])

h(2, "12. 文件与数据位置")
table(["位置", "内容"], [
    ["<工具目录>\\.gui-state.json", "上次选择、探针设置、注入配置、生成记录、产物投递开关与路径、最后页签等"],
    ["%LOCALAPPDATA%\\Programs\\X-build-tool\\", "安装包默认安装目录（不含 product 数据时也放 products.json）"],
    ["%LOCALAPPDATA%\\botyard-build-gui\\backups\\", "文件备份（生成的配置、settings、CMakeLists 等）"],
    ["%LOCALAPPDATA%\\botyard-build-gui\\logs\\", "运行日志"],
    ["%LOCALAPPDATA%\\botyard-build-gui\\openocd\\", "临时 OpenOCD 配置（工程没有自带 cfg 时）"],
    ["%USERPROFILE%\\.botyard\\toolchains\\", "工具链（cmake / ninja / gcc / openocd）"],
])
p("产品工程默认只读；只有三类操作会写入，且都会先备份：VS Code 页签生成配置、调试时写 launch 配置、"
  "工具链装好后补写 .vscode/settings.json；CMake 页签编辑文件也会先备份。")

h(2, "13. 常见问题（FAQ）")
table(["现象", "原因与处理"], [
    ["首次运行报「已保护你的电脑」", "exe 未签名，点「更多信息 → 仍要运行」；杀软误报可加排除目录"],
    ["浏览器提示缺少访问令牌 / 未连接后端", "请从 X-build-tool.exe 或 python web_main.py 启动，并打开其打印的带 token 地址；不要直接打开 index.html"],
    ["启动报 Could not create temporary directory", "exe 被放在带 Low 标签的工程目录里；用 build_exe_web.ps1 重新生成，或从 zip 解压到普通目录"],
    ["编译报 Permission denied", "同上，exe 被降权；用 --env 确认进程完整性应为 Medium"],
    ["找不到 cmake / 编译失败", "环境页看工具链；缺失会自动安装，也可点「安装/修复工具链」或设 BOTYARD_TOOLCHAIN_ARCHIVE 离线安装"],
    ["VS Code 里 F5 报找不到 OpenOCD/GDB", "检查 .vscode/settings.json 的 cortex-debug 路径；重跑「安装/修复工具链」会自动补写"],
    ["F5 没反应 / 调试静默", "VS Code 要先选调试配置；工具只负责写配置并打开目录，最后一步需按 F5"],
    ["3333 端口被占用", "有残留 OpenOCD；关掉占用进程再调试"],
    ["改了配置下次 sync 后没了", "CMakePresets.json / launch.json / tasks.json 是 team-dev 托管文件，sync 会覆盖；"
     "自定义项建议用 CMakeUserPresets 或重新生成"],
    ["palm 选 -O2 后运行异常", "工程注释写明 -O2 有风险，palm 默认 -O0；界面会标黄提示，但不强制拦截"],
    ["bootloader / 无优化变量的工程", "presets-only 工程没有优化变量，优化等级不可编辑；VS Code 页签按现有 preset 生成 configure/build task + launch（不新增 preset）"],
])

h(2, "14. 已知限制")
bullets([
    "不内嵌调试器：调试依赖 VS Code 的 cortex-debug。",
    "不覆盖 Keil 工程（bdc / bldc / hand4-bootloader / d22 旧 Keil 工程不在范围内）。",
    "单文件 exe / 免安装 zip / 安装包均已提供；工具链约 1.5 GB，首次使用仍需联网或离线归档；安装包仅支持 Windows x64。",
    "CMake 缓存表只做变量读写与重新配置，不解析 CMake 语法、不做补全。",
    "CMakePresets.json 的修改会被 sync-project.py 覆盖，这是 team-dev 的设计约束。",
])

h(2, "附录 A：快捷键")
table(["快捷键", "作用"], [
    ["Ctrl+S", "保存当前文件"],
    ["Ctrl+F", "打开查找栏"],
    ["F3", "查找下一个"],
    ["Esc", "关闭查找栏"],
])
p("查找栏内还支持「上一个」「替换」「全部替换」。")
p("界面操作快捷键：构建页右侧「配置快捷键」（调试提示下方）打开设置窗口，可给「仅配置 / 编译 / 烧录 / 调试 / 编译+烧录 / "
  "编译+烧录+调试 / 测试连接 / 停止」分别绑定按键。只接受 F1–F12 或带 Ctrl/Alt 的组合键；F2/F3 与编辑器常用 "
  "Ctrl 键（S/C/X/V/F/A/Z/Y）保留。快捷键保存在 .gui-state.json；焦点在输入框时 Ctrl 组合键不会触发（F 键全局可用），"
  "弹窗打开时不触发。")
image("ui-shortcuts.png", "快捷键设置")

h(2, "附录 B：可编辑文件白名单")
code("""
CMakeLists.txt
cmake/**/*.cmake          （cmake/botyard-gui.cmake 除外，它是生成物）
CMakePresets.json
CMakeUserPresets.json
tools/debug/*.cfg
""")

h(2, "附录 C：目录结构")
code("""
X-build-tool/
├─ web_main.py           入口（本地 Web 服务 / --list / --env / --smoke / --web-smoke）
├─ build_exe_web.ps1     打包：单文件 exe + 安装包 + 免安装软件包
├─ products.json         产品清单
├─ README.md
├─ tools/
│  ├─ setup/             工具链锁表
│  └─ installer/         Inno Setup 安装包脚本与中文语言文件
├─ buildgui/
│  ├─ model.py           产品 / 预设 / 产物
│  ├─ toolchain.py       锁表解析与版本校验
│  ├─ toolchain_install.py 自动下载安装工具链
│  ├─ commands.py        cmake / openocd / gdb 命令
│  ├─ runner.py          进程执行、取消、开控制台
│  ├─ ops.py             编译 / 烧录 / 调试编排
│  ├─ firmware_packet.py 编译后投递 Release 产物到 firmware_packet
│  ├─ vscode_gen.py      launch / tasks / preset 生成
│  ├─ vscode_settings.py VS Code 工具路径同步
│  ├─ cmake_config.py    注入配置生成与 hook
│  ├─ cmake_cache.py     CMakeCache 解析
│  ├─ web_server.py      本地 HTTP/SSE 服务与安全层
│  ├─ web_session.py     Web 会话、状态与业务端点
│  └─ controller.py      Web 控制层（不 import tkinter）
├─ webui/                HTML/Web 前端（页面、样式、JS、文案、配置、预览）
├─ docs/                 用户手册与截图
├─ tests/                unittest
└─ release/              打包产物（本地生成，不入库）
""")

# ------------------------------------------------------------------ Markdown


def render_markdown() -> str:
    lines: list[str] = []
    for block in BLOCKS:
        kind = block[0]
        if kind == "h":
            lines.append("#" * block[1] + " " + block[2])
            lines.append("")
        elif kind == "p":
            lines.append(block[1])
            lines.append("")
        elif kind == "bullets":
            lines.extend(f"- {item}" for item in block[1])
            lines.append("")
        elif kind == "numbered":
            lines.extend(f"{index}. {item}" for index, item in enumerate(block[1], start=1))
            lines.append("")
        elif kind == "table":
            headers, rows = block[1], block[2]
            lines.append("| " + " | ".join(headers) + " |")
            lines.append("|" + "---|" * len(headers))
            for row in rows:
                lines.append("| " + " | ".join(row) + " |")
            lines.append("")
        elif kind == "code":
            lines.append("```")
            lines.append(block[1])
            lines.append("```")
            lines.append("")
        elif kind == "image":
            path, caption = block[1], block[2]
            lines.append(f"![{caption}]({path.name})")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# ------------------------------------------------------------------ Word

def set_east_asia(run, font: str = FONT) -> None:
    run.font.name = font
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), font)


def shade_paragraph(paragraph, color: str = "F2F2F2") -> None:
    ppr = paragraph._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), color)
    ppr.append(shd)


def add_code_block(doc: Document, text: str) -> None:
    for line in text.splitlines() or [""]:
        paragraph = doc.add_paragraph()
        paragraph.paragraph_format.space_after = Pt(0)
        paragraph.paragraph_format.left_indent = Cm(0.4)
        shade_paragraph(paragraph)
        run = paragraph.add_run(line if line else " ")
        run.font.name = MONO
        run.font.size = Pt(9)
        set_east_asia(run, MONO)


def add_table_block(doc: Document, headers: list[str], rows: list[list[str]]) -> None:
    table_obj = doc.add_table(rows=1, cols=len(headers))
    table_obj.style = "Table Grid"
    table_obj.alignment = WD_TABLE_ALIGNMENT.CENTER
    header_cells = table_obj.rows[0].cells
    for index, header in enumerate(headers):
        cell = header_cells[index]
        cell.text = ""
        run = cell.paragraphs[0].add_run(header)
        run.bold = True
        run.font.size = Pt(9.5)
        set_east_asia(run)
    for row in rows:
        cells = table_obj.add_row().cells
        for index, value in enumerate(row):
            cells[index].text = ""
            run = cells[index].paragraphs[0].add_run(value)
            run.font.size = Pt(9.5)
            set_east_asia(run)
    doc.add_paragraph()


def render_docx() -> None:
    doc = Document()
    sections = doc.sections
    for section in sections:
        section.left_margin = Cm(2.2)
        section.right_margin = Cm(2.2)
        section.top_margin = Cm(2.0)
        section.bottom_margin = Cm(2.0)

    normal = doc.styles["Normal"]
    normal.font.name = FONT
    normal.font.size = Pt(10.5)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)

    for style_name, size in (("Heading 1", 16), ("Heading 2", 13.5), ("Heading 3", 11.5)):
        style = doc.styles[style_name]
        style.font.size = Pt(size)
        style.font.name = FONT
        style.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)

    for block in BLOCKS:
        kind = block[0]
        if kind == "h":
            level, text = block[1], block[2]
            heading = doc.add_heading(level=level)
            run = heading.add_run(text)
            set_east_asia(run)
        elif kind == "p":
            paragraph = doc.add_paragraph()
            paragraph.paragraph_format.first_line_indent = Cm(0)
            paragraph.paragraph_format.space_after = Pt(4)
            run = paragraph.add_run(block[1])
            set_east_asia(run)
        elif kind == "bullets":
            for item in block[1]:
                paragraph = doc.add_paragraph(style="List Bullet")
                run = paragraph.add_run(item)
                set_east_asia(run)
        elif kind == "numbered":
            for index, item in enumerate(block[1], start=1):
                paragraph = doc.add_paragraph()
                paragraph.paragraph_format.left_indent = Cm(0.9)
                paragraph.paragraph_format.first_line_indent = Cm(-0.45)
                paragraph.paragraph_format.space_after = Pt(2)
                run = paragraph.add_run(f"{index}. {item}")
                set_east_asia(run)
        elif kind == "table":
            add_table_block(doc, block[1], block[2])
        elif kind == "code":
            add_code_block(doc, block[1])
            doc.add_paragraph()
        elif kind == "image":
            path, caption = block[1], block[2]
            if path.is_file():
                doc.add_picture(str(path), width=Cm(15.2))
                doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
                cap = doc.add_paragraph()
                cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
                run = cap.add_run(caption)
                run.italic = True
                run.font.size = Pt(9)
                set_east_asia(run)

    footer = doc.sections[0].footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = footer.add_run("X-build-tool 用户手册")
    run.font.size = Pt(8)
    run.font.color.rgb = RGBColor(0x88, 0x88, 0x88)
    set_east_asia(run)

    DOCX_PATH.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(DOCX_PATH))


def main() -> None:
    DOCS.mkdir(parents=True, exist_ok=True)
    MD_PATH.write_text(render_markdown(), encoding="utf-8")
    render_docx()
    print(f"已生成：{MD_PATH}")
    print(f"已生成：{DOCX_PATH}")


if __name__ == "__main__":
    main()

















