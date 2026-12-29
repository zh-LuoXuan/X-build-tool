/* ==========================================================================
   build-gui 前端状态（webui/js/state.js）
   --------------------------------------------------------------------------
   约束：
     - 经典脚本（非 ES module），挂到 window.BotyardState，供 api.js /
       components/log.js / views/*.js / actions.js / app.js 共享；
     - 不写死任何 UI 文案（文案只从 labels 按 data-i18n 键读取），不直接访问后端；
     - 两套数据来源共用同一份状态结构：
       1) preview.html 离线预览：mock.js 的示例场景（mock 字段：product.name/branch、
          entries[].recent_artifact、env.tools[].component 等）；
       2) 正式页面（由本地 Web 服务提供）：/api/bootstrap 的契约字段
          （product.display_name/git_branch/git_commit、entries[].elfs、
          env.tools[].key 等）；视图层同时兼容两种字段形态。
   ========================================================================== */
(function (global) {
  'use strict';

  var state = {
    mode: 'app',
    scenario: 'default',
    activeView: 'build',
    config: null,
    labels: {},
    data: null,

    /* 正式后端 /api/bootstrap 原始数据与规范化后的产品清单 */
    bootstrap: null,
    products: [],
    problems: [],
    discovered: [],
    serverState: {},
    productManagerRecords: [],
    productManagerPending: [],
    settings: null,

    /* 当前选择（selectedPresets 支持多选；selectedPreset 为主目标） */
    selectedProductId: '',
    selectedPreset: '',
    selectedPresets: [],
    entryAnchor: -1,
    entries: [],
    elfs: [],
    selectedElf: '',
    generatedPresets: [],

    /* 构建页 */
    packet: { enabled: true, root: '', effectiveRoot: '' },
    probe: {
      interface: '',
      transport: 'swd',
      target: '',
      speed: 1000,
      verify: true,
      erase: false
    },
    logs: [],
    lastCommand: '',
    logAutoscroll: true,

    /* 环境页 / 安装 / skills */
    env: { ready: false, tools: [], problems: [], root: '', integrity: '' },
    envLoading: false,
    installing: false,
    install: {
      id: '',
      percent: 0,
      indeterminate: false,
      text: '',
      statusKey: 'env.install.idle',
      statusText: ''
    },
    skills: { running: false, last: '' },

    /* 前台任务（busy/currentJob 由 job_started/job_done 与 bootstrap.jobs 驱动） */
    busy: false,
    currentJob: null,
    pendingProductsChanged: false,
    /* 极快任务可能在 POST 响应返回前就收到 job_done/toolchain_done（防止忙碌状态回弹） */
    lastFinishedJobId: '',
    lastFinishedInstallId: '',

    /* 应用壳连接/会话状态：mock/no_token/connecting/connected/reconnecting/disconnected/expired */
    connection: 'disconnected',
    tokenMissing: false,
    sessionLost: false,
    ui: { dev: false, version: '' },

    /* 关于 / 更新检查（views/about.js 驱动；自动检查 + 手动检查 + 右下角提示）
       status: idle | checking | update | latest | error
       - currentVersion/latestVersion/releasedAt/notes/changelog：来源为正式模式 ui.config.json
         的 updates 节，或预览模式下 mock.js 当前场景的 updates 数据；
       - dismissedVersion：用户点过「稍后/关闭」的版本号，同一版本不再重复弹右下角提示；
       - checkedAt：最近一次检查完成时间（HH:MM:SS），用于模态内「上次检查」；
       - message：更新/检查的补充说明（模拟更新完成、正式模式暂无在线升级等）； */
    updates: {
      status: 'idle',
      currentVersion: '',
      channel: '',
      latestVersion: '',
      releasedAt: '',
      notes: [],
      changelog: [],
      sourceKind: '',
      sourceUrl: '',
      checkedAt: '',
      updateBusy: false,
      message: '',
      dismissedVersion: '',
      autoScheduled: false
    },

    /* VS Code 页（2b 接入；本轮保持静态骨架） */
    vscode: { productId: '', products: [], variants: [], preview: {}, counts: {}, warning: false },

    /* CMake 页（2b 接入；本轮保持静态骨架） */
    cmake: {
      tree: [],
      files: {},
      openFile: '',
      text: '',
      injectPaths: [],
      injectDefines: [],
      cache: [],
      showInternal: false
    },

    /* 模态数据（2b 真实状态；views/*.js 负责规范化与刷新） */
    productRecords: [],
    productsUi: { records: [], pending: [], selectedPending: {}, selectedId: '', editingOriginalId: '', status: '' },
    artifacts: {
      scope: 'auto',
      type: 'bin',
      showMetadata: false,
      includeNonBin: false,
      checkboxMode: true,
      browseRoot: '',
      items: [],
      roots: [],
      tree: [],
      rows: [],
      treeNodes: {},
      treeRoots: [],
      treeSelection: '',
      selected: {},
      anchor: '',
      sort: { key: 'mtime', reverse: true },
      clipboard: { mode: '', count: 0, paths: [] },
      previewText: '',
      previewPath: '',
      status: '',
      loading: false,
      selectedCount: 0,
      dirCount: 0
    },
    merge: { bootProducts: [], bootOptions: [], bootProductId: '', bootPreset: '', warnings: [], status: '', plan: null },
    git: {
      productId: '',
      currentBranch: '',
      locals: [],
      remotes: [],
      branches: [],
      branchSelection: { name: '', kind: '' },
      status: { branch: '', commit: '', upstream: '', dirty: false, entries: [] },
      commitFiles: [],
      commitChecked: {},
      logText: '',
      logLines: 0,
      logLimit: 300,
      history: '',
      worktrees: [],
      registeredRoots: [],
      worktreeSelection: '',
      busyTask: null,
      dialogBusy: false,
      statuses: { branch: '', pull: '', commit: '', history: '', worktree: '', create: '' }
    },
    shortcuts: [],
    shortcutsMapping: {},
    shortcutsReserved: [],
    shortcutsCapture: '',
    shortcutsCaptureError: '',
    shortcutsStatus: '',
    shortcutsRows: [],
    dirbrowser: {
      open: false,
      mode: 'dirs',
      multi: false,
      excludeRegistered: false,
      path: '',
      parent: '',
      roots: [],
      dirs: [],
      files: [],
      drives: [],
      entries: [],
      selected: {},
      anchor: '',
      loading: false,
      error: '',
      onPick: null,
      onCancel: null
    },

    /* web_ui 面板偏好（最后页签 / CMake 子页签；只增不改旧 schema） */
    webUi: {},
    booted: false,

    /* 全局状态栏 */
    status: { textKey: 'status.ready', text: '', percent: 0, errors: 0, warnings: 0 },
    theme: 'light'
  };

  function get() {
    return state;
  }

  function set(patch) {
    if (!patch || typeof patch !== 'object') {
      return state;
    }
    Object.keys(patch).forEach(function (key) {
      state[key] = patch[key];
    });
    return state;
  }

  function reset(next) {
    if (next && typeof next === 'object') {
      Object.keys(next).forEach(function (key) {
        state[key] = next[key];
      });
    }
    return state;
  }

  global.BotyardState = {
    get: get,
    set: set,
    reset: reset
  };
}(window));
