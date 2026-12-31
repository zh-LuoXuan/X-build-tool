/* ==========================================================================
   build-gui 前端启动与渲染（webui/js/app.js）
   --------------------------------------------------------------------------
   职责：
     - 启动：加载 config/ui.config.json 与 i18n/labels.zh-CN.json，载入 pages/*.html
       四视图片段与 dialogs/*.html 模态片段，注入应用壳（index.html / preview.html）；
       preview 模式优先读取生成的预览数据包 window.__PREVIEW_BUNDLE__
       （webui/js/preview-bundle.js，经典脚本，由 tools/build_preview_bundle.py 生成），
       使 file:///.../preview.html 无需本地服务即可渲染；正式 index.html（data-mode="app"）
       不读该生成物，始终 fetch 本地 JSON/片段 + 真实 API；
     - preview.html（data-mode="preview"）：离线静态预览，使用 mock.js 场景，
       不访问后端；保留 default/empty/error 三个场景与主题切换/模态快捷入口；
     - index.html（data-mode="app"）：Phase 2a 真实应用壳：
         启动顺序 GET /api/bootstrap（纯读）→ POST /api/products/reload 一次
         → SSE 订阅（api.js 自实现，?since=0 重放缓冲，断线按 lastSeq 补发）
         → 每 10s POST /api/heartbeat；按需 GET /api/settings；
       SSE 事件分发：log / job_started / job_done / progress / env /
       products_changed / toolchain_done / skills_done / git_done /
       merge_flash_done / error / reload；
       busy 时禁用操作按钮、统一错误 toast+日志、会话失效横幅/提示、退出按钮
       POST /api/shutdown；
     - 构建页/环境页的真实渲染与交互在 views/build.js、views/env.js；
       日志面板在 components/log.js；VS Code/CMake/Git/产物/合并/产品管理/
       快捷键等 2b 页面与模态本轮保持静态骨架/占位（不伪装已接后端）。
     - 本文件不硬编码界面文案（一律通过 BotyardUI.labelText(<labels 键>)）。
   ========================================================================== */
(function (global) {
  'use strict';

  var UI = global.BotyardUI;
  var stateApi = global.BotyardState;

  /* 四视图片段与模态片段清单（相对 webui/ 根，与 check_ui.py 扫描范围一致） */
  var FRAGMENTS = [
    { selector: '[data-view="build"]', url: 'pages/build.html' },
    { selector: '[data-view="env"]', url: 'pages/env.html' },
    { selector: '[data-view="vscode"]', url: 'pages/vscode.html' },
    { selector: '[data-view="cmake"]', url: 'pages/cmake.html' }
  ];
  var DIALOG_URLS = [
    'dialogs/products.html',
    'dialogs/artifacts.html',
    'dialogs/merge.html',
    'dialogs/options.html',
    'dialogs/git-branch.html',
    'dialogs/git-pull.html',
    'dialogs/git-commit.html',
    'dialogs/git-history.html',
    'dialogs/git-worktree.html',
    'dialogs/shortcuts.html',
    'dialogs/dir-browser.html',
    'dialogs/about.html'
  ];
  var VIEWS = ['build', 'env', 'vscode', 'cmake'];
  var lastToast = { text: '', at: 0 };

  /* ---------------- 基础 DOM / 文案辅助 ---------------- */
  function el(id) {
    return document.getElementById(String(id));
  }

  function qs(selector, root) {
    return (root || document).querySelector(selector);
  }

  function qsa(selector, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(selector));
  }

  function setText(node, text) {
    if (node) {
      node.textContent = text == null ? '' : String(text);
    }
  }

  function t(key) {
    return UI.labelText(key);
  }

  function tf(key, vars) {
    var text = t(key);
    Object.keys(vars || {}).forEach(function (name) {
      text = text.split('{' + name + '}').join(String(vars[name]));
    });
    return text;
  }

  function api() {
    return global.BotyardApi;
  }

  function isMock() {
    return !!(api() && api().isMock);
  }

  function views() {
    return global.BotyardViews || {};
  }

  function logApi() {
    return global.BotyardLog;
  }

  function copyObj(value) {
    var out = {};
    if (value && typeof value === 'object') {
      Object.keys(value).forEach(function (key) {
        out[key] = value[key];
      });
    }
    return out;
  }

  function pad2(n) {
    return n < 10 ? '0' + n : String(n);
  }

  function shortTime(stamp) {
    var value = Number(stamp);
    if (!isFinite(value) || value <= 0) {
      return '-';
    }
    var d = new Date(value * 1000);
    if (isNaN(d.getTime())) {
      return '-';
    }
    return pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' +
      pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function firstFileOf(files) {
    var keys = Object.keys(files || {});
    return keys.length ? keys[0] : '';
  }

  function productDisplayName(product) {
    return product && (product.display_name || product.name || product.id) || '';
  }

  function productById(list, productId) {
    var items = list || [];
    for (var i = 0; i < items.length; i += 1) {
      if (items[i].id === productId) {
        return items[i];
      }
    }
    return null;
  }

  function entryOf(product, preset) {
    var entries = (product && product.entries) || [];
    for (var i = 0; i < entries.length; i += 1) {
      if (entries[i].preset === preset) {
        return entries[i];
      }
    }
    return null;
  }

  function elfPaths(elfs) {
    return (elfs || []).map(function (item) {
      if (!item) {
        return '';
      }
      if (typeof item === 'string') {
        return item;
      }
      return item.path || item.name || '';
    }).filter(function (item) { return !!item; });
  }

  function probeFromBootstrapDebug(debug) {
    var src = debug && typeof debug === 'object' ? debug : {};
    var speedRaw = src.speed_khz !== undefined ? src.speed_khz :
      (src.speedKHz !== undefined ? src.speedKHz : 1000);
    var speed = Number(speedRaw);
    if (!isFinite(speed) || speed <= 0) {
      speed = 1000;
    }
    return {
      interface: src.interface !== undefined && src.interface !== null ? String(src.interface) : '',
      transport: src.transport ? String(src.transport) : 'swd',
      target: src.target !== undefined && src.target !== null ? String(src.target) : '',
      speed: speed,
      verify: src.verify === undefined ? true : !!src.verify,
      erase: src.erase === undefined ? false : !!src.erase
    };
  }

  function probeFallback(product, preset, serverState) {
    var base = (product && product.debug) || {};
    var savedAll = (serverState && serverState.debug) || {};
    var saved = (product && preset && savedAll[product.id + ':' + preset]) || {};
    var speedRaw = saved.speedKHz !== undefined ? saved.speedKHz :
      (base.speed_khz !== undefined ? base.speed_khz : 1000);
    var speed = Number(speedRaw);
    if (!isFinite(speed) || speed <= 0) {
      speed = 1000;
    }
    return {
      interface: saved.interface !== undefined ? String(saved.interface) :
        (base.interface ? String(base.interface) : ''),
      transport: saved.transport ? String(saved.transport) :
        (base.transport ? String(base.transport) : 'swd'),
      target: saved.target !== undefined ? String(saved.target) :
        (base.target ? String(base.target) : ''),
      speed: speed,
      verify: saved.verify === undefined ? true : !!saved.verify,
      erase: saved.erase === undefined ? false : !!saved.erase
    };
  }

  function makeCell(col, text) {
    var td = document.createElement('td');
    td.setAttribute('data-column', col);
    td.textContent = text == null || text === '' ? '—' : String(text);
    return td;
  }

  function makeButton(action, labelKey, dataset) {
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'ui-btn ui-btn--sm';
    btn.setAttribute('data-action', action);
    Object.keys(dataset || {}).forEach(function (key) {
      btn.setAttribute('data-' + key, String(dataset[key]));
    });
    btn.textContent = t(labelKey);
    return btn;
  }

  function makeBadge(kind, text) {
    var span = document.createElement('span');
    span.className = 'ui-badge ui-badge--' + kind;
    span.textContent = text;
    return span;
  }

  /* ---------------- 本地静态资源加载（不经后端 API） ---------------- */
  /* 预览数据包（webui/js/preview-bundle.js）：
     file:// 直接打开 preview.html 时浏览器禁止 fetch 本地 JSON/HTML，因此由生成脚本
     （tools/build_preview_bundle.py）把唯一编辑源 labels/config/pages/dialogs 打包成
     经典脚本，挂到 window.__PREVIEW_BUNDLE__。本函数只做结构校验，缺任何一项返回 null
     （preview 模式随后直接 reject，不 fetch；file:// 由 boot() catch 显示重新生成提示）。
     正式 app 模式不调用它，仍走 fetch 本地 JSON/片段。 */
  function previewBundleFragments() {
    var bundle = global.__PREVIEW_BUNDLE__;
    if (!bundle || typeof bundle !== 'object') {
      return null;
    }
    if (!bundle.config || typeof bundle.config !== 'object') {
      return null;
    }
    if (!bundle.labels || typeof bundle.labels !== 'object') {
      return null;
    }
    var pagesMap = bundle.pages && typeof bundle.pages === 'object' ? bundle.pages : null;
    var dialogsMap = bundle.dialogs && typeof bundle.dialogs === 'object' ? bundle.dialogs : null;
    if (!pagesMap || !dialogsMap) {
      return null;
    }
    var pages = [];
    for (var i = 0; i < FRAGMENTS.length; i += 1) {
      var fragment = FRAGMENTS[i];
      var html = pagesMap[fragment.url];
      if (typeof html !== 'string') {
        return null;
      }
      pages.push({ selector: fragment.selector, html: html });
    }
    var dialogs = [];
    for (var j = 0; j < DIALOG_URLS.length; j += 1) {
      var dialogHtml = dialogsMap[DIALOG_URLS[j]];
      if (typeof dialogHtml !== 'string') {
        return null;
      }
      dialogs.push(dialogHtml);
    }
    return { config: bundle.config, labels: bundle.labels, pages: pages, dialogs: dialogs };
  }

  function fetchText(url) {
    return fetch(url, { cache: 'no-store', credentials: 'omit', mode: 'same-origin' }).then(function (response) {
      if (!response.ok) {
        throw new Error('HTTP ' + response.status + ' ' + url);
      }
      return response.text();
    });
  }

  function fetchJson(url) {
    return fetchText(url).then(function (text) {
      return JSON.parse(text);
    });
  }

  /* ---------------- 状态栏 / 连接状态 / 按钮控制 ---------------- */
  function renderStatus() {
    var st = stateApi.get();
    var status = st.status || {};
    qsa('[data-bind="status.text"]').forEach(function (node) {
      node.textContent = status.text ? String(status.text) : t(status.textKey || 'status.ready');
    });
    var indeterminate = false;
    var percent = 0;
    if (st.busy) {
      indeterminate = true;
    } else if (st.installing) {
      var p = st.install ? st.install.percent : 0;
      if (p === null || p === undefined || st.install.indeterminate) {
        indeterminate = true;
      } else {
        percent = Number(p);
        if (!isFinite(percent)) {
          percent = 0;
        }
      }
    }
    qsa('.ui-statusbar .ui-progress').forEach(function (track) {
      UI.setProgress(track, indeterminate ? 0 : percent, indeterminate);
    });
    qsa('[data-bind="status.error-count"]').forEach(function (node) {
      node.textContent = String(Number(status.errors) || 0);
    });
    qsa('[data-bind="status.warning-count"]').forEach(function (node) {
      node.textContent = String(Number(status.warnings) || 0);
    });
  }

  function connectionKey() {
    var st = stateApi.get();
    if (st.sessionLost) {
      return 'app.connection.expired';
    }
    if (st.tokenMissing) {
      return 'app.connection.no_token';
    }
    var conn = st.connection || 'disconnected';
    if (conn === 'mock') {
      return 'app.connection.mock';
    }
    if (conn === 'connected') {
      return st.ui && st.ui.dev ? 'app.connection.connected_dev' : 'app.connection.connected';
    }
    if (conn === 'connecting') {
      return 'app.connection.connecting';
    }
    if (conn === 'reconnecting') {
      return 'app.connection.reconnecting';
    }
    if (conn === 'expired') {
      return 'app.connection.expired';
    }
    if (conn === 'no_token') {
      return 'app.connection.no_token';
    }
    return 'app.connection.disconnected';
  }

  function renderConnection() {
    var text = t(connectionKey());
    qsa('[data-bind="connection"]').forEach(function (node) {
      node.textContent = text;
    });
    var st = stateApi.get();
    if (st.mode === 'app') {
      var versionNode = el('ui-app-version');
      if (versionNode) {
        if (st.ui && st.ui.version) {
          versionNode.textContent = tf('app.versionFormat', { version: st.ui.version });
        } else if (!isMock()) {
          versionNode.textContent = t('app.version');
        }
      }
    }
  }

  function updateControls() {
    if (isMock()) {
      return; /* 预览页保持 Phase 1 静态按钮外观 */
    }
    var st = stateApi.get();
    var blocked = !!(st.busy || st.sessionLost || st.tokenMissing);
    var sessionBlocked = !!(st.sessionLost || st.tokenMissing);
    /* 会话失效/缺 token：禁用所有业务动作按钮（仅保留页签/关闭/日志/预览按钮），
       会话恢复时只恢复由本函数禁用过的按钮，不覆盖视图自己的 loading/busy 禁用 */
    var allowWhenSessionBlocked = {
      'app.view.select': true,
      'app.dialog.close': true,
      'build.log.clear': true,
      'build.log.copy-command': true,
      'build.log.copy-all': true,
      'build.log.open-dir': true,
      'build.log.diag': true,
      'vscode.preview.tab': true,
      'cmake.subtab.select': true,
      'artifacts.tree.select': true,
      'artifacts.row.click': true,
      'artifacts.row.check': true,
      'artifacts.select-all': true,
      'artifacts.clear-select': true,
      'products.row.select': true,
      'products.pending.check': true,
      'git.branch.row.select': true,
      'git.worktree.row.select': true,
      'shortcuts.set': true,
      'shortcuts.clear': true,
      'shortcuts.clear-all': true,
      'build.about.open': true,
      'about.check': true,
      'about.update': true,
      'about.toast.close': true,
      'preview.scenario.select': true,
      'preview.dialog.open': true,
      'preview.theme.toggle': true
    };
    qsa('[data-action]').forEach(function (btn) {
      var action = btn.getAttribute('data-action') || '';
      if (sessionBlocked && !allowWhenSessionBlocked[action]) {
        if (!btn.disabled) {
          btn.setAttribute('data-session-disabled', '1');
          btn.disabled = true;
        }
      } else if (!sessionBlocked && btn.getAttribute('data-session-disabled') === '1') {
        btn.removeAttribute('data-session-disabled');
        btn.disabled = false;
      }
    });
    var jobActions = [
      'build.job.configure', 'build.job.compile', 'build.job.flash', 'build.job.debug',
      'build.job.compile-flash', 'build.job.compile-flash-debug', 'build.job.test',
      'build.job.clean', 'build.elf.refresh', 'build.products.rescan'
    ];
    jobActions.forEach(function (name) {
      qsa('[data-action="' + name + '"]').forEach(function (btn) {
        btn.disabled = blocked;
      });
    });
    qsa('[data-action="build.job.stop"]').forEach(function (btn) {
      btn.disabled = !!(st.sessionLost || st.tokenMissing);
    });
    qsa('[data-action="app.shutdown"]').forEach(function (btn) {
      btn.disabled = !!(st.sessionLost || st.tokenMissing);
    });
    qsa('[data-action="env.toolchain.install"]').forEach(function (btn) {
      btn.disabled = !!(st.installing || st.sessionLost || st.tokenMissing);
    });
    qsa('[data-action="env.toolchain.cancel"]').forEach(function (btn) {
      btn.disabled = !st.installing;
    });
    qsa('[data-action="env.skills.sync"]').forEach(function (btn) {
      btn.disabled = !!(st.skills && st.skills.running || st.sessionLost || st.tokenMissing);
    });
    qsa('[data-action="env.refresh"]').forEach(function (btn) {
      btn.disabled = !!(st.envLoading || st.sessionLost || st.tokenMissing);
    });
  }

  /* ---------------- 确认对话框 / 错误提示 / 本地日志 ---------------- */
  function confirmDialog(title, message) {
    return new Promise(function (resolve) {
      if (typeof global.document === 'undefined') {
        resolve(false);
        return;
      }
      var dlg = document.createElement('dialog');
      dlg.className = 'ui-dialog ui-dialog--medium';
      var form = document.createElement('div');
      form.className = 'ui-dialog__form';
      var header = document.createElement('div');
      header.className = 'ui-dialog__header';
      var titleNode = document.createElement('h2');
      titleNode.className = 'ui-dialog__title';
      titleNode.textContent = String(title || '');
      header.appendChild(titleNode);
      var body = document.createElement('div');
      body.className = 'ui-dialog__body';
      var textNode = document.createElement('p');
      textNode.className = 'confirm-message';
      textNode.textContent = String(message || '');
      body.appendChild(textNode);
      var footer = document.createElement('div');
      footer.className = 'ui-dialog__footer';
      var cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'ui-btn';
      cancelBtn.textContent = t('common.dialog.cancel');
      var okBtn = document.createElement('button');
      okBtn.type = 'button';
      okBtn.className = 'ui-btn ui-btn--primary';
      okBtn.textContent = t('common.dialog.confirm');
      footer.appendChild(cancelBtn);
      footer.appendChild(okBtn);
      form.appendChild(header);
      form.appendChild(body);
      form.appendChild(footer);
      dlg.appendChild(form);
      if (typeof dlg.showModal !== 'function') {
        resolve(!!global.confirm(String(title || '') + '\n\n' + String(message || '')));
        return;
      }
      var settled = false;
      function finish(value) {
        if (settled) {
          return;
        }
        settled = true;
        try {
          if (dlg.open) {
            dlg.close();
          }
        } catch (err) { /* 忽略 */ }
        if (dlg.parentNode) {
          dlg.parentNode.removeChild(dlg);
        }
        resolve(value);
      }
      cancelBtn.addEventListener('click', function () { finish(false); }, false);
      okBtn.addEventListener('click', function () { finish(true); }, false);
      dlg.addEventListener('cancel', function (event) {
        event.preventDefault();
        finish(false);
      }, false);
      document.body.appendChild(dlg);
      try {
        dlg.showModal();
      } catch (err) {
        finish(false);
      }
    });
  }

  /* 通用多选一对话框（返回选中 value 或 null）；用于三选冲突/未保存/冲突覆盖等 */
  function chooseDialog(title, message, options) {
    return new Promise(function (resolve) {
      if (typeof global.document === 'undefined') {
        resolve(null);
        return;
      }
      var dlg = document.createElement('dialog');
      dlg.className = 'ui-dialog ui-dialog--medium';
      var form = document.createElement('div');
      form.className = 'ui-dialog__form';
      var header = document.createElement('div');
      header.className = 'ui-dialog__header';
      var titleNode = document.createElement('h2');
      titleNode.className = 'ui-dialog__title';
      titleNode.textContent = String(title || '');
      header.appendChild(titleNode);
      var body = document.createElement('div');
      body.className = 'ui-dialog__body';
      var textNode = document.createElement('p');
      textNode.className = 'confirm-message';
      textNode.textContent = String(message || '');
      body.appendChild(textNode);
      var footer = document.createElement('div');
      footer.className = 'ui-dialog__footer';
      var buttons = [];
      (options || []).forEach(function (option) {
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'ui-btn' + (option.kind === 'primary' ? ' ui-btn--primary' :
          (option.kind === 'danger' ? ' ui-btn--danger' : ''));
        btn.textContent = String(option.label || option.value || '');
        btn.addEventListener('click', function () { finish(option.value); }, false);
        footer.appendChild(btn);
        buttons.push(btn);
      });
      form.appendChild(header);
      form.appendChild(body);
      form.appendChild(footer);
      dlg.appendChild(form);
      if (typeof dlg.showModal !== 'function') {
        var fallback = null;
        (options || []).some(function (option) {
          if (global.confirm(String(title || '') + '\n\n' + String(message || '') + '\n\n' + option.label)) {
            fallback = option.value;
            return true;
          }
          return false;
        });
        resolve(fallback);
        return;
      }
      var settled = false;
      function finish(value) {
        if (settled) {
          return;
        }
        settled = true;
        try {
          if (dlg.open) {
            dlg.close();
          }
        } catch (err) { /* 忽略 */ }
        if (dlg.parentNode) {
          dlg.parentNode.removeChild(dlg);
        }
        resolve(value === undefined ? null : value);
      }
      dlg.addEventListener('cancel', function (event) {
        event.preventDefault();
        finish(null);
      }, false);
      document.body.appendChild(dlg);
      try {
        dlg.showModal();
      } catch (err) {
        finish(null);
      }
    });
  }

  /* 信息/错误提示对话框（单个「关闭/确定」按钮），返回 Promise<void> */
  function alertDialog(title, message) {
    return new Promise(function (resolve) {
      if (typeof global.document === 'undefined') {
        resolve();
        return;
      }
      var dlg = document.createElement('dialog');
      dlg.className = 'ui-dialog ui-dialog--medium';
      var form = document.createElement('div');
      form.className = 'ui-dialog__form';
      var header = document.createElement('div');
      header.className = 'ui-dialog__header';
      var titleNode = document.createElement('h2');
      titleNode.className = 'ui-dialog__title';
      titleNode.textContent = String(title || '');
      header.appendChild(titleNode);
      var body = document.createElement('div');
      body.className = 'ui-dialog__body';
      var textNode = document.createElement('p');
      textNode.className = 'confirm-message';
      textNode.textContent = String(message || '');
      body.appendChild(textNode);
      var footer = document.createElement('div');
      footer.className = 'ui-dialog__footer';
      var okBtn = document.createElement('button');
      okBtn.type = 'button';
      okBtn.className = 'ui-btn ui-btn--primary';
      okBtn.textContent = t('common.dialog.confirm');
      footer.appendChild(okBtn);
      form.appendChild(header);
      form.appendChild(body);
      form.appendChild(footer);
      dlg.appendChild(form);
      if (typeof dlg.showModal !== 'function') {
        if (typeof global.alert === 'function') {
          global.alert(String(title || '') + '\n\n' + String(message || ''));
        }
        resolve();
        return;
      }
      var settled = false;
      function finish() {
        if (settled) {
          return;
        }
        settled = true;
        try {
          if (dlg.open) {
            dlg.close();
          }
        } catch (err) { /* 忽略 */ }
        if (dlg.parentNode) {
          dlg.parentNode.removeChild(dlg);
        }
        resolve();
      }
      okBtn.addEventListener('click', finish, false);
      dlg.addEventListener('cancel', function (event) {
        event.preventDefault();
        finish();
      }, false);
      document.body.appendChild(dlg);
      try {
        dlg.showModal();
      } catch (err) {
        finish();
      }
    });
  }

  /* 单行输入对话框：返回输入字符串或 null（取消） */
  function promptDialog(title, message, initialValue) {
    return new Promise(function (resolve) {
      if (typeof global.document === 'undefined') {
        resolve(null);
        return;
      }
      var dlg = document.createElement('dialog');
      dlg.className = 'ui-dialog ui-dialog--medium';
      var form = document.createElement('div');
      form.className = 'ui-dialog__form';
      var header = document.createElement('div');
      header.className = 'ui-dialog__header';
      var titleNode = document.createElement('h2');
      titleNode.className = 'ui-dialog__title';
      titleNode.textContent = String(title || '');
      header.appendChild(titleNode);
      var body = document.createElement('div');
      body.className = 'ui-dialog__body';
      var textNode = document.createElement('p');
      textNode.className = 'confirm-message';
      textNode.textContent = String(message || '');
      var input = document.createElement('input');
      input.type = 'text';
      input.className = 'ui-input';
      input.autocomplete = 'off';
      input.value = initialValue == null ? '' : String(initialValue);
      var field = document.createElement('div');
      field.className = 'ui-field';
      field.appendChild(textNode);
      field.appendChild(input);
      body.appendChild(field);
      var footer = document.createElement('div');
      footer.className = 'ui-dialog__footer';
      var cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'ui-btn';
      cancelBtn.textContent = t('common.dialog.cancel');
      var okBtn = document.createElement('button');
      okBtn.type = 'button';
      okBtn.className = 'ui-btn ui-btn--primary';
      okBtn.textContent = t('common.dialog.confirm');
      footer.appendChild(cancelBtn);
      footer.appendChild(okBtn);
      form.appendChild(header);
      form.appendChild(body);
      form.appendChild(footer);
      dlg.appendChild(form);
      if (typeof dlg.showModal !== 'function') {
        var answer = typeof global.prompt === 'function'
          ? global.prompt(String(title || '') + '\n\n' + String(message || ''), input.value) : null;
        resolve(answer);
        return;
      }
      var settled = false;
      function finish(value) {
        if (settled) {
          return;
        }
        settled = true;
        try {
          if (dlg.open) {
            dlg.close();
          }
        } catch (err) { /* 忽略 */ }
        if (dlg.parentNode) {
          dlg.parentNode.removeChild(dlg);
        }
        resolve(value);
      }
      cancelBtn.addEventListener('click', function () { finish(null); }, false);
      okBtn.addEventListener('click', function () { finish(input.value); }, false);
      input.addEventListener('keydown', function (event) {
        if (event.key === 'Enter') {
          event.preventDefault();
          finish(input.value);
        }
      }, false);
      dlg.addEventListener('cancel', function (event) {
        event.preventDefault();
        finish(null);
      }, false);
      document.body.appendChild(dlg);
      try {
        dlg.showModal();
        if (typeof input.focus === 'function') {
          input.focus();
          if (typeof input.select === 'function') {
            input.select();
          }
        }
      } catch (err) {
        finish(null);
      }
    });
  }

  /* 多字段表单对话框：fields=[{key,label,value,placeholder}]，返回对象或 null */
  function formDialog(title, fields, okLabel) {
    return new Promise(function (resolve) {
      if (typeof global.document === 'undefined') {
        resolve(null);
        return;
      }
      var dlg = document.createElement('dialog');
      dlg.className = 'ui-dialog ui-dialog--medium';
      var form = document.createElement('div');
      form.className = 'ui-dialog__form';
      var header = document.createElement('div');
      header.className = 'ui-dialog__header';
      var titleNode = document.createElement('h2');
      titleNode.className = 'ui-dialog__title';
      titleNode.textContent = String(title || '');
      header.appendChild(titleNode);
      var body = document.createElement('div');
      body.className = 'ui-dialog__body';
      var stack = document.createElement('div');
      stack.className = 'dialog-form-stack';
      var inputs = {};
      (fields || []).forEach(function (field) {
        var wrap = document.createElement('div');
        wrap.className = 'ui-field';
        var label = document.createElement('label');
        label.className = 'ui-field__label';
        label.textContent = String(field.label || field.key || '');
        var input = document.createElement('input');
        input.type = 'text';
        input.className = 'ui-input';
        input.autocomplete = 'off';
        input.value = field.value == null ? '' : String(field.value);
        if (field.placeholder) {
          input.placeholder = String(field.placeholder);
        }
        wrap.appendChild(label);
        wrap.appendChild(input);
        stack.appendChild(wrap);
        inputs[field.key] = input;
      });
      body.appendChild(stack);
      var footer = document.createElement('div');
      footer.className = 'ui-dialog__footer';
      var cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'ui-btn';
      cancelBtn.textContent = t('common.dialog.cancel');
      var okBtn = document.createElement('button');
      okBtn.type = 'button';
      okBtn.className = 'ui-btn ui-btn--primary';
      okBtn.textContent = okLabel || t('common.dialog.confirm');
      footer.appendChild(cancelBtn);
      footer.appendChild(okBtn);
      form.appendChild(header);
      form.appendChild(body);
      form.appendChild(footer);
      dlg.appendChild(form);
      if (typeof dlg.showModal !== 'function') {
        resolve(null);
        return;
      }
      var settled = false;
      function finish(values) {
        if (settled) {
          return;
        }
        settled = true;
        try {
          if (dlg.open) {
            dlg.close();
          }
        } catch (err) { /* 忽略 */ }
        if (dlg.parentNode) {
          dlg.parentNode.removeChild(dlg);
        }
        resolve(values);
      }
      function collect() {
        var result = {};
        Object.keys(inputs).forEach(function (key) {
          result[key] = inputs[key].value;
        });
        return result;
      }
      cancelBtn.addEventListener('click', function () { finish(null); }, false);
      okBtn.addEventListener('click', function () { finish(collect()); }, false);
      dlg.addEventListener('cancel', function (event) {
        event.preventDefault();
        finish(null);
      }, false);
      document.body.appendChild(dlg);
      try {
        dlg.showModal();
        var keys = Object.keys(inputs);
        if (keys.length && typeof inputs[keys[0]].focus === 'function') {
          inputs[keys[0]].focus();
        }
      } catch (err) {
        finish(null);
      }
    });
  }

  /* 只读文本预览对话框（用于 CMake 注入预览等），返回 Promise<void> */
  function showTextDialog(title, text) {
    return new Promise(function (resolve) {
      if (typeof global.document === 'undefined') {
        resolve();
        return;
      }
      var dlg = document.createElement('dialog');
      dlg.className = 'ui-dialog ui-dialog--wide';
      var form = document.createElement('div');
      form.className = 'ui-dialog__form';
      var header = document.createElement('div');
      header.className = 'ui-dialog__header';
      var titleNode = document.createElement('h2');
      titleNode.className = 'ui-dialog__title';
      titleNode.textContent = String(title || '');
      header.appendChild(titleNode);
      var body = document.createElement('div');
      body.className = 'ui-dialog__body';
      var pre = document.createElement('pre');
      pre.className = 'dialog-preview dialog-preview--tall';
      pre.textContent = String(text == null ? '' : text);
      body.appendChild(pre);
      var footer = document.createElement('div');
      footer.className = 'ui-dialog__footer';
      var okBtn = document.createElement('button');
      okBtn.type = 'button';
      okBtn.className = 'ui-btn ui-btn--primary';
      okBtn.textContent = t('common.dialog.close');
      footer.appendChild(okBtn);
      form.appendChild(header);
      form.appendChild(body);
      form.appendChild(footer);
      dlg.appendChild(form);
      if (typeof dlg.showModal !== 'function') {
        resolve();
        return;
      }
      var settled = false;
      function finish() {
        if (settled) {
          return;
        }
        settled = true;
        try {
          if (dlg.open) {
            dlg.close();
          }
        } catch (err) { /* 忽略 */ }
        if (dlg.parentNode) {
          dlg.parentNode.removeChild(dlg);
        }
        resolve();
      }
      okBtn.addEventListener('click', finish, false);
      dlg.addEventListener('cancel', function (event) {
        event.preventDefault();
        finish();
      }, false);
      document.body.appendChild(dlg);
      try {
        dlg.showModal();
      } catch (err) {
        finish();
      }
    });
  }

  function showError(err, fallbackKey) {
    if (!err) {
      return;
    }
    var st = stateApi.get();
    if (err.status === 401 || err.code === 'token_missing' || err.code === 'token_invalid' ||
      err.code === 'forbidden_host' || err.code === 'forbidden_origin') {
      /* 会话类错误由 api.onSessionLost 统一处理，避免重复提示 */
      return;
    }
    if (st.sessionLost) {
      return;
    }
    var code = err.code || '';
    var message = '';
    if (code === 'network_error') {
      /* 网络层异常（含浏览器原文 Failed to fetch）统一显示本地服务连接提示，
         不把英文异常直接弹给用户；原始 cause 在 err.details 里。 */
      message = t('error.network');
    } else {
      message = err.message || (fallbackKey ? t(fallbackKey) : '');
      if (!message) {
        if (err.status) {
          message = tf('error.http', { status: err.status });
        } else {
          message = t('error.unknown');
        }
      }
    }
    var warn = code === 'busy' || code === 'install_busy' || code === 'skills_busy' ||
      code === 'git_busy' || code === 'clipboard_empty' || code === 'no_target';
    var now = Date.now();
    if (lastToast.text !== message || now - lastToast.at > 1500) {
      UI.toast(warn ? 'warn' : 'error', message);
      lastToast = { text: message, at: now };
    }
    if (logApi()) {
      logApi().appendLocal(message, warn ? 'warn' : 'err');
    }
  }

  function localLog(key, vars, kind) {
    if (!logApi()) {
      return;
    }
    var text = vars ? tf(key, vars) : t(key);
    logApi().appendLocal(text, kind || 'info');
  }

  function appendLogText(text, kind) {
    if (!logApi()) {
      return;
    }
    logApi().appendLocal(String(text == null ? '' : text), kind || 'info');
  }

  /* ---------------- 日志工具条动作 ---------------- */
  function clearLog() {
    if (logApi()) {
      logApi().clear();
    }
    renderStatus();
  }

  function copyCommand() {
    var st = stateApi.get();
    if (!st.lastCommand) {
      UI.toast('info', t('common.log.noCommand'));
      localLog('common.log.noCommand', null, 'info');
      return;
    }
    UI.copyText(st.lastCommand).then(function (ok) {
      UI.toast(ok ? 'success' : 'error', t(ok ? 'common.log.copiedCommand' : 'common.copyFailed'));
    });
  }

  function copyLog() {
    var text = logApi() ? logApi().getText() : '';
    if (!String(text || '').trim()) {
      UI.toast('info', t('common.log.empty'));
      localLog('common.log.empty', null, 'info');
      return;
    }
    var lines = String(text).split('\n').length;
    UI.copyText(text).then(function (ok) {
      UI.toast(ok ? 'success' : 'error',
        t(ok ? 'common.log.copiedAll' : 'common.copyFailed').replace('{lines}', String(lines)));
    });
  }

  function openPath(target, path, line) {
    if (isMock()) {
      UI.toast('info', t('common.phase1.placeholder'));
      return;
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    var payload = { target: target };
    if (path) {
      payload.path = path;
    }
    if (line) {
      payload.line = Number(line);
    }
    api().call('open', payload).then(function (res) {
      if (res && res.launched === false) {
        UI.toast('warn', res.message || t('common.open.failed'));
      }
    }, function (err) {
      showError(err);
    });
  }

  function openLogDir() {
    openPath('log_dir', null, null);
  }

  function openDiag(ctx) {
    var node = ctx && ctx.element;
    if (!node) {
      return;
    }
    var path = node.getAttribute('data-path') || '';
    var line = Number(node.getAttribute('data-line') || 0);
    if (!path || !(line > 0)) {
      return;
    }
    openPath('editor', path, line);
  }

  function shutdown() {
    if (isMock()) {
      UI.toast('info', t('common.phase1.placeholder'));
      return;
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    api().call('shutdown', {}).then(function () {
      if (api().stop) {
        api().stop();
      }
      st.busy = false;
      st.installing = false;
      st.connection = 'disconnected';
      st.status.text = t('log.shutdown');
      st.status.textKey = '';
      renderConnection();
      renderStatus();
      updateControls();
      UI.toast('success', t('app.shutdown.done'));
      global.setTimeout(function () {
        try {
          if (typeof global.close === 'function') {
            global.close();
          }
        } catch (err) { /* 浏览器可能不允许关闭非脚本打开的窗口 */ }
      }, 250);
    }, function (err) {
      showError(err, 'app.shutdown.failed');
    });
  }

  /* ---------------- 会话失效 / token 缺失 ---------------- */
  function handleTokenMissing() {
    var st = stateApi.get();
    st.tokenMissing = true;
    st.connection = 'no_token';
    st.status.text = t('app.connection.no_token');
    st.status.textKey = '';
    renderConnection();
    renderStatus();
    updateControls();
    if (logApi()) {
      logApi().appendLocal(t('app.token.missing'), 'err');
    }
    UI.toast('error', t('app.token.missing'), { timeout: 0 });
  }

  function handleSessionLost() {
    var st = stateApi.get();
    if (st.sessionLost) {
      return;
    }
    st.sessionLost = true;
    st.busy = false;
    st.installing = false;
    st.connection = 'expired';
    st.status.text = t('status.sessionLost');
    st.status.textKey = '';
    renderConnection();
    renderStatus();
    updateControls();
    if (logApi()) {
      logApi().appendLocal(t('app.session.lost'), 'err');
    }
    UI.toast('error', t('app.session.lost'), { timeout: 0 });
  }

  function handleConnectionChange(next) {
    stateApi.set({ connection: next || 'disconnected' });
    renderConnection();
  }

  /* ---------------- bootstrap / products.reload / settings ---------------- */
  function applyBootstrap(data, options) {
    var opts = options || {};
    var st = stateApi.get();
    var d = data && typeof data === 'object' ? data : {};
    st.bootstrap = d;
    st.data = d;
    st.serverState = d.state && typeof d.state === 'object' ? d.state : {};
    st.products = Array.isArray(d.products) ? d.products : [];
    st.problems = Array.isArray(d.problems) ? d.problems : [];
    st.discovered = Array.isArray(d.discovered) ? d.discovered : [];
    var pm = d.product_manager && typeof d.product_manager === 'object' ? d.product_manager : {};
    st.productManagerRecords = Array.isArray(pm.records) ? pm.records : [];
    st.productManagerPending = Array.isArray(pm.pending) ? pm.pending : [];
    st.productRecords = st.productManagerRecords.map(function (record) {
      return {
        id: record.id || '',
        kind: record.kind || '',
        path: record.path || '',
        note: record.note || ''
      };
    });
    st.ui = d.ui && typeof d.ui === 'object' ? d.ui : { dev: false, version: '' };

    var oldProduct = st.selectedProductId;
    var oldPreset = st.selectedPreset;
    var oldPresets = (st.selectedPresets || []).slice();
    var oldElf = st.selectedElf;

    var sel = d.selection && typeof d.selection === 'object' ? d.selection : {};
    var productIds = st.products.map(function (item) { return item.id; });
    var chosenProduct = '';
    if (opts.preserveSelection && oldProduct && productIds.indexOf(oldProduct) >= 0) {
      chosenProduct = oldProduct;
    } else if (sel.product && productIds.indexOf(sel.product) >= 0) {
      chosenProduct = sel.product;
    } else if (productIds.length) {
      chosenProduct = productIds[0];
    }
    var product = productById(st.products, chosenProduct);
    var entries = product && Array.isArray(product.entries) ? product.entries : [];
    var presetIds = entries.map(function (item) { return item.preset; });
    var wantedPreset = '';
    var serverEntry = st.serverState.entries && st.serverState.entries[chosenProduct];
    if (opts.preserveSelection && oldProduct === chosenProduct &&
      oldPreset && presetIds.indexOf(oldPreset) >= 0) {
      /* 保留当前用户选择优先于后端 state 里的旧值，避免后台刷新打断/回退点击 */
      wantedPreset = oldPreset;
    } else if (chosenProduct === sel.product && sel.preset && presetIds.indexOf(sel.preset) >= 0) {
      wantedPreset = sel.preset;
    } else if (serverEntry && presetIds.indexOf(serverEntry) >= 0) {
      wantedPreset = serverEntry;
    } else if (presetIds.length) {
      wantedPreset = presetIds[0];
    }
    var preservedMulti = [];
    if (opts.preserveSelection && oldProduct === chosenProduct) {
      preservedMulti = oldPresets.filter(function (preset) {
        return presetIds.indexOf(preset) >= 0;
      });
    }
    if (wantedPreset && preservedMulti.indexOf(wantedPreset) < 0) {
      preservedMulti.push(wantedPreset);
    }
    if (!preservedMulti.length && wantedPreset) {
      preservedMulti = [wantedPreset];
    }
    var oldAnchor = st.entryAnchor;
    st.selectedProductId = chosenProduct;
    st.entries = entries;
    st.selectedPreset = wantedPreset;
    st.selectedPresets = preservedMulti;
    st.entryAnchor = (opts.preserveSelection && oldProduct === chosenProduct &&
      typeof oldAnchor === 'number' && oldAnchor >= 0 && oldAnchor < entries.length)
      ? oldAnchor : presetIds.indexOf(wantedPreset);
    var entry = entryOf(product, wantedPreset);
    st.elfs = entry && Array.isArray(entry.elfs) ? entry.elfs : [];
    var paths = elfPaths(st.elfs);
    if (opts.preserveSelection && oldProduct === chosenProduct && oldElf && paths.indexOf(oldElf) >= 0) {
      st.selectedElf = oldElf;
    } else if (sel.elf && paths.indexOf(sel.elf) >= 0) {
      st.selectedElf = sel.elf;
    } else if (st.selectedElf && paths.indexOf(st.selectedElf) >= 0) {
      st.selectedElf = st.selectedElf;
    } else {
      st.selectedElf = paths[0] || '';
    }

    var activeBind = document.activeElement && document.activeElement.getAttribute
      ? (document.activeElement.getAttribute('data-bind') || '') : '';
    var editingProbe = activeBind.indexOf('probe.') === 0;
    var sameSelection = opts.preserveSelection && oldProduct === chosenProduct &&
      oldPreset === wantedPreset;
    if (!editingProbe && !sameSelection) {
      /* 切换产品或目标时按 selection.debug 回填探针；同选择的后台刷新保留当前
         编辑值，避免 products_changed 刷新与探针保存请求竞争时回退用户输入 */
      if (sel.product === chosenProduct && sel.preset === wantedPreset && sel.debug) {
        st.probe = probeFromBootstrapDebug(sel.debug);
      } else {
        st.probe = probeFallback(product, wantedPreset, st.serverState);
      }
    }

    var fp = st.serverState.firmware_packet && typeof st.serverState.firmware_packet === 'object'
      ? st.serverState.firmware_packet : {};
    var packetEnabled = fp.enabled === undefined ? true : !!fp.enabled;
    var packetRoot = fp.root ? String(fp.root) : '';
    var packetBox = el('ui-build-packet-enabled');
    var packetInput = el('ui-build-packet-root');
    if (!opts.preserveSelection) {
      st.packet.enabled = packetEnabled;
      st.packet.root = packetRoot;
    } else {
      if (document.activeElement !== packetInput) {
        st.packet.root = packetRoot;
      }
      if (document.activeElement !== packetBox) {
        st.packet.enabled = packetEnabled;
      }
    }

    if (d.env && typeof d.env === 'object') {
      var envView = views().env;
      st.env = envView && envView.normalizeEnv ? envView.normalizeEnv(d.env) : copyObj(d.env);
    }
    if (d.jobs && typeof d.jobs === 'object') {
      st.busy = !!d.jobs.busy;
      st.currentJob = d.jobs.current && typeof d.jobs.current === 'object' ? d.jobs.current : null;
    }
    st.installing = !!d.installing;
    if (d.skills && typeof d.skills === 'object') {
      st.skills = { running: !!d.skills.running, last: d.skills.last || '' };
    }
    if (Array.isArray(d.generated_presets) && (sel.product === chosenProduct || !opts.preserveSelection)) {
      st.generatedPresets = d.generated_presets;
    } else if (!opts.preserveSelection) {
      st.generatedPresets = [];
    } else if (oldProduct !== chosenProduct) {
      st.generatedPresets = [];
    }

    /* web_ui 面板偏好（只增不改旧 schema）：最后页签 / CMake 子页签等 */
    var webUi = st.serverState.web_ui && typeof st.serverState.web_ui === 'object'
      ? copyObj(st.serverState.web_ui) : {};
    if (!opts.preserveSelection || !st.webUi || !Object.keys(st.webUi).length) {
      st.webUi = webUi;
    } else {
      Object.keys(webUi).forEach(function (key) {
        if (st.webUi[key] === undefined) {
          st.webUi[key] = webUi[key];
        }
      });
    }
    /* 2b 视图状态保留（不在此重置）；由 views/*.onProductsChanged 负责刷新 */
    if (views().shortcuts && views().shortcuts.syncFromServerState) {
      views().shortcuts.syncFromServerState(st.serverState);
    }

    if (!opts.preserveSelection && !st.busy && !st.installing) {
      st.status.text = tf('status.readyProducts', { count: st.products.length });
      st.status.textKey = '';
    }

    if (opts.initial && logApi()) {
      st.problems.forEach(function (item) {
        logApi().appendLocal(tf('log.problems', { item: item }), 'warn');
      });
      if (st.problems.length && !st.products.length) {
        logApi().appendLocal(t('log.noProducts'), 'err');
      }
    }
  }

  function applyReloadResult(res) {
    if (!res || typeof res !== 'object') {
      return;
    }
    var st = stateApi.get();
    if (Array.isArray(res.products)) {
      st.products = res.products;
    }
    if (Array.isArray(res.problems)) {
      st.problems = res.problems;
    } else if (Array.isArray(res.issues)) {
      st.problems = res.issues;
    }
    if (Array.isArray(res.discovered)) {
      st.discovered = res.discovered;
    }
    if (Array.isArray(res.records)) {
      st.productManagerRecords = res.records;
      st.productRecords = res.records.map(function (record) {
        return {
          id: record.id || '',
          kind: record.kind || '',
          path: record.path || '',
          note: record.note || ''
        };
      });
    }
    var productIds = st.products.map(function (item) { return item.id; });
    var chosenProduct = st.selectedProductId;
    if (!chosenProduct || productIds.indexOf(chosenProduct) < 0) {
      var sel = (st.bootstrap && st.bootstrap.selection) || {};
      if (sel.product && productIds.indexOf(sel.product) >= 0) {
        chosenProduct = sel.product;
      } else {
        chosenProduct = productIds[0] || '';
      }
      st.selectedProductId = chosenProduct;
    }
    var product = productById(st.products, chosenProduct);
    var entries = product && Array.isArray(product.entries) ? product.entries : [];
    var presetIds = entries.map(function (item) { return item.preset; });
    var preset = st.selectedPreset;
    if (!preset || presetIds.indexOf(preset) < 0) {
      var serverEntry = st.serverState.entries && st.serverState.entries[chosenProduct];
      if (serverEntry && presetIds.indexOf(serverEntry) >= 0) {
        preset = serverEntry;
      } else {
        preset = presetIds[0] || '';
      }
      st.selectedPreset = preset;
    }
    st.entries = entries;
    st.selectedPresets = (st.selectedPresets || []).filter(function (item) {
      return presetIds.indexOf(item) >= 0;
    });
    if (!st.selectedPresets.length && preset) {
      st.selectedPresets = [preset];
    }
    st.entryAnchor = presetIds.indexOf(preset);
    var entry = entryOf(product, preset);
    st.elfs = entry && Array.isArray(entry.elfs) ? entry.elfs : [];
    st.selectedElf = pickElfValue(st.selectedElf, st.elfs);
    if (!st.busy && !st.installing) {
      st.status.text = tf('status.readyProducts', { count: st.products.length });
      st.status.textKey = '';
    }
  }

  function pickElfValue(preferred, elfs) {
    var paths = elfPaths(elfs);
    if (preferred && paths.indexOf(preferred) >= 0) {
      return preferred;
    }
    return paths[0] || '';
  }

  /* 通知各 2b 视图：bootstrap/products 刷新后刷新页面上下文与已打开的模态 */
  function notifyViewsProductsChanged() {
    var v = views();
    ['vscode', 'cmake', 'products', 'artifacts', 'merge', 'git', 'shortcuts'].forEach(function (name) {
      var view = v[name];
      if (view && typeof view.onProductsChanged === 'function') {
        try {
          view.onProductsChanged();
        } catch (err) {
          if (global.console && console.error) {
            console.error('[build-gui] onProductsChanged error:', name, err);
          }
        }
      }
    });
  }

  function refreshBootstrap(options) {
    var opts = options || {};
    var st = stateApi.get();
    if (st.bootstrapRefreshing) {
      st.pendingBootstrapRefresh = true;
      return st.bootstrapRefreshing;
    }
    var payload = {};
    if (st.selectedProductId) {
      payload.product = st.selectedProductId;
    }
    var promise = api().call('bootstrap', payload).then(function (data) {
      try {
        applyBootstrap(data, { preserveSelection: opts.preserveSelection !== false, initial: false });
        renderAll();
        renderStatus();
        renderConnection();
        updateControls();
        notifyViewsProductsChanged();
        if (st.pendingBootstrapRefresh) {
          st.pendingBootstrapRefresh = false;
          st.bootstrapRefreshing = null;
          return refreshBootstrap(opts);
        }
        st.bootstrapRefreshing = null;
        return data;
      } catch (applyErr) {
        st.bootstrapRefreshing = null;
        throw applyErr;
      }
    }, function (err) {
      st.bootstrapRefreshing = null;
      if (opts.logErrors !== false) {
        showError(err);
      }
      throw err;
    });
    st.bootstrapRefreshing = promise;
    return promise;
  }

  function ensureSettings(force) {
    var st = stateApi.get();
    if (st.settings && !force) {
      return Promise.resolve(st.settings);
    }
    if (st.settingsPromise && !force) {
      return st.settingsPromise;
    }
    var payload = {};
    if (st.selectedProductId) {
      payload.product = st.selectedProductId;
    }
    var promise = api().call('settings.get', payload).then(function (res) {
      try {
        st.settings = res && res.settings && typeof res.settings === 'object' ? res.settings : {};
        if (st.settings.firmware_packet && typeof st.settings.firmware_packet === 'object') {
          st.packet.effectiveRoot = st.settings.firmware_packet.effective_root || '';
        }
        st.settingsActions = res && Array.isArray(res.actions) ? res.actions : [];
        st.settingsShortcutsReserved = res && Array.isArray(res.shortcuts_reserved)
          ? res.shortcuts_reserved : [];
        st.settingsPromise = null;
        return st.settings;
      } catch (applyErr) {
        st.settingsPromise = null;
        throw applyErr;
      }
    }, function (err) {
      st.settingsPromise = null;
      if (force) {
        showError(err);
      }
      throw err;
    });
    st.settingsPromise = promise;
    return promise;
  }

  /* ---------------- web_ui 面板偏好（最后页签 / CMake 子页签） ---------------- */
  function persistWebUi(key, value) {
    var st = stateApi.get();
    if (st.mode !== 'app' || isMock() || st.sessionLost || st.tokenMissing || !st.booted) {
      return;
    }
    var webUi = st.webUi && typeof st.webUi === 'object' ? copyObj(st.webUi) : {};
    if (webUi[key] === value) {
      return;
    }
    webUi[key] = value;
    st.webUi = webUi;
    api().call('settings.set', { web_ui: webUi }).then(function (res) {
      var st2 = stateApi.get();
      if (res && res.settings && res.settings.web_ui && typeof res.settings.web_ui === 'object') {
        st2.webUi = copyObj(res.settings.web_ui);
      }
      if (st2.settings) {
        st2.settings.web_ui = webUi;
      }
    }, function () {
      /* 面板偏好写盘失败不打扰用户 */
    });
  }

  function restoreWebUiPrefs() {
    var st = stateApi.get();
    var params = new URLSearchParams(global.location.search || '');
    if (!params.get('view') && st.webUi && st.webUi.activeView &&
      VIEWS.indexOf(st.webUi.activeView) >= 0 && st.activeView !== st.webUi.activeView) {
      showView(st.webUi.activeView);
    }
    if (st.webUi && typeof st.webUi.cmakeSubtab === 'string' &&
      ['edit', 'inject', 'cache'].indexOf(st.webUi.cmakeSubtab) >= 0 &&
      views().cmake && views().cmake.showCmakeSubtab) {
      views().cmake.showCmakeSubtab(st.webUi.cmakeSubtab);
    }
  }

  /* ---------------- SSE 事件处理 ---------------- */
  function jobTitle(kind) {
    var key = 'build.job.title.' + String(kind || '');
    var text = t(key);
    return text === key ? String(kind || '') : text;
  }

  function handleEvent(evt) {
    if (!evt || !evt.type) {
      return;
    }
    var payload = evt.payload && typeof evt.payload === 'object' ? evt.payload : {};
    switch (evt.type) {
      case 'log':
        if (logApi() && Array.isArray(payload.lines)) {
          logApi().appendLines(payload.lines);
        }
        break;
      case 'job_started':
        handleJobStarted(payload);
        break;
      case 'job_done':
        handleJobDone(payload);
        break;
      case 'progress':
        if (views().env && views().env.handleProgress) {
          views().env.handleProgress(payload);
        }
        break;
      case 'env':
        if (views().env && views().env.applyEnv) {
          views().env.applyEnv(payload);
        } else {
          stateApi.set({ env: payload });
        }
        break;
      case 'products_changed':
        handleProductsChanged(payload);
        break;
      case 'toolchain_done':
        handleToolchainDone(payload);
        break;
      case 'skills_done':
        handleSkillsDone(payload);
        break;
      case 'git_done':
        handleGitDone(payload);
        break;
      case 'merge_flash_done':
        handleMergeFlashDone(payload);
        break;
      case 'error':
        handleErrorEvent(payload);
        break;
      case 'reload':
        handleReloadEvent(payload);
        break;
      default:
        break;
    }
  }

  function handleJobStarted(payload) {
    var st = stateApi.get();
    st.busy = true;
    st.currentJob = {
      job_id: payload.job_id || '',
      kind: payload.kind || '',
      product: payload.product || '',
      preset: payload.preset || '',
      started_at: payload.started_at || 0
    };
    st.status.errors = 0;
    st.status.warnings = 0;
    st.status.text = tf('status.jobRunning', { title: jobTitle(payload.kind) });
    st.status.textKey = '';
    renderStatus();
    updateControls();
  }

  function handleJobDone(payload) {
    var st = stateApi.get();
    st.lastFinishedJobId = payload.job_id || st.lastFinishedJobId || '';
    st.busy = false;
    st.currentJob = null;
    var rc = Number(payload.rc);
    if (!isFinite(rc)) {
      rc = 0;
    }
    var elapsed = Number(payload.elapsed);
    if (!isFinite(elapsed)) {
      elapsed = 0;
    }
    if (typeof payload.errors === 'number') {
      st.status.errors = payload.errors;
    }
    if (typeof payload.warnings === 'number') {
      st.status.warnings = payload.warnings;
    }
    var unchanged = !!payload.artifact_unchanged;
    var text;
    if (rc === 0) {
      text = tf('status.jobDone', { elapsed: elapsed.toFixed(1) });
      if (unchanged) {
        text += t('status.jobUnchangedSuffix');
      }
      if (logApi()) {
        logApi().ensureLine(tf('log.job.done', { elapsed: elapsed.toFixed(1) }), 'ok');
      }
    } else {
      text = tf('status.jobFailed', { rc: rc, elapsed: elapsed.toFixed(1) });
      if (logApi()) {
        logApi().ensureLine(tf('log.job.fail', { rc: rc, elapsed: elapsed.toFixed(1) }), 'err');
      }
    }
    st.status.text = text;
    st.status.textKey = '';
    if (unchanged && rc === 0 && logApi()) {
      var stamp = '';
      if (st.elfs && st.elfs.length && st.elfs[0] && st.elfs[0].mtime) {
        stamp = tf('log.job.unchangedStamp', { time: shortTime(st.elfs[0].mtime) });
      }
      logApi().ensureLine(tf('log.job.unchanged', { stamp: stamp }), 'info');
    }
    renderStatus();
    updateControls();
    /* cmake_cache_apply 的 extra.changes / merge_flash 的 extra.merge_flash 由各自视图处理 */
    if (views().cmake && views().cmake.onCacheJobDone) {
      views().cmake.onCacheJobDone(payload);
    }
    if (views().merge && views().merge.onJobDone) {
      views().merge.onJobDone(payload);
    }
    refreshBootstrap({ preserveSelection: true, reason: 'job_done', logErrors: false }).catch(function () {});
    if (st.pendingProductsChanged) {
      st.pendingProductsChanged = false;
      refreshBootstrap({ preserveSelection: true, reason: 'products_changed', logErrors: false }).catch(function () {});
    }
  }

  function handleProductsChanged() {
    var st = stateApi.get();
    if (st.busy || st.installing) {
      st.pendingProductsChanged = true;
      return;
    }
    if (st.bootstrapRefreshing) {
      st.pendingProductsChanged = true;
      return;
    }
    st.pendingProductsChanged = false;
    refreshBootstrap({ preserveSelection: true, reason: 'products_changed' }).catch(function () {});
  }

  function handleToolchainDone(payload) {
    var st = stateApi.get();
    st.lastFinishedInstallId = payload.install_id || st.lastFinishedInstallId || '';
    st.installing = false;
    st.install = st.install || {};
    st.install.percent = 0;
    st.install.indeterminate = false;
    st.install.text = '';
    var rc = Number(payload.rc);
    if (!isFinite(rc)) {
      rc = 1;
    }
    var logText = payload.message || (rc === 0 ? t('log.toolchainDone') :
      (rc === 3 ? t('log.toolchainCancelled') : t('log.toolchainFailed')));
    var logKind = rc === 0 ? 'ok' : (rc === 3 ? 'warn' : 'err');
    if (logApi()) {
      logApi().ensureLine(String(logText), logKind);
    }
    var statusText = rc === 0 ? t('status.installReady') :
      (rc === 3 ? t('status.installCancelled') : t('status.installFailed'));
    st.install.statusText = statusText;
    st.status.text = statusText;
    st.status.textKey = '';
    renderStatus();
    if (views().env && views().env.render) {
      views().env.render();
    }
    updateControls();
    if (st.pendingProductsChanged && !st.busy) {
      st.pendingProductsChanged = false;
      refreshBootstrap({ preserveSelection: true, reason: 'products_changed', logErrors: false }).catch(function () {});
    }
  }

  function handleSkillsDone(payload) {
    var st = stateApi.get();
    st.skills = st.skills || { running: false, last: '' };
    st.skills.running = false;
    var summary = payload.summary;
    if (!logApi()) {
      updateControls();
      return;
    }
    if (!summary) {
      logApi().ensureLine(t('log.skillsSkipped'), 'info');
    } else {
      var products = Array.isArray(summary.products) ? summary.products : [];
      var total = products.length;
      var ok = products.filter(function (item) {
        return Array.isArray(item) ? !!item[1] : !!item;
      }).length;
      var lockText = summary.lock_changed ? t('log.skillsLockChanged') : t('log.skillsLockSame');
      var installedText = summary.installed ? t('log.skillsInstalledYes') : t('log.skillsInstalledNo');
      var resolvedProducts = Array.isArray(summary.resolved_products) ? summary.resolved_products : [];
      var text = tf('log.skillsDone', {
        ok: ok,
        total: total,
        lock: lockText,
        installed: installedText
      });
      if (resolvedProducts.length) {
        text += tf('log.skillsResolvedProducts', { count: resolvedProducts.length });
      }
      var errors = Array.isArray(summary.errors) ? summary.errors : [];
      logApi().ensureLine(text, errors.length ? 'warn' : 'ok');
    }
    renderStatus();
    updateControls();
  }

  function handleGitDone(payload) {
    if (views().git && views().git.onGitDone) {
      views().git.onGitDone(payload);
      return;
    }
    var rc = Number(payload.rc);
    if (isFinite(rc) && rc !== 0) {
      showError({
        status: 0,
        code: 'git_error',
        message: payload.error || payload.title || ''
      });
    }
  }

  function handleMergeFlashDone(payload) {
    if (views().merge && views().merge.onFlashDone) {
      views().merge.onFlashDone(payload);
      return;
    }
    if (payload && payload.message) {
      UI.toast(payload.ok ? 'success' : 'warn', String(payload.message));
      if (logApi()) {
        logApi().appendLocal(String(payload.message), payload.ok ? 'ok' : 'warn');
      }
    }
  }

  function handleErrorEvent(payload) {
    var message = payload.message || payload.code || '';
    showError({
      status: 0,
      code: payload.code || 'server_error',
      message: message
    });
  }

  function handleReloadEvent(payload) {
    var reason = payload && payload.reason;
    if (reason === 'dev') {
      try {
        global.location.reload();
      } catch (err) { /* 忽略 */ }
      return;
    }
    if (reason === 'since_expired') {
      refreshBootstrap({ preserveSelection: true, reason: 'since_expired' }).catch(function () {});
      return;
    }
    refreshBootstrap({ preserveSelection: true, reason: reason || 'reload' }).catch(function () {});
  }

  /* ---------------- 启动顺序 ---------------- */
  function startBootSequence() {
    var st = stateApi.get();
    st.status.text = t('status.loading');
    st.status.textKey = '';
    renderStatus();
    renderConnection();
    api().call('bootstrap', {}).then(function (data) {
      applyBootstrap(data, { initial: true });
      renderAll();
      renderConnection();
      renderStatus();
      /* 启动顺序：bootstrap（纯读）→ products/reload 一次 → SSE + 心跳 */
      return api().call('products.reload', {}).then(function (reloadRes) {
        applyReloadResult(reloadRes);
        renderAll();
        renderConnection();
        renderStatus();
        updateControls();
        st.booted = true;
        notifyViewsProductsChanged();
        restoreWebUiPrefs();
      }, function (err) {
        showError(err);
      });
    }).then(function () {
      api().startEvents();
      api().startHeartbeat();
      ensureSettings().then(function (settings) {
        var st2 = stateApi.get();
        if (views().shortcuts && views().shortcuts.syncFromSettings) {
          views().shortcuts.syncFromSettings(settings, st2.settingsShortcutsReserved);
        }
        if (st2.webUi && st2.webUi.activeView) {
          /* settings 里的 web_ui 可能比 bootstrap.state 更新 */
          if (!new URLSearchParams(global.location.search || '').get('view')) {
            var viewName = st2.webUi.activeView;
            if (VIEWS.indexOf(viewName) >= 0 && stateApi.get().activeView !== viewName) {
              showView(viewName);
            }
          }
        }
      }).catch(function () {});
    }).catch(function (err) {
      if (err && (err.status === 401 || err.code === 'token_missing' ||
        err.code === 'token_invalid' || err.code === 'forbidden_host' ||
        err.code === 'forbidden_origin')) {
        return; /* handleSessionLost 已处理 */
      }
      showError(err);
      st.connection = 'disconnected';
      renderConnection();
      renderStatus();
      updateControls();
    });
  }

  /* ---------------- 产品重新扫描（POST /api/products/reload） ---------------- */
  function rescanProducts() {
    if (isMock()) {
      api().call('products.reload', {});
      UI.toast('info', t('common.phase1.placeholder'));
      return;
    }
    var st = stateApi.get();
    if (st.busy) {
      UI.toast('info', t('build.jobs.busy'));
      return;
    }
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    api().call('products.reload', {}).then(function (res) {
      applyReloadResult(res);
      renderAll();
      renderStatus();
      updateControls();
      notifyViewsProductsChanged();
      if (res && Array.isArray(res.changed_kinds) && res.changed_kinds.length) {
        UI.toast('success', t('common.saved'));
      }
    }, function (err) {
      showError(err);
    });
  }

  /* ---------------- 2b 静态骨架渲染（保持 Phase 1 结构） ---------------- */
  function renderVscode() {
    var st = stateApi.get();
    var vs = st.vscode || {};
    var products = vs.products || [];
    var select = el('ui-vscode-product-select');
    if (select) {
      select.textContent = '';
      products.forEach(function (product) {
        var option = document.createElement('option');
        option.value = product.id;
        option.textContent = product.name || product.id;
        select.appendChild(option);
      });
      if (vs.productId) {
        select.value = vs.productId;
      }
    }
    var variants = vs.variants || [];
    var body = el('ui-vscode-variants-body');
    if (body) {
      body.textContent = '';
      variants.forEach(function (variant) {
        var tr = document.createElement('tr');
        tr.appendChild(makeCell('variant', variant.variant));

        var tdProfile = document.createElement('td');
        tdProfile.setAttribute('data-column', 'profile');
        var profileSelect = document.createElement('select');
        profileSelect.className = 'cell-input';
        ['Debug', 'Release'].forEach(function (name) {
          var option = document.createElement('option');
          option.value = name;
          option.textContent = name;
          profileSelect.appendChild(option);
        });
        profileSelect.value = variant.profile || 'Debug';
        tdProfile.appendChild(profileSelect);
        tr.appendChild(tdProfile);

        var tdLevel = document.createElement('td');
        tdLevel.setAttribute('data-column', 'level');
        var levelSelect = document.createElement('select');
        levelSelect.className = 'cell-input';
        ['-O0', '-O1', '-O2', '-O3', '-Og', '-Os', '-Ofast'].forEach(function (name) {
          var option = document.createElement('option');
          option.value = name;
          option.textContent = name;
          levelSelect.appendChild(option);
        });
        levelSelect.value = variant.level || '-Og';
        tdLevel.appendChild(levelSelect);
        tr.appendChild(tdLevel);

        var tdCustom = document.createElement('td');
        tdCustom.setAttribute('data-column', 'custom');
        var customBtn = makeButton('vscode.variant.custom', 'vscode.custom', { variant: variant.variant });
        customBtn.title = t('vscode.customTitle');
        tdCustom.appendChild(customBtn);
        tr.appendChild(tdCustom);

        var tdRestore = document.createElement('td');
        tdRestore.setAttribute('data-column', 'restore');
        var restoreBtn = makeButton('vscode.variant.restore', 'vscode.restoreDefault', { variant: variant.variant });
        restoreBtn.title = t('vscode.restoreTitle');
        tdRestore.appendChild(restoreBtn);
        tr.appendChild(tdRestore);

        [['lto', 'lto', 'lto'], ['printf_float', 'printfFloat', 'printf_float'], ['attach', 'attach', 'attach']].forEach(function (spec) {
          var td = document.createElement('td');
          td.setAttribute('data-column', spec[2]);
          td.className = 'cell-check';
          var label = document.createElement('label');
          label.className = 'ui-check';
          var input = document.createElement('input');
          input.type = 'checkbox';
          input.className = 'ui-checkbox';
          input.checked = !!variant[spec[1]];
          input.setAttribute('data-role', 'vscode-' + spec[2]);
          input.setAttribute('data-variant', variant.variant || '');
          label.appendChild(input);
          td.appendChild(label);
          tr.appendChild(td);
        });

        var tdNote = document.createElement('td');
        tdNote.setAttribute('data-column', 'note');
        tdNote.className = 'ui-muted';
        tdNote.textContent = variant.noteKey ? t(variant.noteKey) : '';
        tr.appendChild(tdNote);

        body.appendChild(tr);
      });
    }
    var emptyBox = el('ui-vscode-variants-empty');
    if (emptyBox) {
      emptyBox.hidden = variants.length > 0;
    }
    var counts = vs.counts || {};
    setText(el('ui-vscode-counts'), tf('vscode.counts', {
      presets: counts.presets || 0,
      tasks: counts.tasks || 0,
      launches: counts.launches || 0
    }));
    var preview = vs.preview || {};
    setText(el('ui-vscode-preview-presets'), preview.presets || t('vscode.preview.empty'));
    setText(el('ui-vscode-preview-tasks'), preview.tasks || t('vscode.preview.empty'));
    setText(el('ui-vscode-preview-launch'), preview.launch || t('vscode.preview.empty'));
    var warning = el('ui-vscode-warnings');
    if (warning) {
      warning.hidden = !vs.warning;
    }
  }

  function showVscodePreview(tab) {
    var name = ['presets', 'tasks', 'launch'].indexOf(tab) >= 0 ? tab : 'presets';
    qsa('#ui-vscode-preview-tabs [data-action="vscode.preview.tab"]').forEach(function (btn) {
      var active = btn.getAttribute('data-tab') === name;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    ['presets', 'tasks', 'launch'].forEach(function (item) {
      var panel = el('ui-vscode-preview-' + item);
      if (panel) {
        panel.hidden = item !== name;
      }
    });
  }

  function cmakeContextText() {
    var st = stateApi.get();
    var product = productById(st.products || [], st.selectedProductId);
    if (!product) {
      return t('cmake.context.empty');
    }
    return productDisplayName(product) + ' / ' + (st.selectedPreset || '—');
  }

  function buildTreeNodes(parent, nodes) {
    (nodes || []).forEach(function (node) {
      var li = document.createElement('li');
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'file-tree__node';
      var icon = document.createElement('span');
      icon.className = 'file-tree__icon';
      var name = document.createElement('span');
      name.className = 'file-tree__name';
      name.textContent = node.name || '';
      if (node.type === 'dir') {
        icon.textContent = '▾';
        btn.setAttribute('data-action', 'cmake.tree.toggle');
        btn.appendChild(icon);
        btn.appendChild(name);
        li.appendChild(btn);
        if (node.children && node.children.length) {
          var ul = document.createElement('ul');
          buildTreeNodes(ul, node.children);
          li.appendChild(ul);
        }
      } else {
        icon.textContent = '·';
        btn.setAttribute('data-action', 'cmake.file.open');
        btn.setAttribute('data-path', node.path || node.name || '');
        btn.appendChild(icon);
        btn.appendChild(name);
        li.appendChild(btn);
      }
      parent.appendChild(li);
    });
  }

  function renderCmakeTree() {
    var st = stateApi.get();
    var tree = (st.cmake && st.cmake.tree) || [];
    var list = el('ui-cmake-tree');
    if (list) {
      list.textContent = '';
      buildTreeNodes(list, tree);
    }
    var empty = el('ui-cmake-tree-empty');
    if (empty) {
      empty.hidden = tree.length > 0;
    }
  }

  function renderCmakeInject() {
    var st = stateApi.get();
    var cmake = st.cmake || {};
    var paths = cmake.injectPaths || [];
    var pathBody = el('ui-cmake-inject-paths-body');
    if (pathBody) {
      pathBody.textContent = '';
      paths.forEach(function (item, index) {
        var tr = document.createElement('tr');
        var td = document.createElement('td');
        td.setAttribute('data-column', 'path');
        var wrap = document.createElement('div');
        wrap.className = 'row-actions';
        var label = document.createElement('span');
        label.textContent = item;
        wrap.appendChild(label);
        wrap.appendChild(makeButton('cmake.inject.path.up', 'cmake.inject.up', { index: index }));
        wrap.appendChild(makeButton('cmake.inject.path.down', 'cmake.inject.down', { index: index }));
        wrap.appendChild(makeButton('cmake.inject.path.remove', 'cmake.inject.remove', { index: index }));
        td.appendChild(wrap);
        tr.appendChild(td);
        pathBody.appendChild(tr);
      });
      if (!paths.length) {
        var trEmpty = document.createElement('tr');
        var tdEmpty = document.createElement('td');
        tdEmpty.setAttribute('data-column', 'path');
        tdEmpty.className = 'ui-muted';
        tdEmpty.textContent = t('cmake.inject.empty');
        trEmpty.appendChild(tdEmpty);
        pathBody.appendChild(trEmpty);
      }
    }

    var defines = cmake.injectDefines || [];
    var defineBody = el('ui-cmake-inject-defines-body');
    if (defineBody) {
      defineBody.textContent = '';
      defines.forEach(function (item, index) {
        var tr = document.createElement('tr');
        var td = document.createElement('td');
        td.setAttribute('data-column', 'definition');
        var wrap = document.createElement('div');
        wrap.className = 'row-actions';
        var label = document.createElement('span');
        label.textContent = item;
        wrap.appendChild(label);
        wrap.appendChild(makeButton('cmake.inject.define.up', 'cmake.inject.up', { index: index }));
        wrap.appendChild(makeButton('cmake.inject.define.down', 'cmake.inject.down', { index: index }));
        wrap.appendChild(makeButton('cmake.inject.define.remove', 'cmake.inject.remove', { index: index }));
        td.appendChild(wrap);
        tr.appendChild(td);
        defineBody.appendChild(tr);
      });
      if (!defines.length) {
        var trEmpty2 = document.createElement('tr');
        var tdEmpty2 = document.createElement('td');
        tdEmpty2.setAttribute('data-column', 'definition');
        tdEmpty2.className = 'ui-muted';
        tdEmpty2.textContent = t('cmake.inject.empty');
        trEmpty2.appendChild(tdEmpty2);
        defineBody.appendChild(trEmpty2);
      }
    }
  }

  function renderCmakeCache() {
    var st = stateApi.get();
    var cmake = st.cmake || {};
    var showInternal = !!cmake.showInternal;
    var box = el('ui-cmake-cache-show-internal');
    if (box) {
      box.checked = showInternal;
    }
    var rows = (cmake.cache || []).filter(function (item) {
      return showInternal || !item.internal;
    });
    var body = el('ui-cmake-cache-body');
    if (body) {
      body.textContent = '';
      rows.forEach(function (item) {
        var tr = document.createElement('tr');
        tr.setAttribute('data-action', 'cmake.cache.edit');
        tr.setAttribute('data-name', item.name);
        tr.appendChild(makeCell('name', item.name));
        tr.appendChild(makeCell('type', item.type));
        tr.appendChild(makeCell('value', item.value));
        body.appendChild(tr);
      });
    }
    var emptyBox = el('ui-cmake-cache-empty');
    if (emptyBox) {
      emptyBox.hidden = rows.length > 0;
    }
  }

  function updateGutter(text, lineCount) {
    var gutter = el('ui-cmake-editor-gutter');
    if (!gutter) {
      return;
    }
    var lines = [];
    for (var i = 1; i <= lineCount; i += 1) {
      lines.push(String(i));
    }
    gutter.textContent = lines.join('\n');
    gutter.setAttribute('aria-label', t('cmake.editor.lineNumbers'));
  }

  function renderCmakeEditor() {
    var st = stateApi.get();
    var cmake = st.cmake || {};
    var textarea = el('ui-cmake-editor');
    var text = cmake.openFile && cmake.files ? (cmake.files[cmake.openFile] || '') : '';
    if (textarea) {
      textarea.value = text;
    }
    var lineCount = text ? text.split('\n').length : 0;
    updateGutter(text, lineCount);
    setText(el('ui-cmake-open-file'), cmake.openFile || t('cmake.openFile.empty'));
    qsa('.file-tree__node[data-path]').forEach(function (node) {
      node.classList.toggle('is-active', node.getAttribute('data-path') === cmake.openFile);
    });
  }

  function renderCmake() {
    var st = stateApi.get();
    var cmake = st.cmake || {};
    setText(el('ui-cmake-context'), cmakeContextText());
    renderCmakeTree();
    renderCmakeInject();
    renderCmakeCache();
    if (st.cmake) {
      st.cmake.text = st.cmake.openFile && st.cmake.files
        ? (st.cmake.files[st.cmake.openFile] || '') : '';
    }
  }

  function showCmakeSubtab(subtab) {
    if (views().cmake && views().cmake.showCmakeSubtab) {
      views().cmake.showCmakeSubtab(subtab);
      persistWebUi('cmakeSubtab', ['edit', 'inject', 'cache'].indexOf(subtab) >= 0 ? subtab : 'edit');
      return;
    }
    var name = ['edit', 'inject', 'cache'].indexOf(subtab) >= 0 ? subtab : 'edit';
    qsa('#ui-cmake-subtabs [data-action="cmake.subtab.select"]').forEach(function (btn) {
      var active = btn.getAttribute('data-subtab') === name;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    ['edit', 'inject', 'cache'].forEach(function (item) {
      var panel = el('ui-cmake-subtab-' + item);
      if (panel) {
        panel.hidden = item !== name;
      }
    });
  }

  function toggleTreeNode(btn) {
    if (views().cmake && views().cmake.toggleTree && !isMock()) {
      views().cmake.toggleTree(btn && btn.getAttribute ? btn.getAttribute('data-path') || '' : '');
      return;
    }
    var li = btn && btn.parentElement;
    if (!li) {
      return;
    }
    var child = li.querySelector('ul');
    if (child) {
      child.hidden = !child.hidden;
    }
    var icon = btn.querySelector('.file-tree__icon');
    if (icon) {
      icon.textContent = child && child.hidden ? '▸' : '▾';
    }
  }

  function openCmakeFile(path) {
    if (views().cmake && views().cmake.openFile) {
      views().cmake.openFile(path);
      return;
    }
    var st = stateApi.get();
    if (!st.cmake || !path || !st.cmake.files ||
      !Object.prototype.hasOwnProperty.call(st.cmake.files, path)) {
      UI.toast('info', t(isMock() ? 'common.phase1.placeholder' : 'common.phase2b.placeholder'));
      return;
    }
    st.cmake.openFile = path;
    st.cmake.text = st.cmake.files[path] || '';
    renderCmakeEditor();
  }

  function renderProductsDialog() {
    var st = stateApi.get();
    var records = st.productRecords || [];
    var body = el('ui-products-body');
    if (body) {
      body.textContent = '';
      records.forEach(function (record) {
        var tr = document.createElement('tr');
        tr.appendChild(makeCell('id', record.id));
        tr.appendChild(makeCell('kind', record.kind));
        tr.appendChild(makeCell('path', record.path));
        tr.appendChild(makeCell('note', record.note));
        body.appendChild(tr);
      });
    }
    if (isMock()) {
      setText(el('ui-products-summary'), records.length ? t('products.summary') : t('common.phase1.noData'));
    } else {
      setText(el('ui-products-summary'), records.length || (st.productManagerPending || []).length
        ? tf('products.summaryFormat', {
          count: records.length,
          pending: (st.productManagerPending || []).length
        }) : t('common.phase1.noData'));
    }
    showProductsEditor(false);
  }

  function showProductsEditor(show) {
    var editor = el('ui-products-editor');
    if (editor) {
      editor.hidden = !show;
    }
  }

  function renderArtifacts() {
    var st = stateApi.get();
    var arts = st.artifacts || { tree: [], rows: [], previewText: '' };
    var treeBody = el('ui-artifacts-tree');
    var tree = arts.tree || [];
    if (treeBody) {
      treeBody.textContent = '';
      tree.forEach(function (item) {
        var li = document.createElement('li');
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'artifact-tree__item';
        btn.setAttribute('data-action', 'artifacts.tree.select');
        btn.setAttribute('data-name', item.name || '');
        btn.textContent = (item.name || '') + ' (' + String(item.dirs || 0) + ')';
        li.appendChild(btn);
        treeBody.appendChild(li);
      });
    }
    var treeEmpty = el('ui-artifacts-tree-empty');
    if (treeEmpty) {
      treeEmpty.hidden = tree.length > 0;
    }
    var rows = arts.rows || [];
    var body = el('ui-artifacts-body');
    if (body) {
      body.textContent = '';
      rows.forEach(function (row) {
        var tr = document.createElement('tr');
        var tdSelect = document.createElement('td');
        tdSelect.setAttribute('data-column', 'select');
        tdSelect.className = 'ui-table__select';
        var checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.className = 'ui-checkbox';
        checkbox.setAttribute('data-role', 'artifact-check');
        checkbox.setAttribute('data-name', row.name || '');
        checkbox.checked = !!row.checked;
        tdSelect.appendChild(checkbox);
        tr.appendChild(tdSelect);
        tr.appendChild(makeCell('name', row.name));
        tr.appendChild(makeCell('size', row.size));
        tr.appendChild(makeCell('modified', row.modified));
        tr.appendChild(makeCell('variant', row.variant));
        tr.appendChild(makeCell('profile', row.profile));
        body.appendChild(tr);
      });
    }
    var table = el('ui-artifacts-table');
    if (table && table.parentElement) {
      table.parentElement.hidden = rows.length === 0;
    }
    var empty = el('ui-artifacts-empty');
    if (empty) {
      empty.hidden = rows.length > 0;
    }
    setText(el('ui-artifacts-preview'), arts.previewText || t('artifacts.preview.empty'));
    updateArtifactSelection();
  }

  function updateArtifactSelection() {
    var checked = qsa('[data-role="artifact-check"]').filter(function (box) { return box.checked; });
    var dirs = checked.length ? 1 : 0;
    var st = stateApi.get();
    if (st.artifacts) {
      st.artifacts.selectedCount = checked.length;
      st.artifacts.dirCount = dirs;
    }
    setText(el('ui-artifacts-selected-count'), tf('artifacts.selected', { selected: checked.length, dirs: dirs }));
  }

  function toggleArtifactChecks(checked) {
    qsa('[data-role="artifact-check"]').forEach(function (box) {
      box.checked = !!checked;
    });
    updateArtifactSelection();
  }

  function renderMerge() {
    var st = stateApi.get();
    var merge = st.merge || {};
    setText(el('ui-merge-app'), merge.app || '—');
    var bootSelect = el('ui-merge-boot-select');
    if (bootSelect) {
      bootSelect.textContent = '';
      (merge.bootOptions || []).forEach(function (item) {
        var option = document.createElement('option');
        option.value = item.value;
        option.textContent = item.label;
        bootSelect.appendChild(option);
      });
    }
    var base = el('ui-merge-app-base');
    if (base) {
      base.value = merge.appBase || '';
    }
    setText(el('ui-merge-boot-artifact'), merge.bootArtifact || '—');
    setText(el('ui-merge-app-artifact'), merge.appArtifact || '—');
    setText(el('ui-merge-output'), merge.output || '—');
    setText(el('ui-merge-boot-version'), merge.bootVersion ? t('merge.bootVersion') : '');
    var warning = el('ui-merge-warnings');
    if (warning) {
      warning.hidden = !merge.warning;
    }
    var resultPanel = el('ui-merge-result-panel');
    if (resultPanel) {
      resultPanel.hidden = !merge.result;
    }
    setText(el('ui-merge-result'), merge.result || t('merge.result.placeholder'));
  }

  function resetMergeBase() {
    var st = stateApi.get();
    if (!st.merge) {
      return;
    }
    st.merge.appBase = st.merge.defaultBase || st.merge.appBase || '';
    var base = el('ui-merge-app-base');
    if (base) {
      base.value = st.merge.appBase;
    }
  }

  function renderGit() {
    var st = stateApi.get();
    var git = st.git || {};
    qsa('[data-bind="git.branch.current.name"]').forEach(function (node) {
      node.textContent = git.currentBranch || '—';
    });
    setText(el('ui-git-pull-current'), (git.pull && git.pull.current) || '—');
    setText(el('ui-git-pull-upstream'), (git.pull && git.pull.upstream) || '—');
    var branchBody = el('ui-git-branch-body');
    if (branchBody) {
      branchBody.textContent = '';
      (git.branches || []).forEach(function (item) {
        var tr = document.createElement('tr');
        tr.appendChild(makeCell('branch', item.branch));
        tr.appendChild(makeCell('kind', item.kind));
        branchBody.appendChild(tr);
      });
    }
    var commitBody = el('ui-git-commit-body');
    if (commitBody) {
      commitBody.textContent = '';
      (git.commitFiles || []).forEach(function (item) {
        var tr = document.createElement('tr');
        var tdSelect = document.createElement('td');
        tdSelect.setAttribute('data-column', 'select');
        tdSelect.className = 'ui-table__select';
        var checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.className = 'ui-checkbox';
        checkbox.setAttribute('data-role', 'git-commit-check');
        checkbox.checked = true;
        tdSelect.appendChild(checkbox);
        tr.appendChild(tdSelect);
        tr.appendChild(makeCell('path', item.path));
        tr.appendChild(makeCell('status', item.status));
        commitBody.appendChild(tr);
      });
    }
    setText(el('ui-git-history-output'), git.history || t('git.history.empty'));
    var worktreeBody = el('ui-git-worktree-body');
    if (worktreeBody) {
      worktreeBody.textContent = '';
      (git.worktrees || []).forEach(function (item) {
        var tr = document.createElement('tr');
        tr.appendChild(makeCell('path', item.path));
        tr.appendChild(makeCell('branch', item.branch));
        tr.appendChild(makeCell('head', item.head));
        tr.appendChild(makeCell('state', item.state));
        tr.appendChild(makeCell('registered', item.registered));
        worktreeBody.appendChild(tr);
      });
    }
  }

  function toggleGitCommitChecks(checked) {
    qsa('[data-role="git-commit-check"]').forEach(function (box) {
      box.checked = !!checked;
    });
  }

  function showWorktreeCreateForm(show) {
    var form = el('ui-git-worktree-create-form');
    if (form) {
      form.hidden = !show;
    }
  }

  function renderShortcuts() {
    var st = stateApi.get();
    var body = el('ui-shortcuts-body');
    if (!body) {
      return;
    }
    body.textContent = '';
    (st.shortcuts || []).forEach(function (item) {
      var tr = document.createElement('tr');
      tr.appendChild(makeCell('action', t(item.actionKey)));
      tr.appendChild(makeCell('keys', item.combo || t('shortcuts.unset')));
      var tdSet = document.createElement('td');
      tdSet.setAttribute('data-column', 'set');
      tdSet.appendChild(makeButton('shortcuts.set', 'shortcuts.set', { key: item.key }));
      tr.appendChild(tdSet);
      var tdClear = document.createElement('td');
      tdClear.setAttribute('data-column', 'clear');
      tdClear.appendChild(makeButton('shortcuts.clear', 'shortcuts.clear', { key: item.key }));
      tr.appendChild(tdClear);
      body.appendChild(tr);
    });
  }

  function clearAllShortcuts() {
    var st = stateApi.get();
    (st.shortcuts || []).forEach(function (item) {
      item.combo = '';
    });
    renderShortcuts();
  }

  function renderDirBrowser() {
    var st = stateApi.get();
    var db = st.dirbrowser || { drives: [], path: '', entries: [] };
    var drive = el('ui-dirbrowser-drive');
    if (drive) {
      drive.textContent = '';
      (db.drives || []).forEach(function (name) {
        var option = document.createElement('option');
        option.value = name;
        option.textContent = name;
        drive.appendChild(option);
      });
    }
    var pathInput = el('ui-dirbrowser-path');
    if (pathInput) {
      pathInput.value = db.path || '';
    }
    var list = el('ui-dirbrowser-list');
    if (list) {
      list.textContent = '';
      (db.entries || []).forEach(function (entry) {
        var li = document.createElement('li');
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'artifact-tree__item';
        btn.setAttribute('data-action', 'dirbrowser.entry.open');
        btn.setAttribute('data-path', entry.path || '');
        btn.textContent = entry.name || entry.path || '';
        li.appendChild(btn);
        list.appendChild(li);
      });
    }
    var empty = el('ui-dirbrowser-empty');
    if (empty) {
      empty.hidden = (db.entries || []).length > 0;
    }
  }

  /* ---------------- 全量渲染（视图 + 模态 + 状态栏，不含日志重绘） ---------------- */
  function renderAll() {
    if (views().build && views().build.render) {
      views().build.render();
    }
    if (views().env && views().env.render) {
      views().env.render();
    }
    if (views().vscode && views().vscode.render) {
      views().vscode.render();
    } else {
      renderVscode();
    }
    if (views().cmake && views().cmake.render) {
      views().cmake.render();
    } else {
      renderCmake();
      renderCmakeEditor();
    }
    if (views().artifacts && views().artifacts.render) {
      views().artifacts.render();
    } else {
      renderArtifacts();
    }
    if (views().products && views().products.render) {
      views().products.render();
    } else {
      renderProductsDialog();
    }
    if (views().merge && views().merge.render) {
      views().merge.render();
    } else {
      renderMerge();
    }
    if (views().git && views().git.render) {
      views().git.render();
    } else {
      renderGit();
    }
    if (views().shortcuts && views().shortcuts.render) {
      views().shortcuts.render();
    } else {
      renderShortcuts();
    }
    if (views().dirbrowser && views().dirbrowser.render) {
      views().dirbrowser.render();
    } else {
      renderDirBrowser();
    }
    /* 第 5 批：关于按钮红点 / 关于模态 / 右下角更新提示（状态由 views/about.js 维护） */
    if (views().about && views().about.render) {
      views().about.render();
    }
    renderConnection();
    renderStatus();
    updateControls();
  }

  /* ---------------- 视图 / 场景 / 主题 ---------------- */
  function showView(view) {
    var name = VIEWS.indexOf(view) >= 0 ? view : 'build';
    stateApi.set({ activeView: name });
    qsa('[data-action="app.view.select"]').forEach(function (btn) {
      var active = btn.getAttribute('data-tab') === name;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    qsa('[data-view]').forEach(function (panel) {
      panel.hidden = panel.getAttribute('data-view') !== name;
    });
    qsa('[data-shell-log]').forEach(function (shell) {
      shell.hidden = name !== 'build';
    });
    /* 懒加载页面上下文（VS Code / CMake 仅在进入页签或已有数据时请求） */
    if (name === 'vscode' && views().vscode && views().vscode.ensureLoaded) {
      views().vscode.ensureLoaded();
    }
    if (name === 'cmake' && views().cmake && views().cmake.ensureLoaded) {
      views().cmake.ensureLoaded();
    }
    persistWebUi('activeView', name);
  }

  function updateScenarioButtons() {
    var current = stateApi.get().scenario;
    qsa('[data-action="preview.scenario.select"]').forEach(function (btn) {
      btn.classList.toggle('is-active', btn.getAttribute('data-scenario') === current);
    });
  }

  function applyScenario(name) {
    var mock = global.BotyardMock;
    var scenarioName = mock.listScenarios().indexOf(name) >= 0 ? name : 'default';
    var data = mock.getScenario(scenarioName);
    var products = data.products || [];
    var first = products[0] || null;
    var st = stateApi.get();

    var vscode = copyObj(data.vscode || {});
    vscode.products = products.map(function (product) {
      return { id: product.id, name: product.name || product.id };
    });
    vscode.variants = (data.vscode && data.vscode.variants) || [];
    vscode.preview = copyObj((data.vscode && data.vscode.preview) || {});
    vscode.counts = copyObj((data.vscode && data.vscode.counts) || {});
    if (!vscode.productId || !products.some(function (product) { return product.id === vscode.productId; })) {
      vscode.productId = products[0] ? products[0].id : '';
    }

    var cmake = copyObj(data.cmake || {});
    cmake.tree = (data.cmake && data.cmake.tree) || [];
    cmake.files = copyObj((data.cmake && data.cmake.files) || {});
    cmake.injectPaths = ((data.cmake && data.cmake.injectPaths) || []).slice();
    cmake.injectDefines = ((data.cmake && data.cmake.injectDefines) || []).slice();
    cmake.cache = ((data.cmake && data.cmake.cache) || []).slice();
    cmake.showInternal = false;
    cmake.openFile = firstFileOf(cmake.files);
    cmake.text = cmake.openFile ? (cmake.files[cmake.openFile] || '') : '';

    var artifacts = copyObj(data.artifacts || {});
    artifacts.tree = (data.artifacts && data.artifacts.tree) || [];
    artifacts.rows = ((data.artifacts && data.artifacts.rows) || []).map(function (row) {
      var next = copyObj(row);
      next.checked = false;
      return next;
    });
    artifacts.previewText = (data.artifacts && data.artifacts.previewText) || '';
    artifacts.selectedCount = 0;
    artifacts.dirCount = 0;
    artifacts.scope = 'auto';
    artifacts.type = 'bin';
    artifacts.showMetadata = false;
    artifacts.includeNonBin = false;
    artifacts.checkboxMode = true;
    artifacts.selected = {};
    artifacts.anchor = '';
    artifacts.treeSelection = '';
    artifacts.sort = { key: 'mtime', reverse: true };
    artifacts.clipboard = { mode: '', count: 0, paths: [] };
    artifacts.status = '';
    /* 重置 2b 模态的运行时字段，避免上一场景残留数据 */
    artifacts.treeNodes = {};
    artifacts.treeRoots = [];
    artifacts.items = [];

    var mergeData = copyObj(data.merge || {});
    mergeData.bootOptions = (data.merge && data.merge.bootOptions) || [];
    mergeData.bootProducts = [];
    if (!mergeData.bootPreset && mergeData.bootOptions.length) {
      mergeData.bootPreset = mergeData.bootOptions[0].value || '';
    }
    mergeData.warnings = [];
    mergeData.status = '';
    mergeData.plan = null;

    var gitData = copyObj(data.git || {});
    gitData.branches = (data.git && data.git.branches) || [];
    gitData.commitFiles = ((data.git && data.git.commitFiles) || []).map(function (item) {
      return { path: item.path || '', status: item.status || '' };
    });
    gitData.commitChecked = {};
    gitData.commitFiles.forEach(function (item) {
      gitData.commitChecked[item.path] = true;
    });
    gitData.worktrees = (data.git && data.git.worktrees) || [];
    gitData.branchSelection = { name: '', kind: '' };
    gitData.worktreeSelection = '';
    gitData.status = { branch: gitData.currentBranch || '', upstream: '', dirty: false, entries: [] };
    gitData.busyTask = null;

    var shortcutsMapping = {};
    ((data.shortcuts || [])).forEach(function (item) {
      if (item && item.key) {
        shortcutsMapping[item.key] = item.combo || '';
      }
    });

    var elfs = first ? (first.elfs || []) : [];
    var firstElf = elfs[0] ? (elfs[0].path || elfs[0].name || elfs[0]) : '';
    var firstPreset = first && first.entries && first.entries[0] ? first.entries[0].preset : '';
    stateApi.set({
      scenario: scenarioName,
      data: data,
      products: products,
      problems: [],
      discovered: [],
      serverState: {},
      productManagerRecords: data.productRecords || [],
      productManagerPending: [],
      productRecords: data.productRecords || [],
      selectedProductId: first ? first.id : '',
      entries: first ? (first.entries || []) : [],
      selectedPreset: firstPreset,
      selectedPresets: firstPreset ? [firstPreset] : [],
      entryAnchor: firstPreset ? 0 : -1,
      elfs: elfs,
      selectedElf: firstElf,
      generatedPresets: [],
      probe: copyObj((first && first.probe) || { interface: '', transport: 'swd', target: '', speed: 1000, verify: false, erase: false }),
      packet: copyObj(data.packet || { enabled: false, root: '' }),
      env: data.env || { ready: false, tools: [] },
      installing: false,
      install: { id: '', percent: 0, indeterminate: false, text: '', statusKey: 'env.install.idle', statusText: '' },
      skills: { running: false, last: '' },
      busy: false,
      currentJob: null,
      settings: null,
      vscode: vscode,
      cmake: cmake,
      artifacts: artifacts,
      merge: mergeData,
      git: gitData,
      shortcutsMapping: shortcutsMapping,
      shortcutsCapture: '',
      shortcutsCaptureError: '',
      shortcutsStatus: '',
      shortcuts: (data.shortcuts || []).map(function (item) {
        return { actionKey: item.actionKey, key: item.key, combo: item.combo || '' };
      }),
      dirbrowser: copyObj(data.dirbrowser || { drives: [], path: '', entries: [] }),
      logs: (data.logs || []).slice(),
      status: copyObj(data.status || { textKey: 'status.ready', percent: 0, errors: 0, warnings: 0 }),
      connection: 'mock'
    });
    var updated = stateApi.get();
    updated.status.text = '';
    updated.lastCommand = '';
    (updated.logs || []).forEach(function (entry) {
      if ((entry.level || entry.kind) === 'cmd') {
        updated.lastCommand = entry.text || '';
      }
    });
    renderAll();
    if (logApi()) {
      logApi().renderAll(updated.logs);
      logApi().syncAutoBoxes();
    }
    updateScenarioButtons();
    /* 第 5 批：按新场景重置关于/更新状态并重新自动检查（默认场景→有新版本红点+提示） */
    if (views().about && views().about.onScenarioApplied) {
      views().about.onScenarioApplied();
    }
  }

  function toggleTheme(btn) {
    var st = stateApi.get();
    var next = st.theme === 'dark' ? 'light' : 'dark';
    st.theme = next;
    document.documentElement.setAttribute('data-theme', next);
    if (btn) {
      var key = next === 'dark' ? 'preview.theme.toLight' : 'preview.theme.toDark';
      btn.setAttribute('data-i18n', key);
      btn.textContent = t(key);
    }
  }

  /* ---------------- 预览页顶栏「预览控制」菜单（preview.html 专用） ----------------
     预览页骨架与正式 app（index.html）保持一致：顶栏 → 页签 → 主区 → 日志 → 状态栏。
     原预览工具条已收进顶栏右侧的原生 <details id="ui-preview-menu"> 下拉菜单（默认收起），
     这里只补原生 <details> 缺少的交互：点击「打开模态骨架」动作项后自动收起、点击菜单外部或按 Esc 收起；
     场景切换按钮保持展开，方便连续对比 default / empty / error 三种场景。 */
  function bindPreviewMenu() {
    var menu = el('ui-preview-menu');
    if (!menu) {
      return;
    }
    menu.addEventListener('click', function (event) {
      var target = event.target;
      var actionEl = target && target.closest ? target.closest('[data-action]') : null;
      if (!actionEl || !menu.open) {
        return;
      }
      /* 打开模态后收起菜单，避免弹窗关闭后下拉还盖在页面上；场景按钮不收起 */
      if (actionEl.getAttribute('data-action') === 'preview.dialog.open') {
        menu.open = false;
      }
    }, false);
    document.addEventListener('click', function (event) {
      if (!menu.open) {
        return;
      }
      var target = event.target;
      /* 点击菜单外部（顶栏空白 / 主区 / 日志等）时收起；点击 summary 自身交给原生 toggle */
      if (!target || !menu.contains(target)) {
        menu.open = false;
      }
    }, false);
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && menu.open) {
        menu.open = false;
      }
    }, false);
  }

  /* ---------------- file:// 直接打开 preview.html 时的兜底提示 ----------------
     正常情况 preview.html 通过 js/preview-bundle.js 直接渲染；只有生成物缺失/损坏
     （或忘记运行 tools/build_preview_bundle.py）且处于 file:// 时，才隐藏主区并提示
     重新生成预览数据包，避免白屏。 */
  function showFileWarning() {
    var warning = el('ui-preview-file-warning');
    if (warning) {
      warning.hidden = false;
    }
    /* 同时隐藏顶栏的「预览控制」菜单（.preview-menu），避免兜底提示页上残留空菜单入口 */
    qsa('.preview-menu, .preview-toolbar, .app-tabs, .app-main, [data-shell-log], .app-statusbar').forEach(function (node) {
      node.hidden = true;
    });
  }

  /* ---------------- 事件监听（change / keydown / contextmenu） ---------------- */
  function hideProductMenu() {
    var menu = el('ui-build-product-menu');
    if (menu) {
      menu.hidden = true;
    }
  }

  function bindChangeListeners() {
    document.addEventListener('change', function (event) {
      var target = event.target;
      if (!target || target.nodeType !== 1) {
        return;
      }
      var bind = target.getAttribute('data-bind') || '';
      if (bind === 'log.auto') {
        if (logApi()) {
          logApi().setAutoScroll(!!target.checked);
        }
        return;
      }
      if (bind === 'cmake.cache.show-internal') {
        if (views().cmake && views().cmake.onShowInternalChange) {
          views().cmake.onShowInternalChange();
        }
        return;
      }
      if (bind === 'cmake.cache.value') {
        if (views().cmake && views().cmake.onCacheValueChange) {
          views().cmake.onCacheValueChange(target);
        }
        return;
      }
      if (bind === 'vscode.product.select') {
        if (views().vscode && views().vscode.onProductSelect) {
          views().vscode.onProductSelect(target.value || '');
        }
        return;
      }
      if (bind === 'vscode.variant') {
        if (views().vscode && views().vscode.onVariantChange) {
          views().vscode.onVariantChange(target);
        }
        return;
      }
      if (bind === 'artifacts.scope') {
        if (views().artifacts && views().artifacts.onScopeChange) {
          views().artifacts.onScopeChange();
        }
        return;
      }
      if (bind === 'artifacts.type') {
        if (views().artifacts && views().artifacts.onTypeChange) {
          views().artifacts.onTypeChange();
        }
        return;
      }
      if (bind === 'artifacts.showMetadata') {
        if (views().artifacts && views().artifacts.onMetaChange) {
          views().artifacts.onMetaChange();
        }
        return;
      }
      if (bind === 'artifacts.includeNonBin') {
        if (views().artifacts && views().artifacts.onNonBinChange) {
          views().artifacts.onNonBinChange();
        }
        return;
      }
      if (bind === 'artifacts.checkboxMode') {
        if (views().artifacts && views().artifacts.onCheckboxModeChange) {
          views().artifacts.onCheckboxModeChange();
        }
        return;
      }
      if (bind === 'dirbrowser.drive') {
        if (views().dirbrowser && views().dirbrowser.onDriveChange) {
          views().dirbrowser.onDriveChange();
        }
        return;
      }
      if (bind === 'git.commit.check') {
        if (views().git && views().git.onCommitCheckChange) {
          views().git.onCommitCheckChange(target);
        }
        return;
      }
      if (bind === 'git.pull.strategy') {
        return;
      }
      if (bind === 'merge.boot.select') {
        if (views().merge && views().merge.onBootPresetChange) {
          views().merge.onBootPresetChange();
        }
        return;
      }
      if (bind === 'merge.boot.product') {
        if (views().merge && views().merge.onBootProductChange) {
          views().merge.onBootProductChange();
        }
        return;
      }
      if (bind === 'merge.app.base') {
        if (views().merge && views().merge.onBaseChange) {
          views().merge.onBaseChange();
        }
        return;
      }
      if (bind === 'packet.enabled') {
        if (views().build && views().build.onPacketEnabledChange) {
          views().build.onPacketEnabledChange();
        }
        return;
      }
      if (bind === 'packet.root') {
        if (views().build && views().build.onPacketRootChange) {
          views().build.onPacketRootChange();
        }
        return;
      }
      if (bind === 'probe.interface' || bind === 'probe.transport' ||
        bind === 'probe.target' || bind === 'probe.speed' ||
        bind === 'probe.verify' || bind === 'probe.erase') {
        if (views().build && views().build.onProbeChange) {
          views().build.onProbeChange();
        }
        return;
      }
      if (bind === 'elf.select') {
        var cur = stateApi.get();
        cur.selectedElf = target.value || '';
        if (cur.selectedElf) {
          localLog('log.selectedElf', { path: cur.selectedElf }, 'info');
        }
        return;
      }
    }, false);

    /* 捕获阶段：快捷键捕获优先于 ui-core 的 Enter/Space 点击委托 */
    document.addEventListener('keydown', function (event) {
      if (views().shortcuts && views().shortcuts.handleKeydown) {
        if (views().shortcuts.handleKeydown(event)) {
          event.stopPropagation();
        }
      }
    }, true);

    document.addEventListener('keydown', function (event) {
      if (event.defaultPrevented) {
        return;
      }
      /* CMake 页 Ctrl+F 聚焦查找框 */
      if (views().cmake && views().cmake.handleKeydown && views().cmake.handleKeydown(event)) {
        return;
      }
      if (!event.target || event.target.nodeType !== 1) {
        return;
      }
      var targetId = event.target.id || '';
      var bind = event.target.getAttribute('data-bind') || '';
      if (event.key === 'Enter' && targetId === 'ui-dirbrowser-path') {
        event.preventDefault();
        if (views().dirbrowser && views().dirbrowser.go) {
          views().dirbrowser.go();
        }
        return;
      }
      if (event.key === 'Enter' && (targetId === 'ui-cmake-editor-find' || targetId === 'ui-cmake-editor-replace')) {
        event.preventDefault();
        if (views().cmake && views().cmake.findNext) {
          views().cmake.findNext();
        }
        return;
      }
      if (event.key === 'Enter' && targetId === 'ui-cmake-cache-status') {
        return;
      }
      if (event.key !== 'Enter') {
        return;
      }
      if (bind === 'packet.root' || bind === 'probe.interface' ||
        bind === 'probe.transport' || bind === 'probe.target' || bind === 'probe.speed') {
        event.preventDefault();
        event.target.blur(); /* 触发 change 事件，走统一保存 */
      }
    }, false);

    /* 双击：进入目录 / 打开产物 / 编辑缓存变量 / 切换分支 / 编辑产品 */
    document.addEventListener('dblclick', function (event) {
      var target = event.target;
      if (!target || !target.closest) {
        return;
      }
      var dirBtn = target.closest('#ui-dirbrowser-list [data-action="dirbrowser.entry.open"]');
      if (dirBtn) {
        if (views().dirbrowser && views().dirbrowser.enterEntry) {
          views().dirbrowser.enterEntry(dirBtn.getAttribute('data-path') || '',
            dirBtn.getAttribute('data-kind') || 'dir');
        }
        return;
      }
      var artifactRow = target.closest('#ui-artifacts-body tr[data-key]');
      if (artifactRow) {
        if (views().artifacts && views().artifacts.onRowDblClick) {
          views().artifacts.onRowDblClick(target);
        }
        return;
      }
      var cacheRow = target.closest('#ui-cmake-cache-body tr[data-name]');
      if (cacheRow) {
        if (views().cmake && views().cmake.editCache) {
          views().cmake.editCache(cacheRow.getAttribute('data-name') || '');
        }
        return;
      }
      var branchRow = target.closest('#ui-git-branch-body tr[data-branch]');
      if (branchRow) {
        if (views().git && views().git.selectBranch && views().git.switchBranch) {
          views().git.selectBranch({ element: branchRow });
          views().git.switchBranch();
        }
        return;
      }
      var productRow = target.closest('#ui-products-body tr[data-id]');
      if (productRow) {
        if (views().products && views().products.edit) {
          views().products.onRowClick({ element: productRow });
          views().products.edit();
        }
        return;
      }
      var shortcutRow = target.closest('#ui-shortcuts-body tr[data-action-key]');
      if (shortcutRow) {
        if (views().shortcuts && views().shortcuts.startCapture) {
          views().shortcuts.startCapture(shortcutRow.getAttribute('data-action-key') || '');
        }
      }
    }, false);

    document.addEventListener('contextmenu', function (event) {
      var target = event.target;
      var item = target && target.closest ? target.closest('.product-item') : null;
      if (!item) {
        hideProductMenu();
        return;
      }
      var list = el('ui-build-product-list');
      if (!list || !list.contains(item)) {
        return;
      }
      event.preventDefault();
      var productId = item.getAttribute('data-product-id') || '';
      if (productId) {
        if (views().build && views().build.selectProduct) {
          views().build.selectProduct(productId);
        }
      }
      var menu = el('ui-build-product-menu');
      if (menu) {
        menu.hidden = false;
      }
    }, false);

    document.addEventListener('click', function (event) {
      var menu = el('ui-build-product-menu');
      if (!menu || menu.hidden) {
        return;
      }
      var target = event.target;
      var inside = target && target.closest ? target.closest('.product-item') : null;
      var inMenu = target && target.closest ? target.closest('#ui-build-product-menu') : null;
      if (!inMenu && !inside) {
        menu.hidden = true;
      }
    }, false);
  }

  /* ---------------- 启动 ---------------- */
  function loadFragments() {
    /* preview 模式（preview.html）：只使用生成的预览数据包，绝不调用 fetch/XHR（file:// 硬约束）；
       生成物缺失/结构不完整时直接 reject，由 boot() 的 catch 显示兜底提示。
       正式 index.html（mode === 'app'）跳过此分支，保持原有 fetch 本地 JSON/片段行为不变。 */
    if (stateApi.get().mode === 'preview') {
      var bundled = previewBundleFragments();
      if (bundled) {
        return Promise.resolve([bundled.config, bundled.labels, bundled.pages, bundled.dialogs]);
      }
      return Promise.reject(new Error('preview bundle missing or invalid; run python tools/build_preview_bundle.py'));
    }
    var pageJobs = FRAGMENTS.map(function (fragment) {
      return fetchText(fragment.url).then(function (html) {
        return { selector: fragment.selector, html: html };
      });
    });
    var dialogJobs = DIALOG_URLS.map(function (url) {
      return fetchText(url);
    });
    return Promise.all([
      fetchJson('config/ui.config.json'),
      fetchJson('i18n/labels.zh-CN.json'),
      Promise.all(pageJobs),
      Promise.all(dialogJobs)
    ]);
  }

  function injectFragments(pages, dialogs) {
    pages.forEach(function (fragment) {
      var host = qs(fragment.selector);
      if (host) {
        host.innerHTML = fragment.html;
      }
    });
    var dialogHost = qs('[data-mount="dialogs"]');
    if (dialogHost) {
      dialogs.forEach(function (html) {
        dialogHost.insertAdjacentHTML('beforeend', html);
      });
    }
  }

  /* 模态关闭时的清理（Esc/关闭按钮都会触发 dialog 的 close 事件） */
  function bindDialogLifecycle() {
    var scDlg = el('ui-dlg-shortcuts');
    if (scDlg && scDlg.getAttribute('data-close-wired') !== '1') {
      scDlg.setAttribute('data-close-wired', '1');
      scDlg.addEventListener('close', function () {
        var st = stateApi.get();
        if (st.shortcutsCapture) {
          st.shortcutsCapture = '';
          st.shortcutsCaptureError = '';
          if (views().shortcuts && views().shortcuts.render) {
            views().shortcuts.render();
          }
        }
      }, false);
    }
  }

  function boot() {
    UI.ready(function () {
      var mode = document.body.getAttribute('data-mode') || 'app';
      stateApi.set({ mode: mode });
      var apiRef = api();
      if (apiRef && apiRef.onConnectionChange) {
        apiRef.onConnectionChange(handleConnectionChange);
      }
      if (apiRef && apiRef.onSessionLost) {
        apiRef.onSessionLost(handleSessionLost);
      }
      if (apiRef && apiRef.onEvent) {
        apiRef.onEvent(handleEvent);
      }
      var apiState = apiRef.configure({ mode: mode });
      loadFragments().then(function (result) {
        var config = result[0] || {};
        var labels = result[1] || {};
        var pages = result[2] || [];
        var dialogs = result[3] || [];
        stateApi.set({ config: config, labels: labels });
        UI.setLabels(labels);
        injectFragments(pages, dialogs);
        UI.applyLabels(document);
        bindChangeListeners();
        bindDialogLifecycle();

        var params = new URLSearchParams(global.location.search || '');
        if (mode === 'preview') {
          if (logApi()) {
            logApi().syncAutoBoxes();
          }
          bindPreviewMenu();
          var requested = params.get('scenario') || 'default';
          applyScenario(requested);
          var requestedView = params.get('view') || config.defaultView || 'build';
          showView(VIEWS.indexOf(requestedView) >= 0 ? requestedView : 'build');
          return;
        }

        /* 正式模式：先渲染空壳再启动 bootstrap → reload → SSE */
        stateApi.set({ connection: apiState ? apiState.connection : apiRef.getConnection() });
        renderAll();
        var viewName = params.get('view') || config.defaultView || 'build';
        showView(VIEWS.indexOf(viewName) >= 0 ? viewName : 'build');
        /* 第 5 批：关于/更新检查在无后端 token 的静态 HTTP 模式下也要可用（本地配置源），
           因此放在 token 判断之前初始化并调度自动检查 */
        if (views().about && views().about.init) {
          views().about.init();
        }
        if (!apiRef.hasToken()) {
          handleTokenMissing();
          return;
        }
        startBootSequence();
      }).catch(function (error) {
        if (global.console && console.error) {
          console.error('[build-gui] static assets failed to load:', error);
        }
        /* preview 模式不会走 fetch 回退（bundle 缺失直接 reject）；file:// 下显示“重新生成预览数据包”兜底提示，其它场景 toast */
        if (mode === 'preview' && global.location.protocol === 'file:') {
          showFileWarning();
          return;
        }
        UI.toast('error', t('common.phase1.noData'));
      });
    });
  }

  /* 暴露给 actions.js / views 调用 */
  global.BotyardApp = {
    showView: showView,
    applyScenario: applyScenario,
    toggleTheme: toggleTheme,
    t: t,
    tf: tf,
    shortTime: shortTime,
    renderAll: renderAll,
    renderStatus: renderStatus,
    renderConnection: renderConnection,
    updateControls: updateControls,
    localLog: localLog,
    appendLogText: appendLogText,
    showError: showError,
    confirm: confirmDialog,
    choose: chooseDialog,
    alert: alertDialog,
    prompt: promptDialog,
    formDialog: formDialog,
    showTextDialog: showTextDialog,
    hideProductMenu: hideProductMenu,
    persistWebUi: persistWebUi,
    applyBootstrap: applyBootstrap,
    applyReloadResult: applyReloadResult,
    clearLog: clearLog,
    copyCommand: copyCommand,
    copyLog: copyLog,
    openLogDir: openLogDir,
    openDiag: openDiag,
    openPath: openPath,
    shutdown: shutdown,
    rescanProducts: rescanProducts,
    selectProduct: function (id) {
      if (views().build && views().build.selectProduct) {
        views().build.selectProduct(id);
      }
    },
    selectEntry: function (preset, modifiers) {
      if (views().build && views().build.selectEntry) {
        views().build.selectEntry(preset, modifiers);
      }
    },
    resetPacketRoot: function () {
      if (views().build && views().build.resetPacketRoot) {
        views().build.resetPacketRoot();
      }
    },
    refreshElfs: function () {
      if (views().build && views().build.refreshElfs) {
        views().build.refreshElfs();
      }
    },
    runJob: function (kind) {
      if (views().build && views().build.runJob) {
        views().build.runJob(kind);
      }
    },
    stopJob: function () {
      if (views().build && views().build.stopJob) {
        views().build.stopJob();
      }
    },
    refreshEnv: function () {
      if (views().env && views().env.refresh) {
        views().env.refresh();
      }
    },
    installToolchain: function () {
      if (views().env && views().env.install) {
        views().env.install();
      }
    },
    cancelToolchain: function () {
      if (views().env && views().env.cancel) {
        views().env.cancel();
      }
    },
    syncSkills: function () {
      if (views().env && views().env.syncSkills) {
        views().env.syncSkills();
      }
    },
    showVscodePreview: showVscodePreview,
    showCmakeSubtab: showCmakeSubtab,
    toggleTreeNode: toggleTreeNode,
    openCmakeFile: openCmakeFile,
    showProductsEditor: showProductsEditor,
    toggleArtifactChecks: toggleArtifactChecks,
    resetMergeBase: resetMergeBase,
    toggleGitCommitChecks: toggleGitCommitChecks,
    showWorktreeCreateForm: showWorktreeCreateForm,
    clearAllShortcuts: clearAllShortcuts,
    ensureSettings: ensureSettings,
    refreshBootstrap: refreshBootstrap
  };

  boot();
}(window));
