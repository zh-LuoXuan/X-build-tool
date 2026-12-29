/* ==========================================================================
   build-gui 产物管理器视图（webui/js/views/artifacts.js）
   --------------------------------------------------------------------------
   职责（契约 3.7；对应旧 Tk artifacts_ui.py）：
     - 范围选择（auto/current/all/browse+目录浏览器）、类型过滤（bin/hex/all）、
       metadata / 非 bin 目录过滤、按产品目录树（从 scan.tree 或 items 构建）；
     - 列表排序（点击表头，固定列宽 CSS）与多选：复选框 + Ctrl/Shift 点击，
      （不做自绘框选）；跨目录保留选择；全选当前/清空选择；
     - 预览（POST /api/artifacts/preview）、打开（POST /api/open file）、
       打开所在目录（folder）、复制/剪切/粘贴（服务端 session 剪贴板；
       409 artifact_conflict 弹覆盖/自动改名/取消三选后重发）、粘贴到…/导出到…
       （目录浏览器选目标目录）、删除（确认）、重命名（动态输入框）、复制路径、
       系统复制/系统粘贴（非 Windows 501 提示不可用）、添加文件…（目录浏览器
       mode=files 多选替代浏览器拖入，再写入剪贴板粘贴到目标）；
     - preview.html：渲染 mock 场景的目录树/列表/预览，本地选择可用，
       后端动作给占位提示。
   文案一律来自 labels 键。
   ========================================================================== */
(function (global) {
  'use strict';

  var UI = global.BotyardUI;
  var stateApi = global.BotyardState;

  var productsChangedTimer = null;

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

  function ar() {
    var st = stateApi.get();
    if (!st.artifacts || typeof st.artifacts !== 'object') {
      st.artifacts = {};
    }
    var a = st.artifacts;
    if (typeof a.scope !== 'string') {
      a.scope = 'auto';
    }
    if (typeof a.type !== 'string') {
      a.type = 'bin';
    }
    if (a.showMetadata === undefined) {
      a.showMetadata = false;
    }
    if (a.includeNonBin === undefined) {
      a.includeNonBin = false;
    }
    if (a.checkboxMode === undefined) {
      a.checkboxMode = true;
    }
    if (!a.browseRoot) {
      a.browseRoot = '';
    }
    if (!Array.isArray(a.items)) {
      a.items = [];
    }
    if (!Array.isArray(a.roots)) {
      a.roots = [];
    }
    if (!Array.isArray(a.tree)) {
      a.tree = [];
    }
    if (!Array.isArray(a.rows)) {
      a.rows = [];
    }
    if (!a.selected || typeof a.selected !== 'object') {
      a.selected = {};
    }
    if (!a.treeSelection) {
      a.treeSelection = '';
    }
    if (!a.treeNodes || typeof a.treeNodes !== 'object') {
      a.treeNodes = {};
    }
    if (!Array.isArray(a.treeRoots)) {
      a.treeRoots = [];
    }
    if (!a.sort || typeof a.sort !== 'object') {
      a.sort = { key: 'mtime', reverse: true };
    }
    if (!a.clipboard || typeof a.clipboard !== 'object') {
      a.clipboard = { mode: '', count: 0, paths: [] };
    }
    if (typeof a.previewText !== 'string') {
      a.previewText = '';
    }
    if (typeof a.status !== 'string') {
      a.status = '';
    }
    return a;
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

  function pad2(n) {
    return n < 10 ? '0' + n : String(n);
  }

  function formatTime(stamp) {
    if (typeof stamp === 'string' && stamp) {
      return stamp;
    }
    var value = Number(stamp);
    if (!isFinite(value) || value <= 0) {
      return '—';
    }
    var d = new Date(value * 1000);
    if (isNaN(d.getTime())) {
      return '—';
    }
    return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' +
      pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function basename(path) {
    var text = String(path || '');
    var parts = text.split(/[\\/]/);
    return parts[parts.length - 1] || text;
  }

  function normPath(path) {
    return String(path || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
  }

  /* ======================================================================
     目录树构建
     ====================================================================== */
  function buildTreeFromResponse(resTree, items) {
    var a = ar();
    var nodes = {};
    var roots = [];
    if (Array.isArray(resTree) && resTree.length) {
      resTree.forEach(function (owner, oi) {
        var ownerKey = 'owner:' + (owner.owner_id || oi);
        nodes[ownerKey] = {
          key: ownerKey,
          type: 'owner',
          label: owner.label || owner.owner_id || t('artifacts.tree.other'),
          ownerId: owner.owner_id || '',
          root: owner.root || '',
          parentKey: '',
          children: []
        };
        roots.push(ownerKey);
        var addDirs = function (parentKey, dirs) {
          (dirs || []).forEach(function (dir, di) {
            var dirPath = dir.path || '';
            var key = 'dir:' + parentKey + ':' + (dirPath || di);
            nodes[key] = {
              key: key,
              type: 'dir',
              label: dir.name || basename(dirPath) || String(di),
              path: dirPath,
              ownerId: owner.owner_id || '',
              root: owner.root || '',
              parentKey: parentKey,
              children: []
            };
            nodes[parentKey].children.push(key);
            addDirs(key, dir.children);
          });
        };
        addDirs(ownerKey, owner.dirs);
      });
      return { nodes: nodes, roots: roots };
    }
    /* 后端未给 tree 时由 items 构建：按 owner 分组，再按父目录分组 */
    var groups = {};
    var order = [];
    (items || []).forEach(function (item) {
      var ownerId = item.owner_id || '';
      var ownerName = item.owner_name || '';
      var ownerKey = 'owner:' + (ownerId || ownerName || '__other');
      if (!groups[ownerKey]) {
        groups[ownerKey] = {
          ownerId: ownerId,
          label: ownerName || ownerId || t('artifacts.tree.other'),
          root: '',
          dirs: {}
        };
        order.push(ownerKey);
      }
      var parentDir = item.parent_dir || '';
      groups[ownerKey].dirs[parentDir] = true;
    });
    order.forEach(function (ownerKey) {
      var group = groups[ownerKey];
      nodes[ownerKey] = {
        key: ownerKey,
        type: 'owner',
        label: group.label,
        ownerId: group.ownerId,
        root: group.root,
        parentKey: '',
        children: []
      };
      roots.push(ownerKey);
      Object.keys(group.dirs).sort().forEach(function (dirPath) {
        var key = 'dir:' + ownerKey + ':' + dirPath;
        nodes[key] = {
          key: key,
          type: 'dir',
          label: dirPath ? basename(dirPath) : t('artifacts.tree.other'),
          path: dirPath,
          ownerId: group.ownerId,
          root: '',
          parentKey: ownerKey,
          children: []
        };
        nodes[ownerKey].children.push(key);
      });
    });
    return { nodes: nodes, roots: roots };
  }

  function ownerItems(node, items) {
    if (node.ownerId) {
      var byId = items.filter(function (item) {
        return item.owner_id === node.ownerId;
      });
      if (byId.length || !node.root) {
        return byId;
      }
    }
    if (node.root) {
      var prefix = normPath(node.root) + '/';
      return items.filter(function (item) {
        return normPath(item.path).indexOf(prefix) === 0;
      });
    }
    return [];
  }

  function dirItems(node, items) {
    var target = normPath(node.path);
    if (!target) {
      return items;
    }
    var exact = items.filter(function (item) {
      return normPath(item.parent_dir) === target;
    });
    if (exact.length) {
      return exact;
    }
    var prefix = target + '/';
    return items.filter(function (item) {
      return normPath(item.path).indexOf(prefix) === 0;
    });
  }

  function listItems() {
    var a = ar();
    if (isMock()) {
      return (a.rows || []).map(function (row) {
        return {
          key: row.name || '',
          name: row.name || '',
          size: row.size,
          modified: row.modified,
          variant: row.variant,
          profile: row.profile,
          mock: true
        };
      });
    }
    var items = (a.items || []).slice();
    var node = a.treeNodes[a.treeSelection];
    if (node) {
      if (node.type === 'owner') {
        items = ownerItems(node, items);
      } else if (node.type === 'dir') {
        items = dirItems(node, items);
      }
    }
    var sort = a.sort || { key: 'mtime', reverse: true };
    var key = sort.key || 'mtime';
    var reverse = !!sort.reverse;
    var labelOf = function (item) {
      if (key === 'variant') {
        return String(item.variant || item.parent_dir || '').toLowerCase();
      }
      if (key === 'profile') {
        return String(item.profile || '').toLowerCase();
      }
      return '';
    };
    items.sort(function (left, right) {
      var result = 0;
      if (key === 'name') {
        result = String(left.name || '').toLowerCase().localeCompare(String(right.name || '').toLowerCase());
      } else if (key === 'size') {
        result = (Number(left.size) || 0) - (Number(right.size) || 0);
      } else if (key === 'variant' || key === 'profile') {
        result = labelOf(left).localeCompare(labelOf(right));
      } else {
        result = (Number(left.mtime) || 0) - (Number(right.mtime) || 0);
      }
      return reverse ? -result : result;
    });
    return items.map(function (item) {
      return {
        key: item.path || '',
        path: item.path || '',
        name: item.name || '',
        size: humanSize(item.size),
        modified: formatTime(item.mtime),
        variant: item.variant || '—',
        profile: item.profile || '—',
        raw: item
      };
    });
  }

  /* ======================================================================
     渲染
     ====================================================================== */
  function renderTree() {
    var a = ar();
    var list = el('ui-artifacts-tree');
    var tree = el('ui-artifacts-tree');
    if (!list) {
      return;
    }
    list.textContent = '';
    if (isMock()) {
      (a.tree || []).forEach(function (item, index) {
        var key = 'mock:' + index;
        var li = document.createElement('li');
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'artifact-tree__item' + (a.treeSelection === key ? ' is-selected' : '');
        btn.setAttribute('data-action', 'artifacts.tree.select');
        btn.setAttribute('data-key', key);
        btn.textContent = (item.name || '') + ' (' + String(item.dirs || 0) + ')';
        li.appendChild(btn);
        list.appendChild(li);
      });
      var emptyMock = el('ui-artifacts-tree-empty');
      if (emptyMock) {
        emptyMock.hidden = (a.tree || []).length > 0;
      }
      return;
    }
    var buildNodes = function (parent, keys, depth) {
      if (depth > 12) {
        return;
      }
      (keys || []).forEach(function (key) {
        var node = a.treeNodes[key];
        if (!node) {
          return;
        }
        var li = document.createElement('li');
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'artifact-tree__item' + (a.treeSelection === key ? ' is-selected' : '');
        btn.setAttribute('data-action', 'artifacts.tree.select');
        btn.setAttribute('data-key', key);
        btn.textContent = node.label || node.path || key;
        if (node.type === 'dir') {
          btn.title = node.path || '';
        }
        li.appendChild(btn);
        if (node.children && node.children.length) {
          var ul = document.createElement('ul');
          buildNodes(ul, node.children, depth + 1);
          li.appendChild(ul);
        }
        parent.appendChild(li);
      });
    };
    buildNodes(list, a.treeRoots || [], 0);
    var empty = el('ui-artifacts-tree-empty');
    if (empty) {
      empty.hidden = (a.treeRoots || []).length > 0;
    }
    if (tree === list && false) {
      return;
    }
  }

  function visibleKeys(rows) {
    return rows.map(function (row) { return row.key; });
  }

  function renderRows(rows) {
    var a = ar();
    var body = el('ui-artifacts-body');
    if (body) {
      body.textContent = '';
      rows.forEach(function (row) {
        var tr = document.createElement('tr');
        tr.setAttribute('data-action', 'artifacts.row.click');
        tr.setAttribute('data-key', row.key);
        tr.className = 'is-selectable';
        if (a.selected[row.key]) {
          tr.classList.add('is-selected');
          tr.setAttribute('aria-selected', 'true');
        } else {
          tr.setAttribute('aria-selected', 'false');
        }
        var tdSelect = document.createElement('td');
        tdSelect.setAttribute('data-column', 'select');
        tdSelect.className = 'ui-table__select';
        if (a.checkboxMode) {
          var checkbox = document.createElement('input');
          checkbox.type = 'checkbox';
          checkbox.className = 'ui-checkbox';
          checkbox.setAttribute('data-role', 'artifact-check');
          checkbox.setAttribute('data-action', 'artifacts.row.check');
          checkbox.setAttribute('data-key', row.key);
          checkbox.setAttribute('aria-label', t('artifacts.selectLabel') + ' ' + row.name);
          checkbox.checked = !!a.selected[row.key];
          tdSelect.appendChild(checkbox);
        }
        tr.appendChild(tdSelect);
        tr.appendChild(makeTd('name', row.name));
        tr.appendChild(makeTd('size', row.size));
        tr.appendChild(makeTd('modified', row.modified));
        tr.appendChild(makeTd('variant', row.variant));
        tr.appendChild(makeTd('profile', row.profile));
        body.appendChild(tr);
      });
      if (!rows.length) {
        var trEmpty = document.createElement('tr');
        var tdEmpty = document.createElement('td');
        tdEmpty.setAttribute('colspan', '6');
        tdEmpty.className = 'ui-muted';
        tdEmpty.textContent = t('artifacts.list.empty');
        trEmpty.appendChild(tdEmpty);
        body.appendChild(trEmpty);
      }
    }
    var empty = el('ui-artifacts-empty');
    if (empty) {
      empty.hidden = rows.length > 0;
    }
    var table = el('ui-artifacts-table');
    if (table) {
      var wrap = table.parentElement;
      if (wrap) {
        wrap.hidden = rows.length === 0;
      }
    }
  }

  function makeTd(col, text) {
    var td = document.createElement('td');
    td.setAttribute('data-column', col);
    td.textContent = text == null || text === '' ? '—' : String(text);
    return td;
  }

  function renderSortHeaders() {
    var a = ar();
    var sort = a.sort || {};
    var map = { name: 'name', size: 'size', modified: 'mtime', variant: 'variant', profile: 'profile' };
    Object.keys(map).forEach(function (col) {
      qsa('#ui-artifacts-table th[data-column="' + col + '"]').forEach(function (th) {
        if (sort.key === map[col]) {
          th.setAttribute('aria-sort', sort.reverse ? 'descending' : 'ascending');
        } else {
          th.removeAttribute('aria-sort');
        }
      });
    });
  }

  function renderSelectionCount(rows) {
    var a = ar();
    var keys = Object.keys(a.selected || {});
    var dirs = {};
    if (isMock()) {
      dirs['all'] = true;
    } else {
      (a.items || []).forEach(function (item) {
        if (a.selected[item.path]) {
          dirs[item.parent_dir || ''] = true;
        }
      });
    }
    var count = 0;
    keys.forEach(function (key) {
      var exists = rows.some(function (row) { return row.key === key; }) ||
        (a.items || []).some(function (item) { return item.path === key; }) ||
        (a.rows || []).some(function (row) { return row.name === key; });
      if (exists) {
        count += 1;
      }
    });
    setText(el('ui-artifacts-selected-count'), tf('artifacts.selected', {
      selected: count,
      dirs: Object.keys(dirs).length
    }));
  }

  function clipboardText() {
    var a = ar();
    if (!a.clipboard || !a.clipboard.mode || !a.clipboard.count) {
      return t('artifacts.clipboardEmpty');
    }
    return tf(a.clipboard.mode === 'cut' ? 'artifacts.clipboardCut' : 'artifacts.clipboardCopy', {
      count: a.clipboard.count
    });
  }

  function render() {
    var a = ar();
    var scopeSelect = el('ui-artifacts-scope-select');
    if (scopeSelect) {
      scopeSelect.value = a.scope || 'auto';
    }
    var typeSelect = el('ui-artifacts-type-select');
    if (typeSelect) {
      typeSelect.value = a.type || 'bin';
    }
    var metaBox = el('ui-artifacts-show-metadata');
    if (metaBox) {
      metaBox.checked = !!a.showMetadata;
    }
    var nonBinBox = el('ui-artifacts-include-nonbin');
    if (nonBinBox) {
      nonBinBox.checked = !!a.includeNonBin;
    }
    var checkBox = el('ui-artifacts-checkbox-mode');
    if (checkBox) {
      checkBox.checked = !!a.checkboxMode;
    }
    renderTree();
    var rows = listItems();
    renderRows(rows);
    renderSortHeaders();
    renderSelectionCount(rows);
    var preview = el('ui-artifacts-preview');
    if (preview) {
      preview.textContent = a.previewText || t('artifacts.preview.empty');
    }
    var status = el('ui-artifacts-status');
    if (status) {
      var parts = [];
      if (a.loading) {
        parts.push(t('artifacts.loading'));
      }
      if (a.status) {
        parts.push(a.status);
      }
      parts.push(clipboardText());
      status.textContent = parts.join(t('common.listSep'));
    }
    var blocked = !!stateApi.get().sessionLost || !!stateApi.get().tokenMissing;
    ['artifacts.refresh', 'artifacts.view', 'artifacts.open', 'artifacts.open-folder',
      'artifacts.copy', 'artifacts.cut', 'artifacts.paste', 'artifacts.delete',
      'artifacts.rename', 'artifacts.system-copy', 'artifacts.system-paste',
      'artifacts.paste-to', 'artifacts.export-to', 'artifacts.copy-path',
      'artifacts.select-all', 'artifacts.clear-select', 'artifacts.add-files'].forEach(function (action) {
      qsa('[data-action="' + action + '"]').forEach(function (btn) {
        btn.disabled = blocked;
      });
    });
  }

  /* ======================================================================
     扫描 / 打开
     ====================================================================== */
  function open() {
    var a = ar();
    if (!isMock()) {
      a.previewText = '';
      a.previewPath = '';
    }
    UI.openDialog('ui-dlg-artifacts');
    render();
    if (isMock()) {
      return;
    }
    scan();
  }

  function scan() {
    var a = ar();
    if (isMock()) {
      render();
      return Promise.resolve(null);
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return Promise.resolve(null);
    }
    if (a.scope === 'browse' && !a.browseRoot) {
      a.status = t('artifacts.browseNeeded');
      render();
      return Promise.resolve(null);
    }
    a.loading = true;
    render();
    var payload = {
      scope: a.scope || 'auto',
      product: st.selectedProductId || null,
      kind: a.type || 'bin',
      include_metadata: !!a.showMetadata,
      all_dirs: !!a.includeNonBin
    };
    if (a.scope === 'browse') {
      payload.browse_root = a.browseRoot;
    }
    return api().call('artifacts.scan', payload).then(function (res) {
      a.loading = false;
      a.lastResult = res || {};
      a.roots = Array.isArray(res && res.roots) ? res.roots.slice() : [];
      a.items = Array.isArray(res && res.items) ? res.items.slice() : [];
      var built = buildTreeFromResponse(res && res.tree, a.items);
      a.treeNodes = built.nodes;
      a.treeRoots = built.roots;
      if (!a.treeSelection || !a.treeNodes[a.treeSelection]) {
        a.treeSelection = a.treeRoots[0] || '';
      }
      /* 保留仍存在的已选文件（跨目录保留；已删除文件自动丢弃） */
      var known = {};
      a.items.forEach(function (item) {
        known[item.path] = true;
      });
      var nextSelected = {};
      Object.keys(a.selected || {}).forEach(function (key) {
        if (known[key]) {
          nextSelected[key] = true;
        }
      });
      a.selected = nextSelected;
      if (!a.selected[a.anchor]) {
        a.anchor = '';
      }
      var count = a.items.length;
      var label = a.type === 'all' ? t('artifacts.type.all') : (a.type === 'hex' ? 'hex' : 'bin');
      a.status = count > 0 ? tf('artifacts.scanCount', { count: count, kind: label })
        : t('artifacts.scanEmpty');
      render();
      return res;
    }, function (err) {
      a.loading = false;
      a.status = err && err.message ? err.message : t('artifacts.scanFailed');
      render();
      showError(err, 'artifacts.scanFailed');
      return null;
    });
  }

  /* ======================================================================
     选择
     ====================================================================== */
  function onTreeSelect(ctx) {
    var a = ar();
    var element = ctx && ctx.element;
    if (!element) {
      return;
    }
    var key = element.getAttribute('data-key') || '';
    if (!key) {
      return;
    }
    a.treeSelection = key;
    if (isMock()) {
      a.anchor = '';
      render();
      return;
    }
    render();
  }

  function rowKeys() {
    return visibleKeys(listItems());
  }

  function selectedItems() {
    var a = ar();
    if (isMock()) {
      return [];
    }
    var out = [];
    (a.items || []).forEach(function (item) {
      if (a.selected[item.path]) {
        out.push(item);
      }
    });
    return out.sort(function (left, right) {
      return String(left.path || '').localeCompare(String(right.path || ''));
    });
  }

  function clearCurrentViewSelection(keys) {
    var a = ar();
    keys.forEach(function (key) {
      delete a.selected[key];
    });
  }

  function onRowClick(ctx) {
    var a = ar();
    var element = ctx && ctx.element;
    if (!element) {
      return;
    }
    var key = element.getAttribute('data-key') || '';
    if (!key) {
      return;
    }
    var event = ctx.event || {};
    var ctrl = !!(event.ctrlKey || event.metaKey);
    var shift = !!(event.shiftKey);
    var keys = rowKeys();
    if (shift && a.anchor && keys.indexOf(a.anchor) >= 0) {
      var start = keys.indexOf(a.anchor);
      var end = keys.indexOf(key);
      var lo = Math.min(start, end);
      var hi = Math.max(start, end);
      clearCurrentViewSelection(keys);
      for (var i = lo; i <= hi; i += 1) {
        a.selected[keys[i]] = true;
      }
    } else if (ctrl) {
      if (a.selected[key]) {
        delete a.selected[key];
      } else {
        a.selected[key] = true;
      }
      a.anchor = key;
    } else {
      clearCurrentViewSelection(keys);
      a.selected[key] = true;
      a.anchor = key;
    }
    render();
  }

  function onRowCheck(ctx) {
    var a = ar();
    var element = ctx && ctx.element;
    if (!element) {
      return;
    }
    var key = element.getAttribute('data-key') || '';
    if (!key) {
      return;
    }
    if (element.checked) {
      a.selected[key] = true;
    } else {
      delete a.selected[key];
    }
    a.anchor = key;
    render();
  }

  function selectAll() {
    var a = ar();
    var keys = rowKeys();
    clearCurrentViewSelection(keys);
    keys.forEach(function (key) {
      a.selected[key] = true;
    });
    a.status = tf('artifacts.selectedAll', { count: keys.length });
    render();
  }

  function clearSelection() {
    var a = ar();
    a.selected = {};
    a.anchor = '';
    a.status = t('artifacts.cleared');
    render();
  }

  /* ======================================================================
     操作
     ====================================================================== */
  function onScopeChange() {
    var a = ar();
    var select = el('ui-artifacts-scope-select');
    var value = select ? String(select.value || 'auto') : 'auto';
    if (isMock()) {
      a.scope = value;
      render();
      placeholder();
      return;
    }
    if (value === 'browse') {
      var previous = a.scope;
      global.BotyardViews.dirbrowser.open({
        mode: 'dirs',
        multi: false,
        initialPath: a.browseRoot || '',
        titleKey: 'artifacts.browseTitle',
        confirmKey: 'dirbrowser.addSelected',
        showCurrent: true,
        onPick: function (paths) {
          if (!paths || !paths.length) {
            return;
          }
          a.scope = 'browse';
          a.browseRoot = paths[0];
          render();
          scan();
        },
        onCancel: function () {
          a.scope = previous || 'auto';
          var sel = el('ui-artifacts-scope-select');
          if (sel) {
            sel.value = a.scope;
          }
          render();
        }
      });
      return;
    }
    a.scope = value;
    if (a.scope !== 'browse') {
      /* 保留 browseRoot 以便再次选择浏览目录时作初始路径 */
    }
    render();
    scan();
  }

  function onTypeChange() {
    var a = ar();
    var select = el('ui-artifacts-type-select');
    a.type = select ? String(select.value || 'bin') : 'bin';
    if (isMock()) {
      render();
      placeholder();
      return;
    }
    render();
    scan();
  }

  function onMetaChange() {
    var a = ar();
    var box = el('ui-artifacts-show-metadata');
    a.showMetadata = !!(box && box.checked);
    if (isMock()) {
      render();
      placeholder();
      return;
    }
    render();
    scan();
  }

  function onNonBinChange() {
    var a = ar();
    var box = el('ui-artifacts-include-nonbin');
    a.includeNonBin = !!(box && box.checked);
    if (isMock()) {
      render();
      placeholder();
      return;
    }
    render();
    scan();
  }

  function onCheckboxModeChange() {
    var a = ar();
    var box = el('ui-artifacts-checkbox-mode');
    a.checkboxMode = !!(box && box.checked);
    render();
  }

  function onSort(ctx) {
    var a = ar();
    var element = ctx && ctx.element;
    var col = element ? element.getAttribute('data-sort') || '' : '';
    if (!col) {
      return;
    }
    if (a.sort.key === col) {
      a.sort.reverse = !a.sort.reverse;
    } else {
      a.sort.key = col;
      a.sort.reverse = col === 'mtime' || col === 'size';
    }
    render();
  }

  function viewSelected() {
    var a = ar();
    if (isMock()) {
      placeholder();
      return;
    }
    var items = selectedItems();
    if (!items.length) {
      UI.toast('info', t('artifacts.needSelect'));
      return;
    }
    var path = items[0].path;
    api().call('artifacts.preview', { path: path }).then(function (res) {
      a.previewText = res && res.text != null ? String(res.text) : '';
      a.previewPath = res && res.path ? String(res.path) : path;
      a.status = tf('artifacts.previewLoaded', { name: res && res.name ? res.name : basename(path) });
      render();
    }, function (err) {
      a.status = err && err.message ? err.message : t('artifacts.previewFailed');
      render();
      showError(err, 'artifacts.previewFailed');
    });
  }

  function openSelected() {
    if (isMock()) {
      placeholder();
      return;
    }
    var items = selectedItems();
    if (!items.length) {
      UI.toast('info', t('artifacts.needSelect'));
      return;
    }
    api().call('open', { target: 'file', path: items[0].path }).then(function (res) {
      if (res && res.launched === false) {
        UI.toast('warn', res.message || t('common.open.failed'));
      }
    }, function (err) {
      showError(err, 'artifacts.openFailed');
    });
  }

  function currentTargetDir() {
    var a = ar();
    if (isMock()) {
      return '';
    }
    var node = a.treeNodes[a.treeSelection];
    if (node) {
      if (node.type === 'dir' && node.path) {
        return node.path;
      }
      if (node.type === 'owner' && node.root) {
        return node.root;
      }
    }
    var items = selectedItems();
    if (items.length && items[0].parent_dir) {
      return items[0].parent_dir;
    }
    if (a.roots && a.roots.length) {
      return a.roots[0];
    }
    return '';
  }

  function openFolderSelected() {
    if (isMock()) {
      placeholder();
      return;
    }
    var items = selectedItems();
    var dir = items.length && items[0].parent_dir ? items[0].parent_dir : currentTargetDir();
    if (!dir) {
      UI.toast('info', t('artifacts.needTarget'));
      return;
    }
    api().call('open', { target: 'folder', path: dir }).then(function (res) {
      if (res && res.launched === false) {
        UI.toast('warn', res.message || t('common.open.failed'));
      }
    }, function (err) {
      showError(err, 'artifacts.openFailed');
    });
  }

  function copySelected(cut) {
    var a = ar();
    if (isMock()) {
      placeholder();
      return;
    }
    var items = selectedItems();
    if (!items.length) {
      UI.toast('info', t('artifacts.needSelect'));
      return;
    }
    var paths = items.map(function (item) { return item.path; });
    var action = cut ? 'artifacts.cut' : 'artifacts.copy';
    api().call(action, { paths: paths }).then(function (res) {
      a.clipboard = {
        mode: res && res.mode ? res.mode : (cut ? 'cut' : 'copy'),
        count: res && typeof res.count === 'number' ? res.count : paths.length,
        paths: Array.isArray(res && res.paths) ? res.paths.slice() : paths
      };
      a.status = res && res.status ? String(res.status) :
        tf(cut ? 'artifacts.cutDone' : 'artifacts.copyDone', { count: paths.length });
      UI.toast('success', a.status);
      render();
    }, function (err) {
      a.status = err && err.message ? err.message : t('artifacts.copyFailed');
      render();
      showError(err, 'artifacts.copyFailed');
    });
  }

  function askConflict(count, names) {
    if (typeof app().choose !== 'function') {
      return Promise.resolve('cancel');
    }
    return app().choose(t('artifacts.conflictTitle'), tf('artifacts.conflictMessage', {
      count: count,
      names: names || ''
    }), [
      { value: 'overwrite', label: t('artifacts.conflict.overwrite'), kind: 'primary' },
      { value: 'rename', label: t('artifacts.conflict.rename'), kind: 'default' },
      { value: 'cancel', label: t('common.dialog.cancel'), kind: 'default' }
    ]);
  }

  function conflictsFrom(err) {
    var details = err && err.details ? err.details : {};
    var conflicts = Array.isArray(details.conflicts) ? details.conflicts : [];
    return conflicts.map(function (item) {
      return typeof item === 'string' ? item : (item.name || String(item));
    });
  }

  function afterChange(res, fallbackKey) {
    var a = ar();
    var message = res && res.status ? String(res.status) : t(fallbackKey || 'artifacts.done');
    var errors = res && Array.isArray(res.errors) ? res.errors : [];
    var finalStatus = errors.length
      ? message + t('common.listSep') + tf('artifacts.errors', { items: errors.slice(0, 5).join(t('common.listSep')) })
      : message;
    a.previewPath = '';
    render();
    var finished = function () {
      /* scan 会写入扫描计数，这里在扫描结束后恢复本次操作的结果提示（对齐 Tk _after_change） */
      a.status = finalStatus;
      render();
      UI.toast(errors.length ? 'warn' : 'success', finalStatus);
    };
    var pendingScan = scan();
    if (pendingScan && typeof pendingScan.then === 'function') {
      pendingScan.then(finished, finished);
    } else {
      finished();
    }
  }

  function doPaste(target, conflict) {
    var a = ar();
    if (!target) {
      UI.toast('info', t('artifacts.needTarget'));
      return;
    }
    var payload = { target: target };
    if (conflict) {
      payload.conflict = conflict;
    }
    api().call('artifacts.paste', payload).then(function (res) {
      if (res && (res.clipboard_cleared || (a.clipboard.mode === 'cut' && !(res.errors && res.errors.length)))) {
        a.clipboard = { mode: '', count: 0, paths: [] };
      }
      afterChange(res, 'artifacts.pasteDone');
    }, function (err) {
      var code = err && err.code ? err.code : '';
      if (code === 'artifact_conflict' && !conflict) {
        var conflicts = conflictsFrom(err);
        askConflict(conflicts.length, conflicts.join(' ')).then(function (choice) {
          if (choice === 'overwrite' || choice === 'rename') {
            doPaste(target, choice);
          }
        });
        return;
      }
      if (code === 'clipboard_empty') {
        a.clipboard = { mode: '', count: 0, paths: [] };
        a.status = err.message || t('artifacts.clipboardEmpty');
      } else if (code === 'clipboard_stale') {
        a.clipboard = { mode: '', count: 0, paths: [] };
        a.status = err.message || t('artifacts.clipboardStale');
      } else {
        a.status = err && err.message ? err.message : t('artifacts.pasteFailed');
      }
      render();
      if (code === 'clipboard_empty' || code === 'clipboard_stale') {
        UI.toast('info', a.status);
      } else {
        showError(err, 'artifacts.pasteFailed');
      }
    });
  }

  function pasteSelected() {
    if (isMock()) {
      placeholder();
      return;
    }
    /* 剪贴板保存在服务端会话：刷新页面后本地没有记录也应直接调用，由后端判定空/过期 */
    doPaste(currentTargetDir(), null);
  }

  function pasteTo() {
    if (isMock()) {
      placeholder();
      return;
    }
    global.BotyardViews.dirbrowser.open({
      mode: 'dirs',
      multi: false,
      initialPath: currentTargetDir() || '',
      titleKey: 'artifacts.pasteToTitle',
      confirmKey: 'dirbrowser.select',
      showCurrent: true,
      onPick: function (paths) {
        if (paths && paths.length) {
          doPaste(paths[0], null);
        }
      }
    });
  }

  function doExport(paths, target, conflict) {
    var payload = { paths: paths, target: target };
    if (conflict) {
      payload.conflict = conflict;
    }
    api().call('artifacts.export', payload).then(function (res) {
      afterChange(res, 'artifacts.exportDone');
    }, function (err) {
      var code = err && err.code ? err.code : '';
      if (code === 'artifact_conflict' && !conflict) {
        var conflicts = conflictsFrom(err);
        askConflict(conflicts.length, conflicts.join(' ')).then(function (choice) {
          if (choice === 'overwrite' || choice === 'rename') {
            doExport(paths, target, choice);
          }
        });
        return;
      }
      var a = ar();
      a.status = err && err.message ? err.message : t('artifacts.exportFailed');
      render();
      showError(err, 'artifacts.exportFailed');
    });
  }

  function exportTo() {
    var a = ar();
    if (isMock()) {
      placeholder();
      return;
    }
    var items = selectedItems();
    if (!items.length) {
      UI.toast('info', t('artifacts.needSelect'));
      return;
    }
    var paths = items.map(function (item) { return item.path; });
    global.BotyardViews.dirbrowser.open({
      mode: 'dirs',
      multi: false,
      initialPath: '',
      titleKey: 'artifacts.exportTitle',
      confirmKey: 'dirbrowser.select',
      showCurrent: true,
      onPick: function (picked) {
        if (picked && picked.length) {
          doExport(paths, picked[0], null);
        }
      }
    });
  }

  function deleteSelected() {
    var a = ar();
    if (isMock()) {
      placeholder();
      return;
    }
    var items = selectedItems();
    if (!items.length) {
      UI.toast('info', t('artifacts.needSelect'));
      return;
    }
    var paths = items.map(function (item) { return item.path; });
    app().confirm(t('artifacts.deleteTitle'), tf('artifacts.deleteConfirm', {
      count: paths.length
    })).then(function (ok) {
      if (!ok) {
        return;
      }
      api().call('artifacts.delete', { paths: paths }).then(function (res) {
        var deleted = Array.isArray(res && res.deleted) ? res.deleted : [];
        deleted.forEach(function (item) {
          delete a.selected[typeof item === 'string' ? item : (item.path || '')];
        });
        afterChange(res, 'artifacts.deleteDone');
      }, function (err) {
        a.status = err && err.message ? err.message : t('artifacts.deleteFailed');
        render();
        showError(err, 'artifacts.deleteFailed');
      });
    });
  }

  function renameSelected() {
    var a = ar();
    if (isMock()) {
      placeholder();
      return;
    }
    var items = selectedItems();
    if (items.length !== 1) {
      UI.toast('info', t('artifacts.renameSingle'));
      return;
    }
    var path = items[0].path;
    var name = items[0].name || basename(path);
    if (typeof app().prompt !== 'function') {
      return;
    }
    app().prompt(t('artifacts.renameTitle'), t('artifacts.renamePrompt'), name).then(function (value) {
      if (value === null || value === undefined) {
        return;
      }
      var newName = String(value).trim();
      if (!newName || newName === name) {
        return;
      }
      api().call('artifacts.rename', { path: path, new_name: newName }).then(function (res) {
        delete a.selected[path];
        if (res && res.path) {
          a.selected[res.path] = true;
        }
        var message = res && res.status ? String(res.status) : t('artifacts.renamed');
        render();
        var pendingScan = scan();
        var done = function () {
          a.status = message;
          UI.toast('success', message);
          render();
        };
        if (pendingScan && typeof pendingScan.then === 'function') {
          pendingScan.then(done, done);
        } else {
          done();
        }
      }, function (err) {
        a.status = err && err.message ? err.message : t('artifacts.renameFailed');
        render();
        showError(err, 'artifacts.renameFailed');
      });
    });
  }

  function copyPath() {
    var a = ar();
    if (isMock()) {
      placeholder();
      return;
    }
    var items = selectedItems();
    if (!items.length) {
      UI.toast('info', t('artifacts.needSelect'));
      return;
    }
    var text = items.map(function (item) { return item.path; }).join('\n');
    UI.copyText(text).then(function (ok) {
      if (ok) {
        a.status = t('artifacts.pathCopied');
        UI.toast('success', a.status);
      } else {
        UI.toast('error', t('common.copyFailed'));
      }
      render();
    });
  }

  function systemCopy() {
    var a = ar();
    if (isMock()) {
      placeholder();
      return;
    }
    var items = selectedItems();
    if (!items.length) {
      UI.toast('info', t('artifacts.needSelect'));
      return;
    }
    var paths = items.map(function (item) { return item.path; });
    api().call('artifacts.systemCopy', { paths: paths }).then(function (res) {
      a.status = res && res.status ? String(res.status) : t('artifacts.systemCopyDone');
      UI.toast('success', a.status);
      render();
    }, function (err) {
      if (err && (err.status === 501 || err.code === 'unsupported_platform')) {
        a.status = err.message || t('artifacts.systemUnavailable');
        UI.toast('warn', a.status);
        render();
        return;
      }
      a.status = err && err.message ? err.message : t('artifacts.systemCopyFailed');
      render();
      showError(err, 'artifacts.systemCopyFailed');
    });
  }

  function doSystemPaste(target, conflict) {
    var a = ar();
    if (!target) {
      UI.toast('info', t('artifacts.needTarget'));
      return;
    }
    var payload = { target: target };
    if (conflict) {
      payload.conflict = conflict;
    }
    api().call('artifacts.systemPaste', payload).then(function (res) {
      if (res && res.empty) {
        a.status = res.status || t('artifacts.systemEmpty');
        UI.toast('info', a.status);
        render();
        return;
      }
      afterChange(res, 'artifacts.systemPasteDone');
    }, function (err) {
      var code = err && err.code ? err.code : '';
      if (code === 'artifact_conflict' && !conflict) {
        var conflicts = conflictsFrom(err);
        askConflict(conflicts.length, conflicts.join(' ')).then(function (choice) {
          if (choice === 'overwrite' || choice === 'rename') {
            doSystemPaste(target, choice);
          }
        });
        return;
      }
      if (err && (err.status === 501 || code === 'unsupported_platform')) {
        a.status = err.message || t('artifacts.systemUnavailable');
        UI.toast('warn', a.status);
        render();
        return;
      }
      a.status = err && err.message ? err.message : t('artifacts.systemPasteFailed');
      render();
      showError(err, 'artifacts.systemPasteFailed');
    });
  }

  function systemPaste() {
    var a = ar();
    if (isMock()) {
      placeholder();
      return;
    }
    doSystemPaste(currentTargetDir(), null);
  }

  function addFiles() {
    if (isMock()) {
      placeholder();
      return;
    }
    global.BotyardViews.dirbrowser.open({
      mode: 'files',
      multi: true,
      initialPath: '',
      titleKey: 'artifacts.addFilesTitle',
      confirmKey: 'artifacts.addFilesSelect',
      showCurrent: false,
      onPick: function (paths) {
        if (!paths || !paths.length) {
          return;
        }
        var a = ar();
        api().call('artifacts.copy', { paths: paths }).then(function (res) {
          a.clipboard = {
            mode: 'copy',
            count: res && typeof res.count === 'number' ? res.count : paths.length,
            paths: Array.isArray(res && res.paths) ? res.paths.slice() : paths
          };
          a.status = tf('artifacts.addFilesCopied', { count: a.clipboard.count });
          UI.toast('success', a.status);
          render();
        }, function (err) {
          a.status = err && err.message ? err.message : t('artifacts.addFilesFailed');
          render();
          showError(err, 'artifacts.addFilesFailed');
        });
      }
    });
  }

  function onRowDblClick(target) {
    var row = target && target.closest ? target.closest('tr[data-key]') : null;
    if (!row) {
      return;
    }
    if (isMock()) {
      return;
    }
    openSelected();
  }

  function onProductsChanged() {
    if (isMock()) {
      return;
    }
    var dlg = el('ui-dlg-artifacts');
    if (!dlg || !dlg.open) {
      return;
    }
    if (productsChangedTimer) {
      global.clearTimeout(productsChangedTimer);
    }
    productsChangedTimer = global.setTimeout(function () {
      productsChangedTimer = null;
      scan();
    }, 200);
  }

  global.BotyardViews = global.BotyardViews || {};
  global.BotyardViews.artifacts = {
    open: open,
    scan: scan,
    render: render,
    onTreeSelect: onTreeSelect,
    onRowClick: onRowClick,
    onRowCheck: onRowCheck,
    onRowDblClick: onRowDblClick,
    selectAll: selectAll,
    clearSelection: clearSelection,
    onScopeChange: onScopeChange,
    onTypeChange: onTypeChange,
    onMetaChange: onMetaChange,
    onNonBinChange: onNonBinChange,
    onCheckboxModeChange: onCheckboxModeChange,
    onSort: onSort,
    viewSelected: viewSelected,
    openSelected: openSelected,
    openFolderSelected: openFolderSelected,
    copySelected: copySelected,
    pasteSelected: pasteSelected,
    pasteTo: pasteTo,
    exportTo: exportTo,
    deleteSelected: deleteSelected,
    renameSelected: renameSelected,
    copyPath: copyPath,
    systemCopy: systemCopy,
    systemPaste: systemPaste,
    addFiles: addFiles,
    onProductsChanged: onProductsChanged
  };
}(window));
