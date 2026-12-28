/* ==========================================================================
   build-gui 前端状态（webui/js/state.js）
   --------------------------------------------------------------------------
   约束：
     - 经典脚本（非 ES module），挂到 window.BotyardState，供 api.js / actions.js / app.js 共享；
     - 不写死任何 UI 文案（文案只从 labels 按 data-i18n 键读取），不直接访问后端；
     - Phase 1 状态全部来自 mock 场景数据；Phase 2 由 api.js 的 /api/bootstrap、
       /api/selection、/api/settings 等响应填充同样的字段结构。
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

    /* 当前选择 */
    selectedProductId: '',
    selectedPreset: '',
    elfs: [],
    selectedElf: '',

    /* 构建页 */
    entries: [],
    packet: { enabled: true, root: '' },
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

    /* 环境页 */
    env: { ready: true, tools: [] },

    /* VS Code 页 */
    vscode: { productId: '', products: [], variants: [], preview: {}, counts: {}, warning: false },

    /* CMake 页 */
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

    /* 模态数据 */
    productRecords: [],
    artifacts: { tree: [], rows: [], previewText: '', selectedCount: 0, dirCount: 0 },
    merge: {},
    git: {},
    shortcuts: [],
    dirbrowser: { drives: [], path: '', entries: [] },

    /* 全局状态栏 */
    status: { textKey: 'status.ready', percent: 0, errors: 0, warnings: 0 },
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
