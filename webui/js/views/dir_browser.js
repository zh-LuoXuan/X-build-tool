/* ==========================================================================
   build-gui 通用目录/文件浏览器（webui/js/views/dir_browser.js）
   --------------------------------------------------------------------------
   职责（契约 3.5.1 GET /api/fs/list；替代原生 filedialog / dir_chooser）：
     - 被所有路径选择场景复用：添加工程（多选目录）、投递根目录、
       产物粘贴到/导出到/添加文件、CMake include 目录/文件、skills 仓库、
       工作树新建路径等；
     - 支持盘符/根切换、上一级、手输路径回车、目录/文件列表；Ctrl/Shift 多选
       （与 dir_chooser.MultiDirectoryDialog 一致）；双击目录进入；已登记工程与
       失效工作树按 exclude_registered=1 隐藏；
     - 通过 open({mode, multi, excludeRegistered, initialPath, titleKey,
       confirmKey, showCurrent, onPick}) 打开，确认时回调 onPick(paths)；
     - preview.html 离线预览：使用 mock 场景的 dirbrowser 数据，点击只做本地
       选择，不访问后端；改变路径/确认等显示占位提示。
   文案一律通过 labels 键读取，本文件不写死界面文案。
   ========================================================================== */
(function (global) {
  'use strict';

  var UI = global.BotyardUI;
  var stateApi = global.BotyardState;

  var loadSeq = 0;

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

  function isMock() {
    return !!(global.BotyardApi && global.BotyardApi.isMock);
  }

  function api() {
    return global.BotyardApi;
  }

  function el(id) {
    return document.getElementById(String(id));
  }

  function showError(err) {
    if (global.BotyardApp && global.BotyardApp.showError) {
      global.BotyardApp.showError(err);
    }
  }

  function placeholder() {
    UI.toast('info', t(isMock() ? 'common.phase1.placeholder' : 'common.phase2b.placeholder'));
  }

  function defaultDb() {
    return {
      open: false,
      mode: 'dirs',
      multi: false,
      excludeRegistered: false,
      titleKey: 'dirbrowser.title',
      confirmKey: 'dirbrowser.addSelected',
      showCurrent: true,
      path: '',
      parent: '',
      roots: [],
      dirs: [],
      files: [],
      truncated: false,
      selected: {},
      anchor: '',
      loading: false,
      error: '',
      onPick: null,
      onCancel: null,
      picked: false,
      lastPick: null
    };
  }

  function db() {
    var st = stateApi.get();
    if (!st.dirbrowser || typeof st.dirbrowser !== 'object') {
      st.dirbrowser = defaultDb();
    }
    if (!st.dirbrowser.selected || typeof st.dirbrowser.selected !== 'object') {
      st.dirbrowser.selected = {};
    }
    return st.dirbrowser;
  }

  function humanSize(size) {
    var value = Number(size);
    if (!isFinite(value) || value < 0) {
      return '0 B';
    }
    var units = ['B', 'KB', 'MB', 'GB'];
    var index = 0;
    while (value >= 1024 && index < units.length - 1) {
      value = value / 1024;
      index += 1;
    }
    return index === 0 ? Math.round(value) + ' B' : value.toFixed(1) + ' ' + units[index];
  }

  /* 预览模式下 mock 场景的目录列表；正式模式来自 fs.list 的 dirs/files */
  function entriesOf(state) {
    if (isMock()) {
      var raw = Array.isArray(state.entries) ? state.entries : [];
      return raw.map(function (item) {
        return {
          name: item.name || '',
          path: item.path || item.name || '',
          kind: 'dir',
          registered: !!item.registered,
          broken: !!item.broken_worktree
        };
      });
    }
    var out = [];
    (state.dirs || []).forEach(function (item) {
      out.push({
        name: item.name || '',
        path: item.path || '',
        kind: 'dir',
        registered: !!item.registered,
        broken: !!item.broken_worktree
      });
    });
    if (state.mode === 'files' || state.mode === 'all') {
      (state.files || []).forEach(function (item) {
        out.push({
          name: item.name || '',
          path: item.path || '',
          kind: 'file',
          size: item.size,
          is_artifact: !!item.is_artifact
        });
      });
    }
    return out;
  }

  function applyDialogLabels(state) {
    var title = el('ui-dlg-dir-browser-title');
    if (title) {
      title.textContent = t(state.titleKey || 'dirbrowser.title');
    }
    var confirmBtn = el('ui-dirbrowser-add-selected');
    if (confirmBtn) {
      confirmBtn.textContent = t(state.confirmKey || 'dirbrowser.addSelected');
    }
    var currentBtn = el('ui-dirbrowser-add-current');
    if (currentBtn) {
      currentBtn.hidden = !state.showCurrent || state.mode === 'files';
    }
    var hint = el('ui-dirbrowser-hint');
    if (hint) {
      hint.textContent = t(state.mode === 'files' ? 'dirbrowser.hintFiles' : 'dirbrowser.hint');
    }
  }

  function render() {
    var state = db();
    var list = el('ui-dirbrowser-list');
    var drive = el('ui-dirbrowser-drive');
    var pathInput = el('ui-dirbrowser-path');
    if (!list && !drive && !pathInput) {
      return; /* 片段尚未注入（预览/启动早期） */
    }
    applyDialogLabels(state);
    var roots = Array.isArray(state.roots) ? state.roots.slice() : [];
    if (drive) {
      var current = drive.value;
      drive.textContent = '';
      roots.forEach(function (root) {
        var option = document.createElement('option');
        option.value = root;
        option.textContent = root;
        drive.appendChild(option);
      });
      var matched = '';
      roots.forEach(function (root) {
        if (state.path && state.path.indexOf(root) === 0 &&
          (!matched || root.length > matched.length)) {
          matched = root;
        }
      });
      drive.value = matched || current || '';
    }
    if (pathInput && document.activeElement !== pathInput) {
      pathInput.value = state.path || '';
    }
    var entries = entriesOf(state);
    if (list) {
      list.textContent = '';
      entries.forEach(function (entry) {
        var li = document.createElement('li');
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'artifact-tree__item' + (state.selected[entry.path] ? ' is-selected' : '');
        btn.setAttribute('data-action', 'dirbrowser.entry.open');
        btn.setAttribute('data-path', entry.path);
        btn.setAttribute('data-kind', entry.kind);
        var icon = document.createElement('span');
        icon.className = 'file-tree__icon';
        icon.textContent = entry.kind === 'dir' ? '▸' : '·';
        btn.appendChild(icon);
        var name = document.createElement('span');
        name.className = 'dirbrowser-entry__name';
        name.textContent = entry.name;
        btn.appendChild(name);
        var metaParts = [];
        if (entry.kind === 'dir') {
          if (entry.registered) {
            metaParts.push(t('dirbrowser.registered'));
          }
          if (entry.broken) {
            metaParts.push(t('dirbrowser.broken'));
          }
        } else {
          if (entry.size !== undefined) {
            metaParts.push(humanSize(entry.size));
          }
          if (entry.is_artifact) {
            metaParts.push(t('dirbrowser.artifact'));
          }
        }
        if (metaParts.length) {
          var meta = document.createElement('span');
          meta.className = 'dirbrowser-entry__meta';
          meta.textContent = metaParts.join(t('common.listSep'));
          btn.appendChild(meta);
        }
        li.appendChild(btn);
        list.appendChild(li);
      });
    }
    var empty = el('ui-dirbrowser-empty');
    if (empty) {
      empty.hidden = entries.length > 0 || state.loading;
    }
    var status = el('ui-dirbrowser-status');
    if (status) {
      var text = '';
      if (state.error) {
        text = state.error;
      } else if (state.loading) {
        text = t('dirbrowser.loading');
      } else if (state.truncated) {
        text = t('dirbrowser.truncated');
      } else {
        var count = Object.keys(state.selected || {}).length;
        if (count > 0) {
          text = tf('dirbrowser.selectedCount', { count: count });
        } else {
          text = state.path || '';
        }
      }
      status.textContent = text;
    }
    var confirmBtn = el('ui-dirbrowser-add-selected');
    if (confirmBtn) {
      confirmBtn.disabled = !!state.loading;
    }
    var upBtn = el('ui-dirbrowser-up');
    if (upBtn) {
      upBtn.disabled = !!state.loading || !state.parent || state.parent === state.path;
    }
    var goBtn = el('ui-dirbrowser-go');
    if (goBtn) {
      goBtn.disabled = !!state.loading;
    }
  }

  function load(path) {
    var state = db();
    if (isMock()) {
      state.loading = false;
      state.error = '';
      render();
      return;
    }
    state.loading = true;
    state.error = '';
    render();
    var payload = { mode: state.mode || 'dirs', max_entries: 2000 };
    if (path) {
      payload.path = path;
    }
    if (state.excludeRegistered) {
      payload.exclude_registered = 1;
    }
    var requested = path || '';
    var seq = ++loadSeq;
    api().call('fs.list', payload).then(function (res) {
      if (seq !== loadSeq) {
        return; /* 过期响应：用户已转到其它目录 */
      }
      state.loading = false;
      state.path = res && res.path ? res.path : '';
      state.parent = res && res.parent ? res.parent : '';
      state.roots = res && Array.isArray(res.roots) ? res.roots : state.roots;
      state.dirs = res && Array.isArray(res.dirs) ? res.dirs : [];
      state.files = res && Array.isArray(res.files) ? res.files : [];
      state.truncated = !!(res && res.truncated);
      state.selected = {};
      state.anchor = '';
      state.error = '';
      render();
    }, function (err) {
      if (seq !== loadSeq) {
        return;
      }
      state.loading = false;
      if (requested && err && (err.code === 'file_not_found' || err.code === 'invalid_path' ||
        err.status === 404)) {
        /* 初始路径不存在时回退到默认目录（用户主目录），避免打开即报错 */
        load('');
        return;
      }
      state.error = err && err.message ? err.message : t('dirbrowser.error');
      showError(err);
      render();
    });
  }

  function open(options) {
    var opts = options || {};
    var state = db();
    state.open = true;
    state.mode = opts.mode === 'files' || opts.mode === 'all' ? opts.mode : 'dirs';
    state.multi = !!opts.multi;
    state.excludeRegistered = !!opts.excludeRegistered;
    state.titleKey = opts.titleKey || 'dirbrowser.title';
    state.confirmKey = opts.confirmKey || (state.mode === 'dirs' ? 'dirbrowser.addSelected' : 'dirbrowser.select');
    state.showCurrent = opts.showCurrent === undefined ? true : !!opts.showCurrent;
    state.onPick = typeof opts.onPick === 'function' ? opts.onPick : null;
    state.onCancel = typeof opts.onCancel === 'function' ? opts.onCancel : null;
    state.picked = false;
    state.selected = {};
    state.anchor = '';
    state.error = '';
    state.loading = false;
    state.path = '';
    state.parent = '';
    state.dirs = [];
    state.files = [];
    state.truncated = false;
    if (!isMock()) {
      state.roots = [];
    }
    UI.openDialog('ui-dlg-dir-browser');
    var dlg = el('ui-dlg-dir-browser');
    if (dlg && dlg.getAttribute('data-cancel-wired') !== '1') {
      dlg.setAttribute('data-cancel-wired', '1');
      dlg.addEventListener('close', function () {
        var current = db();
        if (current.open) {
          var cancel = current.onCancel;
          current.open = false;
          current.onPick = null;
          current.onCancel = null;
          current.picked = false;
          if (typeof cancel === 'function') {
            cancel();
          }
        }
      }, false);
    }
    render();
    load(opts.initialPath || '');
  }

  function close(silent) {
    var state = db();
    var picked = !!state.picked;
    var cancel = state.onCancel;
    state.open = false;
    state.onPick = null;
    state.onCancel = null;
    state.picked = false;
    if (!silent) {
      UI.closeDialog('ui-dlg-dir-browser');
    }
    if (!silent && !picked && typeof cancel === 'function') {
      cancel();
    }
  }

  function finishPick(paths) {
    var state = db();
    var callback = state.onPick;
    state.picked = true;
    close(false);
    if (typeof callback === 'function' && paths && paths.length) {
      callback(paths);
    }
  }

  function selectedPathsOfKind(state, kind) {
    var out = [];
    entriesOf(state).forEach(function (entry) {
      if (kind && entry.kind !== kind) {
        return;
      }
      if (state.selected[entry.path]) {
        out.push(entry.path);
      }
    });
    return out;
  }

  function onEntryClick(ctx) {
    var state = db();
    var element = ctx && ctx.element;
    if (!element) {
      return;
    }
    var path = element.getAttribute('data-path') || '';
    var kind = element.getAttribute('data-kind') || 'dir';
    if (!path) {
      return;
    }
    var event = ctx.event || {};
    var ctrl = !!(event.ctrlKey || event.metaKey);
    var shift = !!(event.shiftKey);
    if (isMock()) {
      var entries = entriesOf(state);
      if (ctrl) {
        if (state.selected[path]) {
          delete state.selected[path];
        } else {
          state.selected[path] = true;
        }
      } else if (shift && state.anchor) {
        var names = entries.map(function (item) { return item.path; });
        var a = names.indexOf(state.anchor);
        var b = names.indexOf(path);
        if (a >= 0 && b >= 0) {
          var lo = Math.min(a, b);
          var hi = Math.max(a, b);
          state.selected = {};
          for (var i = lo; i <= hi; i += 1) {
            state.selected[names[i]] = true;
          }
        }
      } else {
        state.selected = {};
        state.selected[path] = true;
      }
      state.anchor = path;
      render();
      return;
    }
    var entries2 = entriesOf(state);
    var order = entries2.map(function (item) { return item.path; });
    if (shift && state.anchor && order.indexOf(state.anchor) >= 0) {
      var a2 = order.indexOf(state.anchor);
      var b2 = order.indexOf(path);
      var lo2 = Math.min(a2, b2);
      var hi2 = Math.max(a2, b2);
      /* Shift 连选在当前可见列表内替换选中（多选模式）；单选模式仍只保留区间首项 */
      if (state.multi) {
        state.selected = {};
        for (var k = lo2; k <= hi2; k += 1) {
          state.selected[order[k]] = true;
        }
      } else {
        state.selected = {};
        state.selected[path] = true;
      }
    } else if (ctrl && state.multi) {
      if (state.selected[path]) {
        delete state.selected[path];
      } else {
        state.selected[path] = true;
      }
    } else {
      state.selected = {};
      state.selected[path] = true;
    }
    state.anchor = path;
    render();
  }

  function enterEntry(path, kind) {
    var state = db();
    if (isMock()) {
      placeholder();
      return;
    }
    if (kind === 'dir' && path) {
      load(path);
    }
  }

  function up() {
    var state = db();
    if (isMock()) {
      placeholder();
      return;
    }
    if (state.parent && state.parent !== state.path) {
      load(state.parent);
    }
  }

  function go() {
    var state = db();
    if (isMock()) {
      placeholder();
      return;
    }
    var input = el('ui-dirbrowser-path');
    var value = input ? String(input.value || '').trim() : '';
    if (!value) {
      return;
    }
    load(value);
  }

  function onDriveChange() {
    var state = db();
    if (isMock()) {
      placeholder();
      return;
    }
    var select = el('ui-dirbrowser-drive');
    var value = select ? String(select.value || '').trim() : '';
    if (value) {
      load(value);
    }
  }

  function confirmSelection() {
    var state = db();
    if (isMock()) {
      placeholder();
      return;
    }
    if (state.loading) {
      return;
    }
    var entries = entriesOf(state);
    var selectedEntries = entries.filter(function (entry) { return state.selected[entry.path]; });
    if (state.mode === 'files') {
      selectedEntries = selectedEntries.filter(function (entry) { return entry.kind === 'file'; });
    }
    if (!selectedEntries.length) {
      UI.toast('info', t('dirbrowser.needSelect'));
      var status = el('ui-dirbrowser-status');
      if (status) {
        status.textContent = t('dirbrowser.needSelect');
      }
      return;
    }
    var paths = selectedEntries.map(function (entry) { return entry.path; });
    if (!state.multi) {
      paths = [paths[0]];
    }
    state.lastPick = paths.slice();
    finishPick(paths);
  }

  function addCurrent() {
    var state = db();
    if (isMock()) {
      placeholder();
      return;
    }
    if (state.loading || !state.path) {
      return;
    }
    state.lastPick = [state.path];
    finishPick([state.path]);
  }

  global.BotyardViews = global.BotyardViews || {};
  global.BotyardViews.dirbrowser = {
    open: open,
    close: close,
    render: render,
    load: load,
    onEntryClick: onEntryClick,
    enterEntry: enterEntry,
    up: up,
    go: go,
    onDriveChange: onDriveChange,
    confirmSelection: confirmSelection,
    addCurrent: addCurrent
  };
}(window));
