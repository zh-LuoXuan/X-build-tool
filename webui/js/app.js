/* ==========================================================================
   build-gui 前端启动与渲染（webui/js/app.js）
   --------------------------------------------------------------------------
   职责：
     - 启动：加载 config/ui.config.json 与 i18n/labels.zh-CN.json，载入 pages/*.html
       四视图片段与 dialogs/*.html 模态片段，注入应用壳（index.html / preview.html）；
     - 视图切换（四页签）、模态开关、data-action 事件委托（由 ui-core.js 分发到 actions.js）；
     - 用 mock 场景数据渲染静态骨架（Phase 1）；Phase 2 把数据来源换成 api.js 返回的
       /api/bootstrap、/api/selection、/api/settings、/api/env 等响应即可；
     - 预览页 file:// 直接打开时给出「请双击 preview.bat」提示，不白屏；
     - 本文件不硬编码 UI 文案（一律 BotyardUI.labelText(<labels 键>)），
       不发起后端请求（网络访问只通过 fetch 读取本地静态 JSON / HTML 片段）。
   ========================================================================== */
(function (global) {
  'use strict';

  var UI = global.BotyardUI;
  var stateApi = global.BotyardState;
  var mock = global.BotyardMock;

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
    'dialogs/git-branch.html',
    'dialogs/git-pull.html',
    'dialogs/git-commit.html',
    'dialogs/git-history.html',
    'dialogs/git-worktree.html',
    'dialogs/shortcuts.html',
    'dialogs/dir-browser.html'
  ];
  var VIEWS = ['build', 'env', 'vscode', 'cmake'];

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

  function tFormat(key, vars) {
    var text = t(key);
    Object.keys(vars || {}).forEach(function (name) {
      text = text.split('{' + name + '}').join(String(vars[name]));
    });
    return text;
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

  function lastCmdOf(logs) {
    var list = logs || [];
    for (var i = list.length - 1; i >= 0; i -= 1) {
      if (list[i].level === 'cmd') {
        return list[i].text || '';
      }
    }
    return '';
  }

  function firstFileOf(files) {
    var keys = Object.keys(files || {});
    return keys.length ? keys[0] : '';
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

  /* ---------------- 本地静态资源加载（不经后端） ---------------- */
  function fetchText(url) {
    return fetch(url, { cache: 'no-store' }).then(function (response) {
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

  /* ---------------- 进度 / 状态栏 ---------------- */
  function renderStatus() {
    var st = stateApi.get();
    var status = st.status || {};
    qsa('[data-bind="status.text"]').forEach(function (node) {
      node.textContent = t(status.textKey || 'status.ready');
    });
    qsa('.ui-statusbar .ui-progress').forEach(function (track) {
      UI.setProgress(track, Number(status.percent) || 0, false);
    });
    qsa('[data-bind="status.error-count"]').forEach(function (node) {
      node.textContent = String(Number(status.errors) || 0);
    });
    qsa('[data-bind="status.warning-count"]').forEach(function (node) {
      node.textContent = String(Number(status.warnings) || 0);
    });
  }

  /* ---------------- 日志面板 ---------------- */
  function renderLogs() {
    var st = stateApi.get();
    var bodies = qsa('[data-bind="log.body"]');
    var autoBox = qs('input[data-bind="log.auto"]');
    var autoScroll = !autoBox || autoBox.checked;
    bodies.forEach(function (body) {
      UI.clearLog(body);
      (st.logs || []).forEach(function (entry) {
        if (entry.diag) {
          var line = UI.appendLog(body, entry.level, '', { time: entry.time, autoScroll: false });
          var textEl = line ? line.querySelector('.log-text') : null;
          if (textEl) {
            var diag = document.createElement('span');
            diag.className = 'log-diag';
            diag.setAttribute('role', 'button');
            diag.setAttribute('tabindex', '0');
            diag.setAttribute('data-action', 'build.log.diag');
            diag.setAttribute('data-file', entry.diag.file || '');
            diag.setAttribute('data-line', String(entry.diag.line || 0));
            diag.textContent = entry.text || '';
            textEl.appendChild(diag);
          }
        } else {
          UI.appendLog(body, entry.level, entry.text, { time: entry.time, autoScroll: false });
        }
      });
      if (autoScroll) {
        body.scrollTop = body.scrollHeight;
      }
    });
  }

  function clearLog() {
    qsa('[data-bind="log.body"]').forEach(function (body) {
      UI.clearLog(body);
    });
    stateApi.set({ logs: [], lastCommand: '' });
  }

  /* ---------------- 构建页：产品 / 目标 / 探针 / 投递 ---------------- */
  function renderProducts() {
    var st = stateApi.get();
    var data = st.data || {};
    var products = data.products || [];
    var list = el('ui-build-product-list');
    if (list) {
      list.textContent = '';
      products.forEach(function (product) {
        var li = document.createElement('li');
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'product-item' + (product.id === st.selectedProductId ? ' is-selected' : '');
        btn.setAttribute('data-action', 'build.product.select');
        btn.setAttribute('data-product-id', product.id);
        var name = document.createElement('span');
        name.className = 'product-item__name';
        name.textContent = product.name || product.id;
        var meta = document.createElement('span');
        meta.className = 'product-item__meta';
        meta.textContent = product.branch || '';
        btn.appendChild(name);
        btn.appendChild(meta);
        li.appendChild(btn);
        list.appendChild(li);
      });
      if (!products.length) {
        var emptyLi = document.createElement('li');
        emptyLi.className = 'file-tree__empty';
        emptyLi.textContent = t('build.products.empty');
        list.appendChild(emptyLi);
      }
    }
    setText(el('ui-build-product-count'), String(products.length));
  }

  function renderEntries() {
    var st = stateApi.get();
    var entries = st.entries || [];
    var body = el('ui-build-entries-body');
    if (body) {
      body.textContent = '';
      entries.forEach(function (entry) {
        var tr = document.createElement('tr');
        if (entry.preset === st.selectedPreset) {
          tr.className = 'is-selected';
        }
        tr.setAttribute('data-action', 'build.entry.select');
        tr.setAttribute('data-preset', entry.preset);
        tr.appendChild(makeCell('variant', entry.variant));
        tr.appendChild(makeCell('profile', entry.profile));
        tr.appendChild(makeCell('preset', entry.preset));
        tr.appendChild(makeCell('recent_artifact', entry.recent_artifact));
        body.appendChild(tr);
      });
      if (!entries.length) {
        var trEmpty = document.createElement('tr');
        var tdEmpty = document.createElement('td');
        tdEmpty.setAttribute('colspan', '4');
        tdEmpty.className = 'ui-muted';
        tdEmpty.textContent = t('build.entries.empty');
        trEmpty.appendChild(tdEmpty);
        body.appendChild(trEmpty);
      }
    }
    setText(el('ui-build-entries-count'), entries.length ? String(entries.length) : '');
  }

  function renderElfSelect() {
    var st = stateApi.get();
    var select = el('ui-build-elf-select');
    if (!select) {
      return;
    }
    select.textContent = '';
    (st.elfs || []).forEach(function (item) {
      var option = document.createElement('option');
      option.value = item.name || item;
      option.textContent = item.name || item;
      select.appendChild(option);
    });
    if (st.selectedElf) {
      select.value = st.selectedElf;
    }
  }

  function renderProbe() {
    var probe = stateApi.get().probe || {};
    var iface = el('ui-build-probe-interface');
    var transport = el('ui-build-probe-transport');
    var target = el('ui-build-probe-target');
    var speed = el('ui-build-probe-speed');
    var verify = el('ui-build-probe-verify');
    var erase = el('ui-build-probe-erase');
    if (iface) iface.value = probe.interface || '';
    if (transport) transport.value = probe.transport || 'swd';
    if (target) target.value = probe.target || '';
    if (speed) speed.value = String(probe.speed || 1000);
    if (verify) verify.checked = !!probe.verify;
    if (erase) erase.checked = !!probe.erase;
  }

  function renderPacket() {
    var packet = stateApi.get().packet || {};
    var enabled = el('ui-build-packet-enabled');
    var root = el('ui-build-packet-root');
    if (enabled) enabled.checked = !!packet.enabled;
    if (root) root.value = packet.root || '';
  }

  function selectProduct(productId) {
    var st = stateApi.get();
    var products = (st.data && st.data.products) || [];
    var product = null;
    products.forEach(function (item) {
      if (item.id === productId) {
        product = item;
      }
    });
    if (!product) {
      return;
    }
    st.selectedProductId = product.id;
    st.entries = product.entries || [];
    st.selectedPreset = st.entries[0] ? st.entries[0].preset : '';
    st.elfs = product.elfs || [];
    st.selectedElf = st.elfs[0] ? (st.elfs[0].name || st.elfs[0]) : '';
    st.probe = copyObj(product.probe || st.probe);
    renderProducts();
    renderEntries();
    renderElfSelect();
    renderProbe();
    renderCmake();
    renderCmakeEditor();
  }

  function selectEntry(preset) {
    var st = stateApi.get();
    st.selectedPreset = preset || '';
    renderEntries();
    var select = el('ui-build-elf-select');
    if (select) {
      select.value = st.selectedElf || '';
    }
    renderCmake();
    renderCmakeEditor();
  }

  function resetPacketRoot() {
    var st = stateApi.get();
    if (!st.packet) {
      st.packet = { enabled: false, root: '' };
    }
    st.packet.root = '..\\firmware_packet';
    var root = el('ui-build-packet-root');
    if (root) {
      root.value = st.packet.root;
    }
  }

  /* ---------------- 环境页 ---------------- */
  function renderEnv() {
    var st = stateApi.get();
    var env = st.env || { ready: false, tools: [] };
    var tools = env.tools || [];
    var body = el('ui-env-tools-body');
    if (body) {
      body.textContent = '';
      tools.forEach(function (tool) {
        var tr = document.createElement('tr');
        tr.appendChild(makeCell('component', tool.component));
        tr.appendChild(makeCell('expected', tool.expected));
        tr.appendChild(makeCell('actual', tool.actual || '—'));
        tr.appendChild(makeCell('path', tool.path || ''));
        var tdStatus = document.createElement('td');
        tdStatus.setAttribute('data-column', 'status');
        tdStatus.appendChild(makeBadge(tool.ok ? 'ok' : 'error', t(tool.ok ? 'env.status.ok' : 'env.status.missing')));
        tr.appendChild(tdStatus);
        body.appendChild(tr);
      });
    }
    var emptyBox = el('ui-env-tools-empty');
    var wrap = qs('#ui-env-tools-table');
    if (emptyBox) emptyBox.hidden = tools.length > 0;
    if (wrap && wrap.parentElement) wrap.parentElement.hidden = tools.length === 0;
    setText(el('ui-env-ready'), t(env.ready ? 'env.status.ok' : 'env.status.missing'));
    var missing = tools.filter(function (tool) { return !tool.ok; }).map(function (tool) { return tool.component; });
    var missingNote = el('ui-env-missing-note');
    if (missingNote) {
      missingNote.hidden = missing.length === 0;
      missingNote.textContent = missing.length ? tFormat('env.missing.note', { items: missing.join(', ') }) : '';
    }
  }

  /* ---------------- VS Code 页 ---------------- */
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

        /* 档位（Debug / Release，可手输自定义档位在 Phase 2 接入） */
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

        /* 优化等级（下拉；自定义值可在 Phase 2 手输） */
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

        /* 自定义 / 还原 */
        var tdCustom = document.createElement('td');
        tdCustom.setAttribute('data-column', 'custom');
        var customBtn = makeButton('vscode.variant.custom', 'vscode.custom', { variant: variant.variant });
        customBtn.className = 'ui-btn ui-btn--sm';
        customBtn.title = t('vscode.customTitle');
        tdCustom.appendChild(customBtn);
        tr.appendChild(tdCustom);

        var tdRestore = document.createElement('td');
        tdRestore.setAttribute('data-column', 'restore');
        var restoreBtn = makeButton('vscode.variant.restore', 'vscode.restoreDefault', { variant: variant.variant });
        restoreBtn.className = 'ui-btn ui-btn--sm';
        restoreBtn.title = t('vscode.restoreTitle');
        tdRestore.appendChild(restoreBtn);
        tr.appendChild(tdRestore);

        /* LTO / printf 浮点 / 生成 attach */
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

        /* 说明（mock 用 labels 键表示提示，JS 不写死中文） */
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
    setText(el('ui-vscode-counts'), tFormat('vscode.counts', {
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

  /* ---------------- CMake 页 ---------------- */
  function cmakeContextText() {
    var st = stateApi.get();
    var products = (st.data && st.data.products) || [];
    var product = null;
    products.forEach(function (item) {
      if (item.id === st.selectedProductId) {
        product = item;
      }
    });
    if (!product) {
      return t('cmake.context.empty');
    }
    return (product.name || product.id) + ' / ' + (st.selectedPreset || '—');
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
      st.cmake.text = st.cmake.openFile && st.cmake.files ? (st.cmake.files[st.cmake.openFile] || '') : '';
    }
  }

  function showCmakeSubtab(subtab) {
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
    var st = stateApi.get();
    if (!st.cmake || !path || !st.cmake.files || !Object.prototype.hasOwnProperty.call(st.cmake.files, path)) {
      UI.toast('info', t('common.phase1.placeholder'));
      return;
    }
    st.cmake.openFile = path;
    st.cmake.text = st.cmake.files[path] || '';
    renderCmakeEditor();
  }

  /* ---------------- 模态：产品管理 ---------------- */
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
    setText(el('ui-products-summary'), records.length ? t('products.summary') : t('common.phase1.noData'));
    showProductsEditor(false);
  }

  function showProductsEditor(show) {
    var editor = el('ui-products-editor');
    if (editor) {
      editor.hidden = !show;
    }
  }

  /* ---------------- 模态：产物管理 ---------------- */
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
    setText(el('ui-artifacts-selected-count'), tFormat('artifacts.selected', { selected: checked.length, dirs: dirs }));
  }

  function toggleArtifactChecks(checked) {
    qsa('[data-role="artifact-check"]').forEach(function (box) {
      box.checked = !!checked;
    });
    updateArtifactSelection();
  }

  /* ---------------- 模态：合并烧录 ---------------- */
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

  /* ---------------- 模态：Git 对话框组 ---------------- */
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

  /* ---------------- 模态：快捷键 ---------------- */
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

  /* ---------------- 模态：目录浏览器 ---------------- */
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

  /* ---------------- 全量渲染 ---------------- */
  function renderAll() {
    renderProducts();
    renderEntries();
    renderElfSelect();
    renderProbe();
    renderPacket();
    renderEnv();
    renderVscode();
    renderCmake();
    renderCmakeEditor();
    renderArtifacts();
    renderProductsDialog();
    renderMerge();
    renderGit();
    renderShortcuts();
    renderDirBrowser();
    renderStatus();
    renderLogs();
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
    /* 日志面板只在构建页显示（与旧 Tk 版一致） */
    qsa('[data-shell-log]').forEach(function (shell) {
      shell.hidden = name !== 'build';
    });
  }

  function updateScenarioButtons() {
    var current = stateApi.get().scenario;
    qsa('[data-action="preview.scenario.select"]').forEach(function (btn) {
      btn.classList.toggle('is-active', btn.getAttribute('data-scenario') === current);
    });
  }

  function applyScenario(name) {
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

    stateApi.set({
      scenario: scenarioName,
      data: data,
      selectedProductId: first ? first.id : '',
      entries: first ? (first.entries || []) : [],
      selectedPreset: first && first.entries && first.entries[0] ? first.entries[0].preset : '',
      elfs: first ? (first.elfs || []) : [],
      selectedElf: first && first.elfs && first.elfs[0] ? (first.elfs[0].name || first.elfs[0]) : '',
      probe: copyObj((first && first.probe) || { interface: '', transport: 'swd', target: '', speed: 1000, verify: false, erase: false }),
      packet: copyObj(data.packet || { enabled: false, root: '' }),
      env: data.env || { ready: false, tools: [] },
      vscode: vscode,
      cmake: cmake,
      artifacts: artifacts,
      productRecords: data.productRecords || [],
      merge: copyObj(data.merge || {}),
      git: copyObj(data.git || {}),
      shortcuts: (data.shortcuts || []).map(function (item) {
        return { actionKey: item.actionKey, key: item.key, combo: item.combo || '' };
      }),
      dirbrowser: copyObj(data.dirbrowser || { drives: [], path: '', entries: [] }),
      logs: (data.logs || []).slice(),
      status: copyObj(data.status || { textKey: 'status.ready', percent: 0, errors: 0, warnings: 0 })
    });
    var updated = stateApi.get();
    updated.lastCommand = lastCmdOf(updated.logs);
    renderAll();
    updateScenarioButtons();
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

  /* ---------------- file:// 直接打开 preview.html 的保护 ---------------- */
  function showFileWarning() {
    var warning = el('ui-preview-file-warning');
    if (warning) {
      warning.hidden = false;
    }
    qsa('.preview-toolbar, .app-tabs, .app-main, [data-shell-log], .app-statusbar').forEach(function (node) {
      node.hidden = true;
    });
  }

  /* ---------------- 事件监听（change 类，不走 data-action） ---------------- */
  function bindChangeListeners() {
    document.addEventListener('change', function (event) {
      var target = event.target;
      if (!target || target.nodeType !== 1) {
        return;
      }
      if (target.getAttribute('data-bind') === 'cmake.cache.show-internal') {
        var st = stateApi.get();
        if (st.cmake) {
          st.cmake.showInternal = !!target.checked;
        }
        renderCmakeCache();
        return;
      }
      if (target.getAttribute('data-role') === 'artifact-check') {
        updateArtifactSelection();
      }
    }, false);
  }

  /* ---------------- 启动 ---------------- */
  function loadFragments() {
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

  function boot() {
    UI.ready(function () {
      var mode = document.body.getAttribute('data-mode') || 'app';
      stateApi.set({ mode: mode });
      if (mode === 'preview' && global.location.protocol === 'file:') {
        showFileWarning();
        return;
      }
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

        var params = new URLSearchParams(global.location.search || '');
        var requested = mode === 'preview' ? (params.get('scenario') || 'default') : 'default';
        applyScenario(requested);

        var requestedView = params.get('view') || config.defaultView || 'build';
        showView(VIEWS.indexOf(requestedView) >= 0 ? requestedView : 'build');
      }).catch(function (error) {
        if (global.console && console.error) {
          console.error('[build-gui] static assets failed to load:', error);
        }
        UI.toast('error', t('common.phase1.noData'));
      });
    });
  }

  /* 暴露给 actions.js 调用 */
  global.BotyardApp = {
    showView: showView,
    applyScenario: applyScenario,
    toggleTheme: toggleTheme,
    selectProduct: selectProduct,
    selectEntry: selectEntry,
    resetPacketRoot: resetPacketRoot,
    clearLog: clearLog,
    showVscodePreview: showVscodePreview,
    showCmakeSubtab: showCmakeSubtab,
    toggleTreeNode: toggleTreeNode,
    openCmakeFile: openCmakeFile,
    showProductsEditor: showProductsEditor,
    toggleArtifactChecks: toggleArtifactChecks,
    resetMergeBase: resetMergeBase,
    toggleGitCommitChecks: toggleGitCommitChecks,
    showWorktreeCreateForm: showWorktreeCreateForm,
    clearAllShortcuts: clearAllShortcuts
  };

  boot();
}(window));
