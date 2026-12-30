; X-build-tool（HTML/Web 版）Inno Setup 安装脚本。
; 由仓库根目录的 build_exe_web.ps1 调用，命令行传入：
;   /DProductName=<名称>          产品名（默认 X-build-tool，用于 exe 名/安装目录/快捷方式/卸载项）
;   /DMyAppVersion=<SemVer>       版本号（如 1.0.0）
;   /DVersionQuad=<x.y.z.0>       Windows 版本资源的四段数字版本
;   /DSourceDir=<目录>            打包暂存目录（X-build-tool.exe、products.json、README.md、
;                                 tools/setup/toolchain.lock.json 等）
;   /DOutputDir=<目录>            安装包输出目录（build_exe_web.ps1 传入 Medium 标签中转目录，
;                                 同卷 Move 到 release/ 后仍保留 Medium 标签，避免 Low 标签降权）
;   /DOutputBaseFilename=<名称>   输出安装包文件名（不含 .exe）
;   /DChineseIsl=<路径>           简体中文语言文件（随仓库 tools/installer/ 一起维护，离线可用）
;   /DIconFile=<路径>             安装包/卸载项图标（webui/assets/app-icon.ico，由 tools/make_icon.py 生成）
;
; 设计要点：
; - PrivilegesRequired=lowest：按当前用户安装（默认 %LOCALAPPDATA%\Programs\X-build-tool），
;   不弹 UAC。工具运行时需要写 exe 同级的 .gui-state.json 与 tools/setup（技能同步会更新
;   工具链锁表），因此不能默认装到需要管理员权限的 Program Files。
; - products.json 使用 onlyifdoesntexist：升级/覆盖安装时保留用户已有产品清单，不覆盖用户配置。
; - 卸载时删除安装器写入的文件、快捷方式与卸载项，并清理运行期生成的 .gui-state.json 与
;   tools/ 目录；%LOCALAPPDATA%\botyard-build-gui 下的缓存/日志保留，便于排查问题。

#ifndef ProductName
  #define ProductName "X-build-tool"
#endif
#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif
#ifndef VersionQuad
  #define VersionQuad "0.0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "."
#endif
#ifndef OutputDir
  #define OutputDir "."
#endif
#ifndef OutputBaseFilename
  #define OutputBaseFilename "X-build-tool-Setup"
#endif
#ifndef ChineseIsl
  #define ChineseIsl "ChineseSimplified.isl"
#endif
#ifndef IconFile
  #define IconFile "app-icon.ico"
#endif

[Setup]
; 固定 AppId：同一 GUID 保证升级时识别为同一软件（卸载/重新安装会复用同一注册项）。
AppId={{8F3A5C2E-6B1D-4E7A-9C4F-2D8B7A1E6C93}
AppName={#ProductName}
AppVersion={#MyAppVersion}
AppVerName={#ProductName} {#MyAppVersion}
AppPublisher=Botyard
AppPublisherURL=https://github.com/zh-LuoXuan/X-build-tool
AppSupportURL=https://github.com/zh-LuoXuan/X-build-tool
AppUpdatesURL=https://github.com/zh-LuoXuan/X-build-tool
DefaultDirName={autopf}\{#ProductName}
DefaultGroupName={#ProductName}
DisableProgramGroupPage=yes
AllowNoIcons=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename={#OutputBaseFilename}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
UninstallDisplayName={#ProductName}
UninstallDisplayIcon={app}\{#ProductName}.exe
; 安装包自身/卸载程序的图标（应用本体与快捷方式图标来自 exe 的 --icon）
SetupIconFile={#IconFile}
VersionInfoVersion={#VersionQuad}
VersionInfoProductVersion={#MyAppVersion}
VersionInfoTextVersion={#MyAppVersion}
VersionInfoProductName={#ProductName}
VersionInfoDescription={#ProductName}（HTML/Web 版）安装程序
VersionInfoCompany=Botyard

[Languages]
; 中文语言文件随仓库维护，Inno 6 的 UTF-8 BOM 编码可正确显示简体中文。
Name: "chinesesimplified"; MessagesFile: "{#ChineseIsl}"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
; 程序本体：单文件 exe 内已嵌入 webui/ 与 tools/setup/toolchain.lock.json。
Source: "{#SourceDir}\{#ProductName}.exe"; DestDir: "{app}"; Flags: ignoreversion
; 产品清单：首次安装写入默认清单；覆盖安装时保留用户已编辑的 products.json。
Source: "{#SourceDir}\products.json"; DestDir: "{app}"; Flags: ignoreversion onlyifdoesntexist
; 使用说明与工具链锁表（锁表也可被 botyard-skills 同步更新；exe 内还内嵌一份兜底）。
Source: "{#SourceDir}\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\tools\setup\toolchain.lock.json"; DestDir: "{app}\tools\setup"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#ProductName}\{#ProductName}"; Filename: "{app}\{#ProductName}.exe"; WorkingDir: "{app}"; Comment: "编译 / 烧录 / 调试（Web 版）"
Name: "{autoprograms}\{#ProductName}\卸载 {#ProductName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#ProductName}"; Filename: "{app}\{#ProductName}.exe"; WorkingDir: "{app}"; Tasks: desktopicon; Comment: "编译 / 烧录 / 调试（Web 版）"

[Run]
Filename: "{app}\{#ProductName}.exe"; Description: "{cm:LaunchProgram,{#ProductName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 运行期生成的界面状态与 skill 同步写入的锁表目录不属于 [Files] 清单，卸载时显式清理。
Type: files; Name: "{app}\.gui-state.json"
Type: filesandordirs; Name: "{app}\tools"
