/* ==========================================================================
   build-gui 离线预览 mock 数据（webui/js/mock.js）
   --------------------------------------------------------------------------
   用途：
     - 为 preview.html（以及 Phase 1 的 index.html 静态骨架）提供中性示例数据：
       产品/构建目标/日志/环境/VS Code/CMake/产物/合并/Git/快捷键等；
     - 支持 ?scenario=default|empty|error 三个场景切换（见底部 scenarios 对象）；
     - 所有仓库路径、分支、提交号均为虚构示例，不指向任何真实仓库；
     - 本文件允许中文只出现在 mock 日志文本与注释中；UI 文案一律走 labels 键；
     - 经典脚本，不发起任何网络请求 / fetch / localStorage。
   ========================================================================== */
(function (global) {
  'use strict';

  /* ------------------------------------------------------------------------
     默认场景（default）：一个含 5 个示例产品、完整控件数据的演示场景
     ------------------------------------------------------------------------ */
  var DEMO_PRODUCTS = [
    {
      id: 'sample-core',
      name: 'sample-core',
      branch: 'main @ 1a2b3c4',
      entries: [
        { variant: 'sample_ctrl_h7', profile: 'Release', preset: 'sample_ctrl_h7', recent_artifact: '2026-01-02 15:39' },
        { variant: 'sample_ctrl_h7', profile: 'Debug', preset: 'sample_ctrl_h7-debug', recent_artifact: '2026-01-02 13:43' },
        { variant: 'sample_ctrl_h7', profile: 'Release', preset: 'sample_ctrl_h7-release', recent_artifact: '2026-01-02 15:39' },
        { variant: 'sample_ctrl_h7', profile: 'Debug', preset: 'sample_ctrl_h7-debug', recent_artifact: '2026-01-02 13:43' },
        { variant: 'sample_aux_h7', profile: 'Release', preset: 'sample_aux_h7', recent_artifact: '2026-01-02 15:39' },
        { variant: 'sample_aux_h7', profile: 'Debug', preset: 'sample_aux_h7-debug', recent_artifact: '2026-01-02 13:43' },
        { variant: 'all', profile: 'all', preset: 'all', recent_artifact: '2026-01-02 15:40' }
      ],
      elfs: [
        { name: 'sample_ctrl_h7.elf (2026-01-02 15:39, 3.4 MB)', path: 'build/Debug/bin/sample_ctrl_h7.elf' },
        { name: 'sample_aux_h7.elf (2026-01-02 15:39, 2.1 MB)', path: 'build/Debug/bin/sample_aux_h7.elf' }
      ],
      probe: {
        interface: 'interface/cmsis-dap.cfg',
        transport: 'swd',
        target: 'target/sample_h7.cfg',
        speed: 1000,
        verify: true,
        erase: false
      }
    },
    {
      id: 'sample-sensor',
      name: 'sample-sensor',
      branch: 'feature-demo @ d4e5f60',
      entries: [
        { variant: 'sample_monitor', profile: 'Release', preset: 'sample_monitor', recent_artifact: '2026-01-02 14:20' },
        { variant: 'sample_monitor', profile: 'Debug', preset: 'sample_monitor-debug', recent_artifact: '2026-01-02 14:18' }
      ],
      elfs: [{ name: 'sample_monitor.elf (2026-01-02 14:18, 1.7 MB)', path: 'build/Debug/bin/sample_monitor.elf' }],
      probe: {
        interface: 'interface/cmsis-dap.cfg',
        transport: 'swd',
        target: 'target/sample_g4.cfg',
        speed: 1000,
        verify: true,
        erase: false
      }
    },
    {
      id: 'sample-driver',
      name: 'sample-driver',
      branch: 'main @ 9abc123',
      entries: [
        { variant: 'sample_actuator', profile: 'Release', preset: 'sample_actuator', recent_artifact: '2026-01-02 12:05' },
        { variant: 'sample_actuator', profile: 'Debug', preset: 'sample_actuator-debug', recent_artifact: '2026-01-02 12:01' }
      ],
      elfs: [{ name: 'sample_actuator.elf (2026-01-02 12:01, 1.2 MB)', path: 'build/Debug/bin/sample_actuator.elf' }],
      probe: {
        interface: 'interface/cmsis-dap.cfg',
        transport: 'swd',
        target: 'target/sample_g4.cfg',
        speed: 1000,
        verify: true,
        erase: false
      }
    },
    {
      id: 'sample-boot',
      name: 'sample-boot',
      branch: 'main @ 5f6a7b8',
      entries: [
        { variant: 'boot_main', profile: 'Release', preset: 'boot_main', recent_artifact: '2026-01-02 11:12' },
        { variant: 'boot_aux', profile: 'Release', preset: 'boot_aux', recent_artifact: '2026-01-02 11:10' },
        { variant: 'boot_all', profile: 'all', preset: 'boot_all', recent_artifact: '2026-01-02 11:08' }
      ],
      elfs: [{ name: 'boot_sample_main.elf (2026-01-02 11:12, 0.3 MB)', path: 'build/Release/bin/boot_sample_main.elf' }],
      probe: {
        interface: 'interface/cmsis-dap.cfg',
        transport: 'swd',
        target: 'target/sample_h7.cfg',
        speed: 1000,
        verify: true,
        erase: true
      }
    },
    {
      id: 'sample-gateway',
      name: 'sample-gateway',
      branch: 'main @ 2c3d4e5',
      entries: [
        { variant: 'sample_gateway', profile: 'Release', preset: 'sample_gateway', recent_artifact: '2026-01-02 10:30' }
      ],
      elfs: [{ name: 'sample_gateway.elf (2026-01-02 10:30, 0.9 MB)', path: 'build/Release/bin/sample_gateway.elf' }],
      probe: {
        interface: 'interface/cmsis-dap.cfg',
        transport: 'swd',
        target: 'target/sample_h7.cfg',
        speed: 1000,
        verify: true,
        erase: false
      }
    }
  ];

  function demoEnv(missingLast) {
    return {
      ready: !missingLast,
      tools: [
        { component: 'cmake', expected: '4.4.4', actual: 'cmake version 4.4.4', path: 'C:\\Tools\\demo\\cmake\\4.4.4\\bin\\cmake.exe', ok: true },
        { component: 'ninja', expected: '1.13.2', actual: '1.13.2', path: 'C:\\Tools\\demo\\ninja\\1.13.2\\ninja.exe', ok: true },
        { component: 'gcc', expected: '15.2.1-1.1', actual: 'arm-none-eabi-gcc (demo) 15.2.1', path: 'C:\\Tools\\demo\\arm-none-eabi-gcc\\15.2.1-1.1\\bin\\arm-none-eabi-gcc.exe', ok: true },
        { component: 'openocd', expected: '0.12.0-7', actual: 'Open On-Chip Debugger 0.12.0 (demo)', path: 'C:\\Tools\\demo\\openocd\\0.12.0-7\\bin\\openocd.exe', ok: true },
        { component: 'gdb', expected: '15.2.1-1.1', actual: 'GNU gdb (demo) 15.2.1', path: 'C:\\Tools\\demo\\arm-none-eabi-gcc\\15.2.1-1.1\\bin\\arm-none-eabi-gdb.exe', ok: true },
        {
          component: 'host-gcc',
          expected: '16.2.0-demo',
          actual: missingLast ? '' : 'gcc (demo) 16.2.0',
          path: 'C:\\Tools\\demo\\host-gcc\\16.2.0-demo\\bin\\gcc.exe',
          ok: !missingLast
        }
      ]
    };
  }

  function demoCmake() {
    return {
      tree: [
        {
          name: 'cmake',
          type: 'dir',
          children: [
            { name: 'sample-toolchain.cmake', type: 'file', path: 'cmake/sample-toolchain.cmake' },
            { name: 'sample-options.cmake', type: 'file', path: 'cmake/sample-options.cmake' }
          ]
        },
        { name: 'include', type: 'dir', children: [{ name: 'sample.h', type: 'file', path: 'include/sample.h' }] },
        { name: 'src', type: 'dir', children: [{ name: 'main.c', type: 'file', path: 'src/main.c' }] },
        { name: 'CMakeLists.txt', type: 'file', path: 'CMakeLists.txt' },
        { name: 'CMakePresets.json', type: 'file', path: 'CMakePresets.json' },
        { name: 'README.md', type: 'file', path: 'README.md' }
      ],
      files: {
        'CMakeLists.txt': 'cmake_minimum_required(VERSION 3.21)\nproject(sample_core C ASM)\n\nadd_executable(sample_ctrl_h7 src/main.c)\n',
        'cmake/sample-toolchain.cmake': '# sample toolchain file (mock)\nset(CMAKE_SYSTEM_NAME Generic)\nset(CMAKE_SYSTEM_PROCESSOR arm)\n',
        'cmake/sample-options.cmake': '# sample options (mock)\noption(SAMPLE_FEATURE "Enable sample feature" ON)\n',
        'CMakePresets.json': '{\n  "version": 3,\n  "configurePresets": [\n    { "name": "base", "hidden": true, "generator": "Ninja" },\n    { "name": "sample_ctrl_h7", "inherits": "base" }\n  ]\n}\n',
        'include/sample.h': '#ifndef SAMPLE_H\n#define SAMPLE_H\nint sample_main(void);\n#endif\n',
        'src/main.c': '#include "sample.h"\n\nint sample_main(void) {\n  return 0;\n}\n',
        'README.md': '# sample-core (mock)\n\nSample project readme (mock).\n'
      },
      injectPaths: ['cmake', 'include'],
      injectDefines: ['DEBUG=1', 'SAMPLE_FEATURE=ON'],
      cache: [
        { name: 'CMAKE_BUILD_TYPE', type: 'STRING', value: 'Debug', internal: false },
        { name: 'SAMPLE_FEATURE', type: 'BOOL', value: 'ON', internal: false },
        { name: 'SAMPLE_OPT_LEVEL', type: 'STRING', value: '-Og', internal: false },
        { name: 'CMAKE_C_COMPILER', type: 'FILEPATH', value: 'C:/Tools/demo/arm-none-eabi-gcc/bin/arm-none-eabi-gcc.exe', internal: true },
        { name: 'CMAKE_EXPORT_COMPILE_COMMANDS', type: 'BOOL', value: 'ON', internal: false },
        { name: 'CMAKE_MAKE_PROGRAM', type: 'FILEPATH', value: 'C:/Tools/demo/ninja/ninja.exe', internal: true }
      ]
    };
  }

  function demoVscode() {
    return {
      productId: 'sample-core',
      variants: [
        { variant: 'sample_ctrl_h7', profile: 'Debug', level: '-Og', lto: false, printfFloat: true, attach: true, noteKey: '' },
        { variant: 'sample_aux_h7', profile: 'Release', level: '-O2', lto: false, printfFloat: true, attach: true, noteKey: 'vscode.warning.o2' },
        { variant: 'sample_driver_g4', profile: 'Debug', level: '-O0', lto: false, printfFloat: true, attach: true, noteKey: '' }
      ],
      preview: {
        presets: '{\n  "version": 3,\n  "configurePresets": [\n    {\n      "name": "sample_ctrl_h7-debug-Og",\n      "inherits": "base",\n      "binaryDir": "${sourceDir}/build/${presetName}"\n    }\n  ]\n}\n',
        tasks: '{\n  "version": "2.0.0",\n  "tasks": [\n    { "label": "configure sample_ctrl_h7-debug-Og", "type": "shell" },\n    { "label": "build sample_ctrl_h7-debug-Og", "type": "shell" }\n  ]\n}\n',
        launch: '{\n  "version": "0.2.0",\n  "configurations": [\n    { "name": "sample_ctrl_h7 [Og] — flash & debug", "type": "cortex-debug" }\n  ]\n}\n'
      },
      counts: { presets: 3, tasks: 6, launches: 6 },
      warning: false
    };
  }

  function demoArtifacts() {
    return {
      tree: [
        { name: 'sample-core', dirs: 2 },
        { name: 'sample-sensor', dirs: 1 },
        { name: 'sample-driver', dirs: 1 },
        { name: 'sample-boot', dirs: 1 },
        { name: 'other (sample-tools)', dirs: 1 }
      ],
      rows: [
        { name: 'app-sample-core-v0.0.1.bin', size: '520.5 KB', modified: '2026-01-02 16:40', variant: 'sample_ctrl_h7', profile: 'Release', checked: false },
        { name: 'app-sample-core-v0.0.2.bin', size: '521.6 KB', modified: '2026-01-02 15:48', variant: 'sample_ctrl_h7', profile: 'Debug', checked: false },
        { name: 'app-sample-sensor-v0.0.3.bin', size: '412.0 KB', modified: '2026-01-02 14:20', variant: 'sample_monitor', profile: 'Release', checked: false },
        { name: 'boot-sample-main-v0.0.4.bin', size: '15.1 KB', modified: '2026-01-02 11:12', variant: 'boot_main', profile: 'Release', checked: false }
      ],
      previewText: '00000000: 7f 45 4c 46 01 01 01 00 00 00 00 00 00 00 00 00\n00000010: 02 00 28 00 01 00 00 00 00 00 00 08 00 00 00 00\n00000020: 34 00 00 00 00 00 00 00 (mock hex dump, truncated)\n'
    };
  }

  function demoProductsRecords() {
    return [
      { id: 'sample-core', kind: 'team-dev', path: '..\\demo\\sample-core', note: 'S1/S2 sample core (example)' },
      { id: 'sample-sensor', kind: 'team-dev', path: '..\\demo\\sample-sensor', note: 'sample sensor board (example)' },
      { id: 'sample-driver', kind: 'team-dev', path: '..\\demo\\sample-driver', note: 'sample actuator driver (example)' },
      { id: 'sample-boot', kind: 'presets-only', path: '..\\demo\\sample-boot', note: 'sample bootloader (example)' },
      { id: 'sample-gateway', kind: 'git-only', path: '..\\demo\\sample-gateway', note: 'sample gateway (example)' }
    ];
  }

  function demoMerge() {
    return {
      app: 'sample-core / sample_ctrl_h7-debug',
      bootOptions: [
        { value: 'sample_ctrl_h7', label: 'sample_ctrl_h7' },
        { value: 'sample_aux_h7', label: 'sample_aux_h7' }
      ],
      appBase: '0x08020000',
      defaultBase: '0x08020000',
      bootArtifact: '..\\demo\\sample-boot\\build\\Release\\bin\\boot-sample-main-v0.0.4.bin (15,448 bytes, 2026-01-02 11:12)',
      appArtifact: '..\\demo\\sample-core\\build\\Debug\\bin\\sample_ctrl_h7.bin (529,584 bytes, 2026-01-02 13:43)',
      output: '..\\demo\\sample-core\\build\\Debug\\bin\\merged-sample_ctrl_h7-bl0.0.4.bin',
      bootVersion: true,
      warning: false,
      result: ''
    };
  }

  function demoGit() {
    return {
      currentBranch: 'main',
      branches: [
        { branch: 'main (current)', kind: 'local' },
        { branch: 'develop', kind: 'local' },
        { branch: 'feature-demo', kind: 'local' },
        { branch: 'origin/main', kind: 'remote' },
        { branch: 'origin/develop', kind: 'remote' },
        { branch: 'origin/feature-demo', kind: 'remote' }
      ],
      commitFiles: [
        { path: 'src/main.c', status: 'M' },
        { path: 'include/sample.h', status: 'M' },
        { path: 'docs/notes.md', status: 'A' }
      ],
      history: '* 1a2b3c4 (HEAD -> main) sample: update main entry\n* d4e5f60 sample: adjust sensor defaults\n* 9abc123 sample: initial import\n',
      worktrees: [
        { path: '..\\demo\\sample-core', branch: 'main', head: '1a2b3c4', state: 'main', registered: 'yes' },
        { path: '..\\demo\\sample-core-demo', branch: 'feature-demo', head: 'd4e5f60', state: 'ok', registered: 'yes' }
      ],
      pull: { current: 'main', upstream: 'origin/main (mock)' }
    };
  }

  function demoShortcutActions() {
    return [
      { actionKey: 'shortcuts.action.configure', key: 'configure', combo: '' },
      { actionKey: 'shortcuts.action.compile', key: 'compile', combo: '' },
      { actionKey: 'shortcuts.action.flash', key: 'flash', combo: '' },
      { actionKey: 'shortcuts.action.debug', key: 'debug', combo: '' },
      { actionKey: 'shortcuts.action.compile_flash', key: 'compile_flash', combo: '' },
      { actionKey: 'shortcuts.action.compile_flash_debug', key: 'compile_flash_debug', combo: '' },
      { actionKey: 'shortcuts.action.test', key: 'test', combo: '' },
      { actionKey: 'shortcuts.action.stop', key: 'stop', combo: '' }
    ];
  }

  function demoDirBrowser() {
    return {
      drives: ['C:', 'D:', 'E:'],
      path: 'E:\\demo\\projects',
      entries: [
        { name: 'sample-core', path: 'E:\\demo\\projects\\sample-core' },
        { name: 'sample-sensor', path: 'E:\\demo\\projects\\sample-sensor' },
        { name: 'sample-driver', path: 'E:\\demo\\projects\\sample-driver' },
        { name: 'sample-boot', path: 'E:\\demo\\projects\\sample-boot' }
      ]
    };
  }

  /* 第 5 批设计反馈：关于 / 更新检查的离线示例数据。
     预览模式不联网、不读取远程清单，按场景模拟三种自动检查结果（与既有三场景一一对应）：
       - default  -> checkState:'update'  ：有 0.2.0 新版本（默认场景：红点 + 右下角更新提示可见）
       - empty    -> checkState:'latest'  ：已是最新（无红点、不弹窗，验证手动检查「已是最新」）
       - error    -> checkState:'error'   ：检查失败（无红点、不弹窗，验证失败态）
     版本日志/更新说明内容一律存 labels 键（about.changelog.*），本文件只放结构与版本号/日期等数据。 */
  function demoUpdates(kind) {
    var fullChangelog = [
      {
        version: '0.2.0',
        date: '2026-02-18',
        items: [
          'about.changelog.0_2_0.1',
          'about.changelog.0_2_0.2',
          'about.changelog.0_2_0.3'
        ]
      },
      {
        version: '0.1.0',
        date: '2026-01-02',
        items: [
          'about.changelog.0_1_0.1',
          'about.changelog.0_1_0.2'
        ]
      }
    ];
    var baseChangelog = [fullChangelog[1]];
    if (kind === 'update') {
      return {
        currentVersion: '0.1.0',
        channel: 'stable',
        checkState: 'update',
        latestVersion: '0.2.0',
        releasedAt: '2026-02-18',
        notes: fullChangelog[0].items.slice(),
        changelog: fullChangelog,
        errorKey: ''
      };
    }
    if (kind === 'error') {
      return {
        currentVersion: '0.1.0',
        channel: 'stable',
        checkState: 'error',
        latestVersion: '',
        releasedAt: '',
        notes: [],
        changelog: baseChangelog,
        errorKey: 'about.update.statusError'
      };
    }
    return {
      currentVersion: '0.1.0',
      channel: 'stable',
      checkState: 'latest',
      latestVersion: '0.1.0',
      releasedAt: '2026-01-02',
      notes: fullChangelog[1].items.slice(),
      changelog: baseChangelog,
      errorKey: ''
    };
  }

  var LOGS_DEFAULT = [
    { time: '09:00:00', level: 'info', text: '预览已加载：Phase 1 静态骨架（无后端、无网络、无构建）' },
    { time: '09:00:01', level: 'cmd', text: 'cmake --preset sample_ctrl_h7-debug' },
    { time: '09:00:02', level: 'out', text: '-- Configuring done (mock)' },
    { time: '09:00:02', level: 'out', text: '-- Generating done (mock)' },
    { time: '09:00:03', level: 'ok', text: '示例构建完成：0 error, 0 warning（静态示例数据）' },
    { time: '09:00:04', level: 'warn', text: '示例警告：这是占位警告，用于检查警告分级着色' },
    { time: '09:00:05', level: 'err', text: 'src/sample.c:42:5: warning: sample diagnostic line (clickable)' , diag: { file: 'src/sample.c', line: 42 } }
  ];

  var LOGS_ERROR = [
    { time: '09:10:00', level: 'info', text: '错误场景：工具链检测发现缺失项' },
    { time: '09:10:01', level: 'cmd', text: 'cmake --preset sample_ctrl_h7-debug' },
    { time: '09:10:02', level: 'err', text: 'fatal error: sample toolchain not found (mock)' },
    { time: '09:10:03', level: 'err', text: 'sample build failed with exit code 1 (mock)' },
    { time: '09:10:04', level: 'warn', text: '示例警告：host-gcc 缺失，宿主测试可能不可用' },
    { time: '09:10:05', level: 'warn', text: '示例警告：探针目标与上次不同，请确认板型' },
    { time: '09:10:06', level: 'warn', text: '示例警告：合并烧录的 app 基址与链接脚本不一致' },
    { time: '09:10:07', level: 'info', text: '错误场景结束（静态示例数据）' }
  ];

  var LOGS_EMPTY = [
    { time: '09:20:00', level: 'info', text: '空场景：没有产品与构建目标（静态示例数据）' }
  ];

  function baseScenario() {
    return {
      products: DEMO_PRODUCTS,
      packet: { enabled: true, root: '..\\firmware_packet' },
      env: demoEnv(false),
      vscode: demoVscode(),
      cmake: demoCmake(),
      artifacts: demoArtifacts(),
      productRecords: demoProductsRecords(),
      merge: demoMerge(),
      git: demoGit(),
      shortcuts: demoShortcutActions(),
      dirbrowser: demoDirBrowser(),
      /* 默认场景：自动检查发现新版本（关于按钮红点 + 右下角更新提示） */
      updates: demoUpdates('update'),
      logs: LOGS_DEFAULT,
      status: { textKey: 'status.ready', percent: 0, errors: 1, warnings: 1 }
    };
  }

  /* 场景表：变量名使用 SCENARIOS，键名为 default / empty / error（供预览页 ?scenario= 选择） */
  var SCENARIOS = {
    default: baseScenario(),

    /* 空数据场景：产品/目标/工具链/产物/工作树全部为空，用于检查空状态 */
    empty: {
      products: [],
      packet: { enabled: false, root: '' },
      env: { ready: false, tools: [] },
      vscode: {
        productId: '',
        variants: [],
        preview: { presets: '', tasks: '', launch: '' },
        counts: { presets: 0, tasks: 0, launches: 0 },
        warning: false
      },
      cmake: {
        tree: [],
        files: {},
        injectPaths: [],
        injectDefines: [],
        cache: []
      },
      artifacts: { tree: [], rows: [], previewText: '' },
      productRecords: [],
      merge: {
        app: '',
        bootOptions: [],
        appBase: '',
        defaultBase: '',
        bootArtifact: '',
        appArtifact: '',
        output: '',
        bootVersion: false,
        warning: false,
        result: ''
      },
      git: { currentBranch: '', branches: [], commitFiles: [], history: '', worktrees: [], pull: { current: '', upstream: '' } },
      shortcuts: demoShortcutActions(),
      dirbrowser: { drives: ['C:', 'D:', 'E:'], path: '', entries: [] },
      /* 空数据场景：更新检查结果为「已是最新」（用于验证无新版本时红点隐藏、不弹窗） */
      updates: demoUpdates('latest'),
      logs: LOGS_EMPTY,
      status: { textKey: 'status.ready', percent: 0, errors: 0, warnings: 0 }
    },

    /* 错误场景：工具链缺失 + 多条 error/warn 日志 + 状态计数 + 警告提示条 */
    error: {
      products: DEMO_PRODUCTS,
      packet: { enabled: true, root: '..\\firmware_packet' },
      env: demoEnv(true),
      vscode: (function () {
        var v = demoVscode();
        v.warning = true;
        return v;
      }()),
      cmake: demoCmake(),
      artifacts: demoArtifacts(),
      productRecords: demoProductsRecords(),
      merge: (function () {
        var m = demoMerge();
        m.warning = true;
        m.result = 'flash verify failed at 0x08020010: mismatch (mock)\n';
        return m;
      }()),
      git: demoGit(),
      shortcuts: demoShortcutActions(),
      dirbrowser: demoDirBrowser(),
      /* 错误场景：更新检查失败态（无红点、不弹窗；手动检查更新同样得到失败结果） */
      updates: demoUpdates('error'),
      logs: LOGS_ERROR,
      status: { textKey: 'status.error', percent: 100, errors: 2, warnings: 3 }
    }
  };

  function getScenario(name) {
    return SCENARIOS[name] || SCENARIOS['default'];
  }

  function listScenarios() {
    return Object.keys(SCENARIOS);
  }

  /* Phase 1 mock 响应：动作统一返回 {ok:true, mock:true}；不访问任何真实后端 */
  function handle(action, payload) {
    return { ok: true, mock: true, action: action, payload: payload || {} };
  }

  global.BotyardMock = {
    scenarios: SCENARIOS,
    getScenario: getScenario,
    listScenarios: listScenarios,
    handle: handle
  };
}(window));
