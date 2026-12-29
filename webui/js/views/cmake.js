/* ==========================================================================
   build-gui CMake 页视图（webui/js/views/cmake.js）
   --------------------------------------------------------------------------
   三个子页签（契约 3.10；对应旧 Tk cmake_ui.py）：
     1) 编辑：文件树懒加载（GET /api/cmake/tree）、打开文件（GET /api/cmake/read，
        行号/可编辑白名单与只读提示/轻量 CMake 高亮/查找替换 Ctrl+F/未保存标记）、
        保存与保存并配置（POST /api/cmake/save，处理 409 confirm_presets /
        external_change 确认重发、403 readonly）、在 VS Code 打开（POST /api/open）；
     2) 注入配置：GET /api/cmake/inject 初始化；add/update/preview/generate/remove
        （include 目录/文件 + 宏定义，上移/下移/删除、预览、生成、生成并配置、移除）；
     3) 缓存变量：GET /api/cmake/cache（跟随当前构建目标；显示内部/CMAKE_ 变量），
        BOOL 下拉/文本编辑（双击或点击值），应用并配置 POST /api/cmake/cache/apply
        （统一前台 job 锁：409 busy 提示；完成后由 app.js 的 job_done extra.changes
        回调 onCacheJobDone 清空改动并重拉缓存）。
   预览模式（preview.html）使用 mock 场景数据，只做本地展示/提示，不访问后端。
   文案一律通过 labels 键读取。
   ========================================================================== */
(function (global) {
  'use strict';

  var UI = global.BotyardUI;
  var stateApi = global.BotyardState;

  var treeRequestSeq = 0;
  var cacheRequestSeq = 0;
  var injectRequestSeq = 0;
  var fileRequestSeq = 0;

  function app() {
    return global.BotyardApp || {};
  }

  function api() {
    return global.BotyardApi;
  }

  function isMock() {
    return !!(api() && api().isMock);
  }

  function t(key) {
    return UI.labelText(key);
  }

  function tf(key, vars) {
    return app().tf ? app().tf(key, vars) : t(key);
  }

  function el(id) {
    return document.getElementById(String(id));
  }

  function qsa(selector, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(selector));
  }

  function setText(node, text) {
    if (node) {
      node.textContent = text == null ? '' : String(text);
    }
  }

  function showError(err, fallbackKey) {
    if (app().showError) {
      app().showError(err, fallbackKey);
    } else if (err) {
      UI.toast('error', err.message || t('error.unknown'));
    }
  }

  function placeholder() {
    UI.toast('info', t(isMock() ? 'common.phase1.placeholder' : 'common.phase2b.placeholder'));
  }

  function productById(productId) {
    var products = stateApi.get().products || [];
    for (var i = 0; i < products.length; i += 1) {
      if (products[i].id === productId) {
        return products[i];
      }
    }
    return null;
  }

  function productDisplayName(product) {
    return product && (product.display_name || product.name || product.id) || '';
  }

  function cm() {
    var st = stateApi.get();
    if (!st.cmake || typeof st.cmake !== 'object') {
      st.cmake = {};
    }
    var c = st.cmake;
    if (!Array.isArray(c.injectPaths)) {
      c.injectPaths = [];
    }
    if (!Array.isArray(c.injectDefines)) {
      c.injectDefines = [];
    }
    if (!c.cacheState || typeof c.cacheState !== 'object') {
      c.cacheState = { exists: false, path: '', variables: [], hiddenCount: 0, hint: '', changes: {}, editing: '', loading: false };
    }
    if (!c.cacheState.changes || typeof c.cacheState.changes !== 'object') {
      c.cacheState.changes = {};
    }
    if (!c.nodes || typeof c.nodes !== 'object') {
      c.nodes = {};
    }
    if (!c.expanded || typeof c.expanded !== 'object') {
      c.expanded = {};
    }
    if (!Array.isArray(c.cache)) {
      c.cache = [];
    }
    return c;
  }

  function currentProductId() {
    return stateApi.get().selectedProductId || '';
  }

  function currentPreset() {
    return stateApi.get().selectedPreset || '';
  }

  function basename(path) {
    var text = String(path || '');
    var parts = text.split(/[\\/]/);
    return parts[parts.length - 1] || text;
  }

  /* ======================================================================
     上下文 / 加载
     ====================================================================== */
  function contextText() {
    var st = stateApi.get();
    var product = productById(st.selectedProductId);
    if (!product) {
      return t('cmake.context.empty');
    }
    return productDisplayName(product) + ' / ' + (st.selectedPreset || '—');
  }

  function resetForNoProduct() {
    var c = cm();
    c.productId = '';
    c.preset = '';
    c.contextProduct = '';
    c.contextPreset = '';
    c.treeRoot = '';
    c.nodes = {};
    c.expanded = {};
    c.openPath = '';
    c.openRelative = '';
    c.meta = null;
    c.editable = false;
    c.readOnly = true;
    c.text = '';
    c.originalText = '';
    c.dirty = false;
    c.injectPaths = [];
    c.injectDefines = [];
    c.genPath = '';
    c.genRel = '';
    c.generatedExists = false;
    c.hookPresent = false;
    c.cacheState = { exists: false, path: '', variables: [], hiddenCount: 0, hint: '', changes: {}, editing: '', loading: false };
  }

  function ensureMockFileState() {
    var c = cm();
    if (!isMock()) {
      return;
    }
    var files = c.files && typeof c.files === 'object' ? c.files : {};
    if (!c.files) {
      c.files = files;
    }
    if (!c.openPath || !Object.prototype.hasOwnProperty.call(files, c.openPath)) {
      if (c.openFile && Object.prototype.hasOwnProperty.call(files, c.openFile)) {
        c.openPath = c.openFile;
      } else {
        var keys = Object.keys(files);
        c.openPath = keys[0] || '';
      }
      c.text = c.openPath ? (files[c.openPath] || '') : '';
      c.originalText = c.text;
      c.dirty = false;
    }
    if (c.openPath) {
      c.displayPath = c.openPath;
      c.editable = isEditableRelative(c.openPath);
      c.readOnly = !c.editable;
    } else {
      c.editable = false;
      c.readOnly = true;
    }
  }

  function ensureLoaded() {
    var c = cm();
    if (isMock()) {
      /* 预览：把 mock 的 cmake 字段映射到编辑器状态 */
      ensureMockFileState();
      render();
      return;
    }
    var st = stateApi.get();
    var product = st.selectedProductId || '';
    var preset = st.selectedPreset || '';
    if (!product) {
      resetForNoProduct();
      render();
      return;
    }
    if (c.contextProduct === product && c.contextPreset === preset && c.contextLoaded) {
      render();
      return;
    }
    loadContext(product, preset, false);
  }

  function loadContext(productId, preset, keepFile) {
    var c = cm();
    var changedProduct = c.contextProduct !== productId;
    c.productId = productId;
    c.preset = preset;
    c.contextProduct = productId;
    c.contextPreset = preset;
    c.contextLoaded = true;
    c.status = '';
    if (changedProduct) {
      c.treeRoot = '';
      c.nodes = {};
      c.expanded = {};
      c.openPath = '';
      c.openRelative = '';
      c.meta = null;
      c.editable = false;
      c.readOnly = true;
      c.text = '';
      c.originalText = '';
      c.dirty = false;
      c.genPath = '';
      c.genRel = '';
      c.generatedExists = false;
      c.hookPresent = false;
    }
    render();
    loadTree('');
    loadInject();
    loadCache();
    if (!keepFile && (!c.openPath || changedProduct)) {
      openDefaultFile();
    } else if (c.openPath && !c.dirty && !isMock()) {
      openFile(c.openPath, { silent: true, force: true });
    }
  }

  function openDefaultFile() {
    var c = cm();
    if (isMock()) {
      return;
    }
    var product = productById(currentProductId());
    if (!product || !product.root) {
      return;
    }
    var root = String(product.root).replace(/\\/g, '/');
    var path = root + '/CMakeLists.txt';
    openFile(path, { silent: true, defaultFile: true });
  }

  function refreshAll() {
    var c = cm();
    if (isMock()) {
      placeholder();
      return;
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    loadTree('');
    loadInject();
    loadCache();
    if (c.openPath) {
      openFile(c.openPath, { silent: true });
    } else {
      openDefaultFile();
    }
  }

  /* ======================================================================
     文件树（懒加载）
     ====================================================================== */
  function treeNode(path) {
    var c = cm();
    var node = c.nodes[path];
    if (!node) {
      node = { path: path, entries: [], loaded: false, loading: false, error: '' };
      c.nodes[path] = node;
    }
    return node;
  }

  function loadTree(path, opts) {
    var options = opts || {};
    var c = cm();
    if (isMock()) {
      renderTree();
      return Promise.resolve(null);
    }
    var productId = currentProductId();
    if (!productId) {
      renderTree();
      return Promise.resolve(null);
    }
    var product = productById(productId);
    var root = product && product.root ? String(product.root) : '';
    if (!path) {
      path = root;
    }
    if (!path) {
      renderTree();
      return Promise.resolve(null);
    }
    var node = treeNode(path);
    node.loading = true;
    node.error = '';
    c.treeRoot = root;
    renderTree();
    var seq = ++treeRequestSeq;
    var payload = { product: productId };
    if (path && path !== root) {
      payload.path = path;
    }
    var promise = api().call('cmake.tree', payload).then(function (res) {
      if (seq !== treeRequestSeq && !options.keepSeq) {
        /* 只丢弃同一路径的过期响应；其他路径的懒加载仍写入自己的节点 */
      }
      var target = treeNode(path);
      target.entries = Array.isArray(res && res.entries) ? res.entries : [];
      target.loaded = true;
      target.loading = false;
      target.error = '';
      if (path === root) {
        c.treeRoot = res && res.path ? res.path : root;
      }
      renderTree();
      return res;
    }, function (err) {
      var target = treeNode(path);
      target.loading = false;
      target.loaded = false;
      target.error = err && err.message ? err.message : t('cmake.tree.error');
      renderTree();
      if (!options.silent) {
        showError(err, 'cmake.tree.error');
      }
      return null;
    });
    return promise;
  }

  function findEntry(path) {
    var c = cm();
    var keys = Object.keys(c.nodes || {});
    for (var i = 0; i < keys.length; i += 1) {
      var entries = c.nodes[keys[i]].entries || [];
      for (var j = 0; j < entries.length; j += 1) {
        if (entries[j].path === path) {
          return entries[j];
        }
      }
    }
    return null;
  }

  function toggleTree(path) {
    var c = cm();
    if (isMock()) {
      return;
    }
    var entry = findEntry(path);
    if (entry && !entry.is_dir) {
      openFile(path);
      return;
    }
    var node = c.nodes[path];
    if (node && node.loaded) {
      c.expanded[path] = !c.expanded[path];
      renderTree();
      return;
    }
    c.expanded[path] = true;
    loadTree(path, { silent: false });
  }

  function buildRealNodes(parent, path, depth) {
    var c = cm();
    var node = c.nodes[path];
    if (!node || depth > 12) {
      return;
    }
    var entries = node.entries || [];
    entries.forEach(function (entry) {
      var li = document.createElement('li');
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'file-tree__node';
      var icon = document.createElement('span');
      icon.className = 'file-tree__icon';
      var name = document.createElement('span');
      name.className = 'file-tree__name';
      name.textContent = entry.name || '';
      if (entry.is_dir) {
        var expanded = !!c.expanded[entry.path];
        icon.textContent = expanded ? '▾' : '▸';
        btn.setAttribute('data-action', 'cmake.tree.toggle');
        btn.setAttribute('data-path', entry.path);
        btn.appendChild(icon);
        btn.appendChild(name);
        li.appendChild(btn);
        if (expanded) {
          var ul = document.createElement('ul');
          var childNode = c.nodes[entry.path];
          if (childNode && childNode.loading) {
            var loadingLi = document.createElement('li');
            loadingLi.className = 'file-tree__empty';
            loadingLi.textContent = t('cmake.tree.loading');
            ul.appendChild(loadingLi);
          } else if (childNode && childNode.error) {
            var errLi = document.createElement('li');
            errLi.className = 'file-tree__empty';
            errLi.textContent = childNode.error;
            ul.appendChild(errLi);
          } else if (childNode && childNode.loaded) {
            buildRealNodes(ul, entry.path, depth + 1);
          }
          li.appendChild(ul);
        }
      } else {
        icon.textContent = '·';
        btn.setAttribute('data-action', 'cmake.file.open');
        btn.setAttribute('data-path', entry.path);
        btn.setAttribute('data-relative', entry.relative || '');
        btn.title = entry.editable ? t('cmake.tree.editable') : t('cmake.tree.readonly');
        if (entry.editable) {
          btn.classList.add('is-editable');
        }
        if (c.openPath && c.openPath === entry.path) {
          btn.classList.add('is-active');
        }
        btn.appendChild(icon);
        btn.appendChild(name);
        li.appendChild(btn);
      }
      parent.appendChild(li);
    });
  }

  function renderMockTree(list) {
    var c = cm();
    var tree = Array.isArray(c.tree) ? c.tree : [];
    (tree || []).forEach(function (node) {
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
        if (Array.isArray(node.children) && node.children.length) {
          var ul = document.createElement('ul');
          renderMockTreeNodes(ul, node.children);
          li.appendChild(ul);
        }
      } else {
        icon.textContent = '·';
        btn.setAttribute('data-action', 'cmake.file.open');
        btn.setAttribute('data-path', node.path || node.name || '');
        if (c.openPath && (c.openPath === node.path || c.openPath === node.name)) {
          btn.classList.add('is-active');
        }
        btn.appendChild(icon);
        btn.appendChild(name);
        li.appendChild(btn);
      }
      list.appendChild(li);
    });
  }

  function renderMockTreeNodes(parent, nodes) {
    var c = cm();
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
        if (Array.isArray(node.children) && node.children.length) {
          var ul = document.createElement('ul');
          renderMockTreeNodes(ul, node.children);
          li.appendChild(ul);
        }
      } else {
        icon.textContent = '·';
        btn.setAttribute('data-action', 'cmake.file.open');
        btn.setAttribute('data-path', node.path || node.name || '');
        if (c.openPath && (c.openPath === node.path || c.openPath === node.name)) {
          btn.classList.add('is-active');
        }
        btn.appendChild(icon);
        btn.appendChild(name);
        li.appendChild(btn);
      }
      parent.appendChild(li);
    });
  }

  function renderTree() {
    var c = cm();
    var list = el('ui-cmake-tree');
    if (!list) {
      return;
    }
    list.textContent = '';
    var empty = el('ui-cmake-tree-empty');
    if (isMock()) {
      renderMockTree(list);
      if (empty) {
        empty.hidden = list.children.length > 0;
      }
      return;
    }
    if (c.treeRoot) {
      var rootNode = c.nodes[c.treeRoot];
      if (rootNode && rootNode.loading) {
        var loading = document.createElement('li');
        loading.className = 'file-tree__empty';
        loading.textContent = t('cmake.tree.loading');
        list.appendChild(loading);
      } else if (rootNode && rootNode.error) {
        var errLi = document.createElement('li');
        errLi.className = 'file-tree__empty';
        errLi.textContent = rootNode.error;
        list.appendChild(errLi);
      } else if (rootNode && rootNode.loaded) {
        buildRealNodes(list, c.treeRoot, 0);
      }
    }
    if (empty) {
      empty.hidden = list.children.length > 0 || !!c.loadingTree;
    }
  }

  /* ======================================================================
     编辑器
     ====================================================================== */
  function escapeHtml(text) {
    return String(text)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
  }

  /* 轻量 CMake 高亮：注释 #、字符串 "..."、变量 ${...}、行首命令名 */
  function highlightCmake(text) {
    var src = String(text == null ? '' : text);
    var out = [];
    var i = 0;
    var len = src.length;
    var lineStart = true;
    function plain(chunk) {
      if (chunk) {
        out.push(escapeHtml(chunk));
      }
    }
    while (i < len) {
      var ch = src.charAt(i);
      if (ch === '\n') {
        out.push('\n');
        lineStart = true;
        i += 1;
        continue;
      }
      if (lineStart) {
        /* 行首：空白后跟命令名 + 可选空格 + '(' 视为命令 */
        var wsEnd = i;
        while (wsEnd < len && (src.charAt(wsEnd) === ' ' || src.charAt(wsEnd) === '\t' || src.charAt(wsEnd) === '\r')) {
          wsEnd += 1;
        }
        if (wsEnd > i) {
          plain(src.slice(i, wsEnd));
          i = wsEnd;
        }
        var cmdMatch = /^[A-Za-z_][A-Za-z0-9_]*/.exec(src.slice(i));
        if (cmdMatch) {
          var afterName = i + cmdMatch[0].length;
          var look = afterName;
          while (look < len && (src.charAt(look) === ' ' || src.charAt(look) === '\t')) {
            look += 1;
          }
          if (src.charAt(look) === '(') {
            out.push('<span class="cmake-hl-command">' + escapeHtml(cmdMatch[0]) + '</span>');
            i = afterName;
            lineStart = false;
            continue;
          }
        }
        lineStart = false;
      }
      if (ch === '#') {
        var end = src.indexOf('\n', i);
        if (end < 0) {
          end = len;
        }
        out.push('<span class="cmake-hl-comment">' + escapeHtml(src.slice(i, end)) + '</span>');
        i = end;
        continue;
      }
      if (ch === '"') {
        var j = i + 1;
        var closed = false;
        while (j < len) {
          var cj = src.charAt(j);
          if (cj === '\\' && j + 1 < len) {
            j += 2;
            continue;
          }
          if (cj === '"') {
            closed = true;
            j += 1;
            break;
          }
          if (cj === '\n') {
            break;
          }
          j += 1;
        }
        out.push('<span class="cmake-hl-string">' + escapeHtml(src.slice(i, closed ? j : j)) + '</span>');
        i = j;
        continue;
      }
      if (ch === '$' && src.charAt(i + 1) === '{') {
        var k = src.indexOf('}', i + 2);
        if (k > 0) {
          out.push('<span class="cmake-hl-var">' + escapeHtml(src.slice(i, k + 1)) + '</span>');
          i = k + 1;
          continue;
        }
      }
      /* 普通文本：连续收集到下一个特殊字符 */
      var start = i;
      i += 1;
      while (i < len) {
        var c2 = src.charAt(i);
        if (c2 === '\n' || c2 === '#' || c2 === '"' || (c2 === '$' && src.charAt(i + 1) === '{')) {
          break;
        }
        i += 1;
      }
      plain(src.slice(start, i));
    }
    var result = out.join('');
    if (result.charAt(result.length - 1) === '\n') {
      result += ' ';
    }
    return result;
  }

  function isEditableRelative(rel) {
    var value = String(rel || '').replace(/\\/g, '/');
    if (value === 'CMakeLists.txt') {
      return true;
    }
    if (value === 'CMakePresets.json' || value === 'CMakeUserPresets.json') {
      return true;
    }
    if (value.indexOf('cmake/') === 0 && /\.cmake$/i.test(value) && value !== 'cmake/botyard-gui.cmake') {
      return true;
    }
    if (value.indexOf('tools/debug/') === 0 && /\.cfg$/i.test(value)) {
      return true;
    }
    return false;
  }

  function relativeOfProduct(path, product) {
    var p = String(path || '').replace(/\\/g, '/');
    var root = String(product && product.root || '').replace(/\\/g, '/');
    if (root && p.toLowerCase().indexOf(root.toLowerCase()) === 0) {
      return p.slice(root.length).replace(/^\/+/, '');
    }
    return p;
  }

  function updateGutter(text) {
    var c = cm();
    var gutter = el('ui-cmake-editor-gutter');
    if (!gutter) {
      return;
    }
    var lineCount = text ? String(text).split('\n').length : 0;
    if (!c.openPath && !text) {
      lineCount = 1;
    }
    var lines = [];
    for (var i = 1; i <= lineCount; i += 1) {
      lines.push(String(i));
    }
    gutter.textContent = lines.join('\n');
    gutter.setAttribute('aria-label', t('cmake.editor.lineNumbers'));
  }

  function updateHighlight() {
    var c = cm();
    var highlight = el('ui-cmake-editor-highlight');
    var code = el('ui-cmake-editor-code');
    var show = !!c.openPath && !c.readOnly;
    if (code) {
      code.classList.toggle('is-highlighted', show);
    }
    if (!highlight) {
      return;
    }
    highlight.hidden = !show;
    if (show) {
      highlight.innerHTML = highlightCmake(c.text || '');
    } else {
      highlight.textContent = '';
    }
  }

  function updateEditorHeader() {
    var c = cm();
    var textarea = el('ui-cmake-editor');
    var openLabel = el('ui-cmake-open-file');
    if (openLabel) {
      if (!c.openPath) {
        openLabel.textContent = t('cmake.openFile.empty');
      } else {
        var suffix = c.readOnly ? ' ' + t('cmake.editor.readonlyTag') : '';
        if (c.dirty) {
          suffix += ' · ' + t('cmake.editor.dirtyTag');
        }
        openLabel.textContent = (c.displayPath || c.openPath) + suffix;
      }
    }
    var hint = el('ui-cmake-editor-readonly-hint');
    if (hint) {
      if (!c.openPath) {
        hint.textContent = t('cmake.editor.readonlyHint');
      } else if (c.readOnly) {
        hint.textContent = t('cmake.editor.readonlyHintFile');
      } else {
        hint.textContent = t('cmake.editor.editableHint');
      }
    }
    var status = el('ui-cmake-editor-status');
    if (status) {
      status.hidden = !c.editorStatus;
      status.textContent = c.editorStatus || '';
    }
    if (textarea) {
      textarea.readOnly = !c.openPath || c.readOnly;
      textarea.setAttribute('aria-readonly', textarea.readOnly ? 'true' : 'false');
    }
  }

  function attachEditorListeners() {
    var textarea = el('ui-cmake-editor');
    if (!textarea || textarea.getAttribute('data-wired') === '1') {
      return;
    }
    textarea.setAttribute('data-wired', '1');
    textarea.addEventListener('input', function () {
      var c = cm();
      c.text = textarea.value;
      c.dirty = c.text !== c.originalText;
      updateGutter(c.text);
      updateHighlight();
      updateEditorHeader();
    }, false);
    textarea.addEventListener('scroll', function () {
      var gutter = el('ui-cmake-editor-gutter');
      var highlight = el('ui-cmake-editor-highlight');
      if (gutter) {
        gutter.scrollTop = textarea.scrollTop;
      }
      if (highlight) {
        highlight.scrollTop = textarea.scrollTop;
        highlight.scrollLeft = textarea.scrollLeft;
      }
    }, false);
    textarea.addEventListener('keydown', function (event) {
      if ((event.ctrlKey || event.metaKey) && !event.altKey &&
        String(event.key || '').toLowerCase() === 's') {
        event.preventDefault();
        save(false);
      } else if ((event.ctrlKey || event.metaKey) && !event.altKey &&
        String(event.key || '').toLowerCase() === 'f') {
        event.preventDefault();
        focusFind();
      }
    }, false);
  }

  function renderEditor() {
    var c = cm();
    attachEditorListeners();
    var textarea = el('ui-cmake-editor');
    if (textarea && textarea.value !== (c.text || '')) {
      textarea.value = c.text || '';
    }
    updateGutter(c.text || '');
    updateHighlight();
    updateEditorHeader();
  }

  function showUnsavedChoice() {
    var choose = app().choose;
    if (typeof choose !== 'function') {
      return Promise.resolve('discard');
    }
    return choose(t('cmake.editor.unsavedTitle'), t('cmake.editor.unsavedMessage'), [
      { value: 'save', label: t('common.dialog.save'), kind: 'primary' },
      { value: 'discard', label: t('common.dialog.discard'), kind: 'default' },
      { value: 'cancel', label: t('common.dialog.cancel'), kind: 'default' }
    ]);
  }

  function openFile(path, opts) {
    var options = opts || {};
    var c = cm();
    if (!path) {
      return Promise.resolve(null);
    }
    if (c.loadingFile) {
      return Promise.resolve(null);
    }
    if (isMock()) {
      var key = path;
      var files = c.files && typeof c.files === 'object' ? c.files : {};
      if (!Object.prototype.hasOwnProperty.call(files, key)) {
        var found = Object.keys(files).filter(function (name) {
          return name === path || path.replace(/\\/g, '/').slice(-name.length) === name;
        })[0];
        if (!found) {
          return Promise.resolve(null);
        }
        key = found;
      }
      c.openPath = key;
      c.displayPath = key;
      c.text = files[key] || '';
      c.originalText = c.text;
      c.dirty = false;
      c.editable = isEditableRelative(key);
      c.readOnly = !c.editable;
      c.editorStatus = t(c.readOnly ? 'cmake.editor.readonlyTag' : 'cmake.editor.editableTag');
      renderTree();
      renderEditor();
      return Promise.resolve(null);
    }
    var go = function () {
      c.loadingFile = true;
      c.editorStatus = t('cmake.editor.loading');
      renderEditor();
      var productId = currentProductId();
      var seq = ++fileRequestSeq;
      return api().call('cmake.read', { product: productId, path: path }).then(function (res) {
        c.loadingFile = false;
        if (seq !== fileRequestSeq) {
          return null;
        }
        c.openPath = res && res.path ? String(res.path) : path;
        var product = productById(productId);
        c.openRelative = relativeOfProduct(c.openPath, product);
        c.displayPath = c.openRelative || c.openPath;
        c.meta = res && res.meta && typeof res.meta === 'object' ? res.meta : null;
        c.editable = !!(res && res.editable) && !(res && res.read_only);
        c.readOnly = !c.editable;
        c.text = res && res.text != null ? String(res.text) : '';
        c.originalText = c.text;
        c.dirty = false;
        c.editorStatus = t(c.editable ? 'cmake.editor.openedEditable' : 'cmake.editor.openedReadonly');
        renderTree();
        renderEditor();
        return res;
      }, function (err) {
        c.loadingFile = false;
        if (options.silent && err && (err.status === 404 || err.code === 'file_not_found')) {
          c.editorStatus = '';
          renderEditor();
          return null;
        }
        c.editorStatus = err && err.message ? err.message : t('cmake.editor.openFailed');
        showError(err, 'cmake.editor.openFailed');
        renderEditor();
        return null;
      });
    };
    if (c.dirty && !options.force && c.openPath && c.openPath !== path) {
      return showUnsavedChoice().then(function (choice) {
        if (choice === 'cancel' || choice === null || choice === undefined) {
          return null;
        }
        if (choice === 'save') {
          return save(false).then(function (saved) {
            if (!saved) {
              return null;
            }
            return go();
          });
        }
        return go();
      });
    }
    return go();
  }

  /* ---------------- 查找 / 替换 ---------------- */
  function focusFind() {
    var input = el('ui-cmake-editor-find');
    if (input) {
      input.focus();
      if (typeof input.select === 'function') {
        input.select();
      }
    }
  }

  function findNext() {
    var c = cm();
    var textarea = el('ui-cmake-editor');
    var input = el('ui-cmake-editor-find');
    if (!textarea || !input) {
      return false;
    }
    var needle = String(input.value || '');
    if (!needle) {
      return false;
    }
    var text = String(c.text || '');
    var lower = text.toLowerCase();
    var target = needle.toLowerCase();
    var start = textarea.selectionEnd || 0;
    var index = lower.indexOf(target, start);
    if (index < 0) {
      index = lower.indexOf(target, 0);
    }
    if (index < 0) {
      c.editorStatus = tf('cmake.editor.notFound', { text: needle });
      updateEditorHeader();
      UI.toast('info', c.editorStatus);
      return false;
    }
    textarea.focus();
    textarea.setSelectionRange(index, index + needle.length);
    /* 简单滚动到匹配行附近 */
    var lineHeight = 18;
    try {
      var style = global.getComputedStyle ? global.getComputedStyle(textarea) : null;
      if (style && style.lineHeight) {
        var parsed = parseFloat(style.lineHeight);
        if (isFinite(parsed) && parsed > 0) {
          lineHeight = parsed;
        }
      }
    } catch (err) {
      /* 忽略 */
    }
    var line = text.slice(0, index).split('\n').length - 1;
    var targetTop = line * lineHeight;
    if (targetTop < textarea.scrollTop || targetTop > textarea.scrollTop + textarea.clientHeight - lineHeight * 2) {
      textarea.scrollTop = Math.max(0, targetTop - lineHeight * 3);
    }
    c.editorStatus = tf('cmake.editor.foundAt', { line: line + 1 });
    updateEditorHeader();
    return true;
  }

  function replaceOne() {
    var c = cm();
    var textarea = el('ui-cmake-editor');
    var findInput = el('ui-cmake-editor-find');
    var replaceInput = el('ui-cmake-editor-replace');
    if (!textarea || !findInput || !replaceInput) {
      return;
    }
    if (isMock()) {
      placeholder();
      return;
    }
    if (c.readOnly) {
      UI.toast('info', t('cmake.editor.readonly'));
      return;
    }
    var needle = String(findInput.value || '');
    if (!needle) {
      return;
    }
    var replacement = String(replaceInput.value || '');
    var text = String(c.text || '');
    var selected = text.slice(textarea.selectionStart, textarea.selectionEnd);
    if (selected.toLowerCase() === needle.toLowerCase()) {
      var nextText = text.slice(0, textarea.selectionStart) + replacement + text.slice(textarea.selectionEnd);
      var caret = textarea.selectionStart + replacement.length;
      c.text = nextText;
      c.dirty = c.text !== c.originalText;
      textarea.value = nextText;
      textarea.setSelectionRange(caret, caret);
      updateGutter(c.text);
      updateHighlight();
      updateEditorHeader();
    }
    findNext();
  }

  function replaceAll() {
    var c = cm();
    var findInput = el('ui-cmake-editor-find');
    var replaceInput = el('ui-cmake-editor-replace');
    var textarea = el('ui-cmake-editor');
    if (!findInput || !replaceInput) {
      return;
    }
    if (isMock()) {
      placeholder();
      return;
    }
    if (c.readOnly) {
      UI.toast('info', t('cmake.editor.readonly'));
      return;
    }
    var needle = String(findInput.value || '');
    if (!needle) {
      return;
    }
    var replacement = String(replaceInput.value || '');
    var text = String(c.text || '');
    var lower = text.toLowerCase();
    var target = needle.toLowerCase();
    var count = 0;
    var out = '';
    var pos = 0;
    while (pos < text.length) {
      var idx = lower.indexOf(target, pos);
      if (idx < 0) {
        out += text.slice(pos);
        break;
      }
      out += text.slice(pos, idx) + replacement;
      pos = idx + needle.length;
      count += 1;
    }
    if (!count) {
      c.editorStatus = tf('cmake.editor.notFound', { text: needle });
      updateEditorHeader();
      UI.toast('info', c.editorStatus);
      return;
    }
    c.text = out;
    c.dirty = c.text !== c.originalText;
    if (textarea) {
      textarea.value = out;
    }
    c.editorStatus = tf('cmake.editor.replacedAll', { count: count });
    updateGutter(c.text);
    updateHighlight();
    updateEditorHeader();
    UI.toast('success', c.editorStatus);
  }

  /* ---------------- 保存 / 在 VS Code 打开 ---------------- */
  function save(configure) {
    var c = cm();
    if (isMock()) {
      placeholder();
      return Promise.resolve(false);
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return Promise.resolve(false);
    }
    if (!c.openPath) {
      UI.toast('info', t('cmake.editor.noFile'));
      return Promise.resolve(false);
    }
    if (c.readOnly || !c.editable) {
      UI.toast('info', t('cmake.editor.readonly'));
      c.editorStatus = t('cmake.editor.readonly');
      updateEditorHeader();
      return Promise.resolve(false);
    }
    if (c.saving) {
      return Promise.resolve(false);
    }
    c.saving = true;
    var baseMeta = c.meta ? { mtime: c.meta.mtime, size: c.meta.size } : null;
    var flags = { confirm_presets_save: false, confirm_overwrite: false };
    function attempt() {
      var payload = {
        product: currentProductId(),
        path: c.openPath,
        text: c.text,
        base_meta: baseMeta,
        confirm_presets_save: flags.confirm_presets_save,
        confirm_overwrite: flags.confirm_overwrite,
        configure: !!configure
      };
      c.editorStatus = t('cmake.editor.saving');
      updateEditorHeader();
      return api().call('cmake.save', payload).then(function (res) {
        c.saving = false;
        if (res && res.meta) {
          c.meta = res.meta;
        }
        c.originalText = c.text;
        c.dirty = false;
        c.backup = res && res.backup ? res.backup : '';
        var message = tf('cmake.editor.saved', { name: basename(c.displayPath || c.openPath) });
        c.editorStatus = message;
        if (configure) {
          if (res && res.configure_job_id) {
            c.editorStatus += ' · ' + t('cmake.editor.configureStarted');
          } else if (res && res.configure_warning === 'busy') {
            c.editorStatus += ' · ' + t('build.jobs.busy');
            UI.toast('warn', t('build.jobs.busy'));
          } else {
            c.editorStatus += ' · ' + t('cmake.editor.configureStarted');
          }
        }
        UI.toast('success', message);
        renderEditor();
        return true;
      }, function (err) {
        if (err && err.status === 409 && err.code === 'confirm_presets' && !flags.confirm_presets_save) {
          return app().confirm(t('cmake.editor.presetsTitle'),
            err.message || t('cmake.editor.presetsConfirm')).then(function (ok) {
            if (!ok) {
              c.saving = false;
              c.editorStatus = t('cmake.editor.saveCancelled');
              updateEditorHeader();
              return false;
            }
            flags.confirm_presets_save = true;
            return attempt();
          });
        }
        if (err && err.status === 409 && err.code === 'external_change' && !flags.confirm_overwrite) {
          return app().confirm(t('cmake.editor.externalTitle'),
            err.message || t('cmake.editor.externalConfirm')).then(function (ok) {
            if (!ok) {
              c.saving = false;
              c.editorStatus = t('cmake.editor.saveCancelled');
              updateEditorHeader();
              return false;
            }
            flags.confirm_overwrite = true;
            return attempt();
          });
        }
        c.saving = false;
        c.editorStatus = err && err.message ? err.message : t('cmake.editor.saveFailed');
        showError(err, 'cmake.editor.saveFailed');
        renderEditor();
        return false;
      });
    }
    return attempt();
  }

  function openInVscode() {
    var c = cm();
    if (isMock()) {
      placeholder();
      return;
    }
    if (!c.openPath) {
      UI.toast('info', t('cmake.editor.noFile'));
      return;
    }
    api().call('open', { target: 'vscode', path: c.openPath }).then(function (res) {
      if (res && res.launched === false) {
        UI.toast('warn', res.message || t('common.open.failed'));
      }
    }, function (err) {
      showError(err, 'common.open.failed');
    });
  }

  function handleKeydown(event) {
    if (!event || !(event.ctrlKey || event.metaKey) || event.altKey) {
      return false;
    }
    var st = stateApi.get();
    if (st.activeView !== 'cmake') {
      return false;
    }
    if (document.querySelector && document.querySelector('dialog[open]')) {
      return false;
    }
    if (String(event.key || '').toLowerCase() === 'f') {
      var target = event.target;
      var tag = target && target.tagName ? String(target.tagName).toLowerCase() : '';
      if (tag === 'input' || tag === 'textarea' || tag === 'select') {
        return false;
      }
      event.preventDefault();
      showCmakeSubtab('edit');
      focusFind();
      return true;
    }
    return false;
  }

  function showCmakeSubtab(name) {
    var value = ['edit', 'inject', 'cache'].indexOf(name) >= 0 ? name : 'edit';
    var c = cm();
    c.subtab = value;
    var st = stateApi.get();
    if (!st.cmakeSubtab) {
      st.cmakeSubtab = value;
    }
    qsa('#ui-cmake-subtabs [data-action="cmake.subtab.select"]').forEach(function (btn) {
      var active = btn.getAttribute('data-subtab') === value;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    ['edit', 'inject', 'cache'].forEach(function (item) {
      var panel = el('ui-cmake-subtab-' + item);
      if (panel) {
        panel.hidden = item !== value;
      }
    });
    if (value === 'cache') {
      /* 切到缓存页时若尚未读取则刷新（不覆盖已有未应用改动） */
      if (!c.cacheLoaded && !isMock()) {
        loadCache();
      } else {
        renderCache();
      }
    } else if (value === 'inject') {
      renderInject();
    } else {
      renderEditor();
    }
  }

  /* ======================================================================
     注入配置
     ====================================================================== */
  function loadInject() {
    var c = cm();
    if (isMock()) {
      renderInject();
      return Promise.resolve(null);
    }
    var productId = currentProductId();
    if (!productId) {
      c.injectPaths = [];
      c.injectDefines = [];
      c.injectLoaded = false;
      renderInject();
      return Promise.resolve(null);
    }
    var seq = ++injectRequestSeq;
    return api().call('cmake.injectGet', { product: productId }).then(function (res) {
      if (seq !== injectRequestSeq) {
        return null;
      }
      c.injectPaths = Array.isArray(res && res.paths) ? res.paths.slice() : [];
      c.injectDefines = Array.isArray(res && res.defines) ? res.defines.slice() : [];
      c.genPath = res && res.gen_path ? String(res.gen_path) : '';
      c.genRel = res && res.gen_rel ? String(res.gen_rel) : '';
      c.generatedExists = !!(res && res.generated_exists);
      c.hookPresent = !!(res && res.hook_present);
      c.injectWarning = res && res.warning ? String(res.warning) : '';
      c.injectLoaded = true;
      renderInject();
      return res;
    }, function (err) {
      if (seq !== injectRequestSeq) {
        return null;
      }
      c.injectLoaded = false;
      c.injectWarning = err && err.message ? err.message : '';
      renderInject();
      showError(err, 'cmake.inject.loadFailed');
      return null;
    });
  }

  function renderInject() {
    var c = cm();
    var paths = c.injectPaths || [];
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
        label.className = 'inject-item-label';
        label.textContent = item;
        wrap.appendChild(label);
        [['cmake.inject.path.up', 'up', index > 0], ['cmake.inject.path.down', 'down', index < paths.length - 1], ['cmake.inject.path.remove', 'remove', true]].forEach(function (spec) {
          var btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'ui-btn ui-btn--sm';
          btn.setAttribute('data-action', spec[0]);
          btn.setAttribute('data-index', String(index));
          btn.textContent = t('cmake.inject.' + spec[1]);
          btn.disabled = !spec[2] || !!c.injectBusy;
          wrap.appendChild(btn);
        });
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
    var defines = c.injectDefines || [];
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
        label.className = 'inject-item-label';
        label.textContent = item;
        wrap.appendChild(label);
        [['cmake.inject.define.up', 'up', index > 0], ['cmake.inject.define.down', 'down', index < defines.length - 1], ['cmake.inject.define.remove', 'remove', true]].forEach(function (spec) {
          var btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'ui-btn ui-btn--sm';
          btn.setAttribute('data-action', spec[0]);
          btn.setAttribute('data-index', String(index));
          btn.textContent = t('cmake.inject.' + spec[1]);
          btn.disabled = !spec[2] || !!c.injectBusy;
          wrap.appendChild(btn);
        });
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
    var status = el('ui-cmake-inject-status');
    if (status) {
      var parts = [];
      if (c.injectStatus) {
        parts.push(c.injectStatus);
      }
      if (c.injectWarning) {
        parts.push(c.injectWarning);
      }
      status.textContent = parts.join(t('common.listSep'));
    }
    var blocked = !!c.injectBusy || !!stateApi.get().sessionLost || !!stateApi.get().tokenMissing;
    ['cmake.inject.add-dir', 'cmake.inject.add-file', 'cmake.inject.add-define',
      'cmake.inject.preview', 'cmake.inject.generate', 'cmake.inject.generate-configure',
      'cmake.inject.remove'].forEach(function (action) {
      qsa('[data-action="' + action + '"]').forEach(function (btn) {
        btn.disabled = blocked;
      });
    });
  }

  function injectAddPaths(paths) {
    var c = cm();
    if (isMock()) {
      placeholder();
      return;
    }
    if (!paths || !paths.length) {
      return;
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing || c.injectBusy) {
      return;
    }
    c.injectBusy = true;
    renderInject();
    api().call('cmake.injectAdd', { product: currentProductId(), paths: paths }).then(function (res) {
      c.injectBusy = false;
      c.injectPaths = Array.isArray(res && res.paths) ? res.paths.slice() : c.injectPaths;
      c.injectDefines = Array.isArray(res && res.defines) ? res.defines.slice() : c.injectDefines;
      var added = res && res.added && Array.isArray(res.added.paths) ? res.added.paths : [];
      var skipped = res && Array.isArray(res.skipped) ? res.skipped : [];
      if (added.length) {
        c.injectStatus = tf('cmake.inject.added', { count: added.length });
        UI.toast('success', c.injectStatus);
      }
      if (skipped.length) {
        var reasons = skipped.map(function (item) {
          return (item.path || '') + t('cmake.inject.skipSep') + (item.reason || '');
        });
        c.injectStatus = tf('cmake.inject.skipped', { items: reasons.join(t('common.listSep')) });
        UI.toast('warn', c.injectStatus);
      }
      renderInject();
    }, function (err) {
      c.injectBusy = false;
      renderInject();
      showError(err, 'cmake.inject.addFailed');
    });
  }

  function addDefine() {
    var c = cm();
    if (isMock()) {
      placeholder();
      return;
    }
    if (!app().formDialog) {
      return;
    }
    app().formDialog(t('cmake.inject.defineDialogTitle'), [
      { key: 'name', label: t('cmake.inject.defineName'), value: '', placeholder: 'DEBUG' },
      { key: 'value', label: t('cmake.inject.defineValue'), value: '', placeholder: '1' }
    ], t('common.dialog.confirm')).then(function (values) {
      if (!values) {
        return;
      }
      var name = String(values.name || '').trim();
      var value = String(values.value || '').trim();
      if (!name) {
        return;
      }
      var text = value ? name + '=' + value : name;
      var st = stateApi.get();
      if (st.sessionLost || st.tokenMissing || c.injectBusy) {
        return;
      }
      c.injectBusy = true;
      renderInject();
      api().call('cmake.injectAdd', { product: currentProductId(), defines: [text] }).then(function (res) {
        c.injectBusy = false;
        c.injectPaths = Array.isArray(res && res.paths) ? res.paths.slice() : c.injectPaths;
        c.injectDefines = Array.isArray(res && res.defines) ? res.defines.slice() : c.injectDefines;
        var added = res && res.added && Array.isArray(res.added.defines) ? res.added.defines : [];
        if (added.length) {
          c.injectStatus = tf('cmake.inject.defineAdded', { define: text });
        } else {
          c.injectStatus = tf('cmake.inject.defineDuplicate', { define: text });
          UI.toast('info', c.injectStatus);
        }
        renderInject();
      }, function (err) {
        c.injectBusy = false;
        renderInject();
        showError(err, 'cmake.inject.addFailed');
      });
    });
  }

  function injectUpdate(nextPaths, nextDefines) {
    var c = cm();
    if (isMock()) {
      placeholder();
      return;
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing || c.injectBusy) {
      return;
    }
    var payload = { product: currentProductId() };
    if (nextPaths) {
      payload.paths = nextPaths;
    }
    if (nextDefines) {
      payload.defines = nextDefines;
    }
    c.injectBusy = true;
    renderInject();
    api().call('cmake.injectUpdate', payload).then(function (res) {
      c.injectBusy = false;
      c.injectPaths = Array.isArray(res && res.paths) ? res.paths.slice() : c.injectPaths;
      c.injectDefines = Array.isArray(res && res.defines) ? res.defines.slice() : c.injectDefines;
      c.injectStatus = '';
      renderInject();
    }, function (err) {
      c.injectBusy = false;
      renderInject();
      showError(err, 'cmake.inject.updateFailed');
    });
  }

  function moveInject(list, index, delta, isDefine) {
    var c = cm();
    var items = (list || []).slice();
    var target = index + delta;
    if (index < 0 || index >= items.length || target < 0 || target >= items.length) {
      return;
    }
    var temp = items[index];
    items[index] = items[target];
    items[target] = temp;
    if (isDefine) {
      injectUpdate(null, items);
    } else {
      injectUpdate(items, null);
    }
  }

  function removeInjectAt(index, isDefine) {
    var c = cm();
    var source = ((isDefine ? c.injectDefines : c.injectPaths) || []).slice();
    if (index < 0 || index >= source.length) {
      return;
    }
    source.splice(index, 1);
    if (isDefine) {
      injectUpdate(null, source);
    } else {
      injectUpdate(source, null);
    }
  }

  function previewInject() {
    var c = cm();
    if (isMock()) {
      placeholder();
      return;
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing || c.injectBusy) {
      return;
    }
    c.injectBusy = true;
    renderInject();
    api().call('cmake.injectPreview', {
      product: currentProductId(),
      paths: (c.injectPaths || []).slice(),
      defines: (c.injectDefines || []).slice()
    }).then(function (res) {
      c.injectBusy = false;
      renderInject();
      var text = (res && res.header ? String(res.header) : '') +
        (res && res.text != null ? String(res.text) : '');
      if (app().showTextDialog) {
        app().showTextDialog(t('cmake.inject.previewTitle'), text);
      }
    }, function (err) {
      c.injectBusy = false;
      renderInject();
      showError(err, 'cmake.inject.previewFailed');
    });
  }

  function generateInject(configure) {
    var c = cm();
    if (isMock()) {
      placeholder();
      return;
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing || c.injectBusy) {
      return;
    }
    c.injectBusy = true;
    renderInject();
    api().call('cmake.injectGenerate', {
      product: currentProductId(),
      paths: (c.injectPaths || []).slice(),
      defines: (c.injectDefines || []).slice(),
      configure: !!configure
    }).then(function (res) {
      c.injectBusy = false;
      c.generatedExists = true;
      c.hookPresent = true;
      var message = res && res.message ? String(res.message) :
        t(configure ? 'cmake.inject.generatedConfigured' : 'cmake.inject.generated');
      c.injectStatus = message;
      if (configure) {
        if (res && res.configure_job_id) {
          c.injectStatus += ' · ' + t('cmake.editor.configureStarted');
        } else if (res && res.configure_warning === 'busy') {
          c.injectStatus += ' · ' + t('build.jobs.busy');
          UI.toast('warn', t('build.jobs.busy'));
        }
      }
      UI.toast('success', message);
      renderInject();
      loadTree('');
      if (c.openPath && (basename(c.openPath) === 'CMakeLists.txt' ||
        /botyard-gui\.cmake$/i.test(c.openPath))) {
        openFile(c.openPath, { silent: true, force: true });
      }
    }, function (err) {
      c.injectBusy = false;
      renderInject();
      showError(err, 'cmake.inject.generateFailed');
    });
  }

  function removeInject() {
    var c = cm();
    if (isMock()) {
      placeholder();
      return;
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing || c.injectBusy) {
      return;
    }
    app().confirm(t('cmake.inject.removeTitle'), t('cmake.inject.removeConfirm')).then(function (ok) {
      if (!ok) {
        return;
      }
      c.injectBusy = true;
      renderInject();
      api().call('cmake.injectRemove', { product: currentProductId(), confirm: true }).then(function (res) {
        c.injectBusy = false;
        c.generatedExists = false;
        c.hookPresent = false;
        c.injectStatus = res && (res.removed_hook_lines || res.removed_file)
          ? t('cmake.inject.removed') : t('cmake.inject.removeNothing');
        UI.toast('success', c.injectStatus);
        renderInject();
        loadTree('');
        if (c.openPath && basename(c.openPath) === 'CMakeLists.txt') {
          openFile(c.openPath, { silent: true, force: true });
        }
      }, function (err) {
        c.injectBusy = false;
        renderInject();
        showError(err, 'cmake.inject.removeFailed');
      });
    });
  }

  /* ======================================================================
     缓存变量
     ====================================================================== */
  function cacheShowAll() {
    var c = cm();
    if (isMock()) {
      return !!(c.showInternal || c.showAll);
    }
    return !!c.showAll;
  }

  function loadCache() {
    var c = cm();
    var productId = currentProductId();
    var preset = currentPreset();
    if (isMock()) {
      renderCache();
      return Promise.resolve(null);
    }
    var cache = c.cacheState;
    if (!productId || !preset) {
      cache.exists = false;
      cache.path = '';
      cache.variables = [];
      cache.hiddenCount = 0;
      cache.hint = '';
      cache.changes = {};
      cache.editing = '';
      cache.loading = false;
      c.cacheLoaded = true;
      renderCache();
      return Promise.resolve(null);
    }
    var seq = ++cacheRequestSeq;
    cache.loading = true;
    cache.changes = {};
    cache.editing = '';
    renderCache();
    return api().call('cmake.cacheGet', {
      product: productId,
      preset: preset,
      show_all: cacheShowAll()
    }).then(function (res) {
      if (seq !== cacheRequestSeq) {
        return null;
      }
      cache.loading = false;
      cache.exists = !!(res && res.exists);
      cache.path = res && res.path ? String(res.path) : '';
      cache.variables = Array.isArray(res && res.variables) ? res.variables.slice() : [];
      cache.hiddenCount = Number(res && res.hidden_count) || 0;
      cache.hint = res && res.hint ? String(res.hint) : '';
      cache.changes = {};
      cache.editing = '';
      c.cacheLoaded = true;
      renderCache();
      return res;
    }, function (err) {
      if (seq !== cacheRequestSeq) {
        return null;
      }
      cache.loading = false;
      cache.exists = false;
      cache.variables = [];
      cache.hiddenCount = 0;
      cache.hint = err && err.message ? err.message : '';
      c.cacheLoaded = true;
      renderCache();
      showError(err, 'cmake.cache.loadFailed');
      return null;
    });
  }

  function onShowInternalChange() {
    var c = cm();
    var box = el('ui-cmake-cache-show-internal');
    var checked = !!(box && box.checked);
    if (isMock()) {
      c.showInternal = checked;
      c.showAll = checked;
      renderCache();
      return;
    }
    c.showAll = checked;
    loadCache();
  }

  function editCache(name) {
    var c = cm();
    if (isMock()) {
      placeholder();
      return;
    }
    var cache = c.cacheState;
    var variable = null;
    (cache.variables || []).forEach(function (item) {
      if (item.name === name) {
        variable = item;
      }
    });
    if (!variable) {
      return;
    }
    if (!variable.editable) {
      c.cacheStatus = tf('cmake.cache.notEditable', { name: name, type: variable.type || '?' });
      UI.toast('info', c.cacheStatus);
      renderCache();
      return;
    }
    cache.editing = name;
    c.cacheStatus = '';
    renderCache();
    global.setTimeout(function () {
      var control = document.querySelector('[data-role="cmake-cache-input"]');
      if (control && typeof control.focus === 'function') {
        control.focus();
        if (typeof control.select === 'function') {
          control.select();
        }
      }
    }, 20);
  }

  function onCacheValueChange(target) {
    if (!target) {
      return;
    }
    var c = cm();
    var cache = c.cacheState;
    var name = target.getAttribute('data-name') || '';
    var value = String(target.value == null ? '' : target.value);
    var original = null;
    (cache.variables || []).forEach(function (item) {
      if (item.name === name) {
        original = item.value;
      }
    });
    if (original !== null && value === original) {
      delete cache.changes[name];
    } else {
      cache.changes[name] = value;
    }
    cache.editing = '';
    renderCache();
  }

  function renderCache() {
    var c = cm();
    var cache = c.cacheState;
    var showAll = cacheShowAll();
    var box = el('ui-cmake-cache-show-internal');
    if (box) {
      box.checked = showAll;
    }
    var rows;
    if (isMock()) {
      var all = Array.isArray(c.cache) ? c.cache : [];
      rows = all.filter(function (item) {
        return showAll || !item.internal;
      }).map(function (item) {
        return {
          name: item.name,
          type: item.type,
          value: cache.changes[item.name] !== undefined ? cache.changes[item.name] : item.value,
          doc: item.doc || '',
          editable: false,
          is_bool: item.type === 'BOOL'
        };
      });
    } else {
      rows = (cache.variables || []).map(function (item) {
        var pending = cache.changes[item.name] !== undefined;
        return {
          name: item.name,
          type: item.type,
          value: pending ? cache.changes[item.name] : item.value,
          original: item.value,
          doc: item.doc || '',
          editable: !!item.editable,
          is_bool: !!item.is_bool || item.type === 'BOOL',
          pending: pending,
          editing: cache.editing === item.name
        };
      });
    }
    var body = el('ui-cmake-cache-body');
    if (body) {
      body.textContent = '';
      rows.forEach(function (item) {
        var tr = document.createElement('tr');
        if (item.pending) {
          tr.classList.add('is-dirty');
        }
        var tdName = document.createElement('td');
        tdName.setAttribute('data-column', 'name');
        if (item.editable) {
          var nameBtn = document.createElement('button');
          nameBtn.type = 'button';
          nameBtn.className = 'link-button';
          nameBtn.setAttribute('data-action', 'cmake.cache.edit');
          nameBtn.setAttribute('data-name', item.name);
          nameBtn.textContent = item.name;
          nameBtn.title = item.doc || '';
          tdName.appendChild(nameBtn);
        } else {
          tdName.textContent = item.name;
          if (item.doc) {
            tdName.title = item.doc;
          }
        }
        tr.appendChild(tdName);
        var tdType = document.createElement('td');
        tdType.setAttribute('data-column', 'type');
        tdType.textContent = item.type || '—';
        tr.appendChild(tdType);
        var tdValue = document.createElement('td');
        tdValue.setAttribute('data-column', 'value');
        if (item.editing) {
          if (item.is_bool) {
            var select = document.createElement('select');
            select.className = 'cell-input';
            select.setAttribute('data-role', 'cmake-cache-input');
            select.setAttribute('data-bind', 'cmake.cache.value');
            select.setAttribute('data-name', item.name);
            ['ON', 'OFF'].forEach(function (optionValue) {
              var option = document.createElement('option');
              option.value = optionValue;
              option.textContent = optionValue;
              select.appendChild(option);
            });
            if (['ON', 'OFF'].indexOf(String(item.value)) < 0) {
              var extra = document.createElement('option');
              extra.value = String(item.value);
              extra.textContent = String(item.value);
              select.appendChild(extra);
            }
            select.value = String(item.value);
            tdValue.appendChild(select);
          } else {
            var input = document.createElement('input');
            input.type = 'text';
            input.className = 'cell-input';
            input.autocomplete = 'off';
            input.setAttribute('data-role', 'cmake-cache-input');
            input.setAttribute('data-bind', 'cmake.cache.value');
            input.setAttribute('data-name', item.name);
            input.value = String(item.value == null ? '' : item.value);
            tdValue.appendChild(input);
          }
        } else {
          var valueBtn = document.createElement('button');
          valueBtn.type = 'button';
          valueBtn.className = 'value-button';
          valueBtn.setAttribute('data-action', 'cmake.cache.edit');
          valueBtn.setAttribute('data-name', item.name);
          valueBtn.textContent = item.value == null || item.value === '' ? '—' : String(item.value);
          valueBtn.title = item.editable ? t('cmake.cache.editHint') : t('cmake.cache.readonlyHint');
          tdValue.appendChild(valueBtn);
        }
        tr.appendChild(tdValue);
        tr.setAttribute('data-name', item.name);
        body.appendChild(tr);
      });
    }
    var emptyBox = el('ui-cmake-cache-empty');
    if (emptyBox) {
      emptyBox.hidden = rows.length > 0;
    }
    var hint = el('ui-cmake-cache-hint');
    if (hint) {
      var hintText = cache.hint || (cache.exists ? '' : t('cmake.cache.hint'));
      if (isMock()) {
        hintText = t('cmake.cache.hint');
      }
      hint.textContent = hintText;
    }
    var status = el('ui-cmake-cache-status');
    if (status) {
      var parts = [];
      if (c.cacheStatus) {
        parts.push(c.cacheStatus);
      }
      var changeCount = Object.keys(cache.changes || {}).length;
      if (changeCount > 0) {
        parts.push(tf('cmake.cache.pendingChanges', { count: changeCount }));
      }
      if (cache.exists && cache.hiddenCount > 0 && !showAll) {
        parts.push(tf('cmake.cache.hiddenCount', { count: cache.hiddenCount }));
      }
      status.hidden = !parts.length;
      status.textContent = parts.join(t('common.listSep'));
    }
    var applyBtn = el('ui-cmake-cache-apply');
    if (applyBtn) {
      applyBtn.disabled = !!cache.loading || Object.keys(cache.changes || {}).length === 0 ||
        !!c.cacheBusy || !!stateApi.get().sessionLost || !!stateApi.get().tokenMissing;
    }
    var refreshBtn = el('ui-cmake-cache-refresh');
    if (refreshBtn) {
      refreshBtn.disabled = !!cache.loading;
    }
  }

  function applyCache() {
    var c = cm();
    if (isMock()) {
      placeholder();
      return;
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    var cache = c.cacheState;
    var changes = {};
    Object.keys(cache.changes || {}).forEach(function (name) {
      changes[name] = cache.changes[name];
    });
    if (!Object.keys(changes).length) {
      c.cacheStatus = t('cmake.cache.nothingToApply');
      UI.toast('info', c.cacheStatus);
      renderCache();
      return;
    }
    if (st.busy || c.cacheBusy) {
      UI.toast('warn', t('build.jobs.busy'));
      return;
    }
    c.cacheBusy = true;
    c.cacheStatus = t('cmake.cache.applying');
    renderCache();
    api().call('cmake.cacheApply', {
      product: currentProductId(),
      preset: currentPreset(),
      changes: changes
    }).then(function (res) {
      c.cacheBusy = false;
      if (res && res.job_id) {
        c.cacheStatus = t('cmake.cache.applying');
      }
      UI.toast('info', t('cmake.cache.applyStarted'));
      renderCache();
    }, function (err) {
      c.cacheBusy = false;
      if (err && err.code === 'busy') {
        c.cacheStatus = t('build.jobs.busy');
        UI.toast('warn', c.cacheStatus);
        renderCache();
        return;
      }
      c.cacheStatus = err && err.message ? err.message : t('cmake.cache.applyFailed');
      renderCache();
      showError(err, 'cmake.cache.applyFailed');
    });
  }

  function onCacheJobDone(payload) {
    if (!payload || payload.kind !== 'cmake_cache_apply') {
      return;
    }
    var c = cm();
    var cache = c.cacheState;
    c.cacheBusy = false;
    var rc = Number(payload.rc);
    if (!isFinite(rc)) {
      rc = 1;
    }
    var extra = payload.extra && typeof payload.extra === 'object' ? payload.extra : {};
    var changes = extra.changes && typeof extra.changes === 'object' ? extra.changes : {};
    var count = Object.keys(changes).length || Object.keys(cache.changes || {}).length;
    if (rc === 0) {
      cache.changes = {};
      c.cacheStatus = tf('cmake.cache.applied', { count: count });
      UI.toast('success', c.cacheStatus);
      renderCache();
      loadCache();
    } else {
      c.cacheStatus = t('cmake.cache.applyFailed');
      renderCache();
    }
  }

  /* ======================================================================
     渲染入口 / 外部通知
     ====================================================================== */
  function render() {
    var c = cm();
    if (isMock()) {
      ensureMockFileState();
    }
    setText(el('ui-cmake-context'), contextText());
    renderTree();
    renderInject();
    renderCache();
    renderEditor();
    var refreshBtn = el('ui-cmake-refresh');
    if (refreshBtn) {
      refreshBtn.disabled = !!stateApi.get().sessionLost || !!stateApi.get().tokenMissing;
    }
  }

  function onProductsChanged() {
    if (isMock()) {
      return;
    }
    var c = cm();
    var st = stateApi.get();
    var productId = st.selectedProductId || '';
    var preset = st.selectedPreset || '';
    setText(el('ui-cmake-context'), contextText());
    if (!productId) {
      resetForNoProduct();
      render();
      return;
    }
    if (productId !== c.contextProduct || preset !== c.contextPreset) {
      if (st.activeView === 'cmake' || c.contextLoaded) {
        loadContext(productId, preset, false);
      }
      return;
    }
    if (st.activeView === 'cmake') {
      /* 同一产品/目标：外部配置变化后刷新树与（未修改的）当前文件 */
      loadTree('', { silent: true });
      loadInject();
      loadCache();
      if (c.openPath && !c.dirty) {
        openFile(c.openPath, { silent: true, force: true });
      }
    }
  }

  global.BotyardViews = global.BotyardViews || {};
  global.BotyardViews.cmake = {
    render: render,
    ensureLoaded: ensureLoaded,
    refreshAll: refreshAll,
    loadTree: loadTree,
    toggleTree: toggleTree,
    openFile: openFile,
    save: save,
    openInVscode: openInVscode,
    findNext: findNext,
    replaceOne: replaceOne,
    replaceAll: replaceAll,
    showCmakeSubtab: showCmakeSubtab,
    loadInject: loadInject,
    injectAddPaths: injectAddPaths,
    addDefine: addDefine,
    moveInject: moveInject,
    removeInjectAt: removeInjectAt,
    previewInject: previewInject,
    generateInject: generateInject,
    removeInject: removeInject,
    loadCache: loadCache,
    onShowInternalChange: onShowInternalChange,
    editCache: editCache,
    onCacheValueChange: onCacheValueChange,
    applyCache: applyCache,
    onCacheJobDone: onCacheJobDone,
    handleKeydown: handleKeydown,
    onProductsChanged: onProductsChanged
  };
}(window));
