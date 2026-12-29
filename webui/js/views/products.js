/* ==========================================================================
   build-gui 产品管理模态视图（webui/js/views/products.js）
   --------------------------------------------------------------------------
   职责（契约 3.6；对应旧 Tk ProductManager / _RecordEditor / add_project_dialog）：
     - 记录表（id/kind/path/note）：来自 bootstrap.product_manager.records 或
       GET /api/products/discover、POST /api/products/{scan,add,edit,delete} 的 records；
     - 刷新发现未登记工程（GET /api/products/discover，读写分离：只读不写盘）；
     - 扫描目录…（目录浏览器选目录 → POST /api/products/scan，会话待登记列表）；
     - 添加未登记工程（勾选待登记 → POST /api/products/add source=discovered）；
     - 添加工程…（构建页按钮：目录浏览器多选 → POST /api/products/add source=chooser）；
     - 编辑（内联表单 → POST /api/products/edit，保留未展示字段）；
     - 删除（确认 → POST /api/products/delete，只改 products.json 不删目录）；
     - 打开 products.json（POST /api/open target=products_json）；
     - products_changed 后刷新记录与待登记列表。
   预览模式使用 mock 记录，操作给占位提示。文案一律来自 labels 键。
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

  function basename(path) {
    var text = String(path || '');
    var parts = text.split(/[\\/]/);
    return parts[parts.length - 1] || text;
  }

  function pu() {
    var st = stateApi.get();
    if (!st.productsUi || typeof st.productsUi !== 'object') {
      st.productsUi = {};
    }
    var p = st.productsUi;
    if (!Array.isArray(p.records)) {
      p.records = [];
    }
    if (!Array.isArray(p.pending)) {
      p.pending = [];
    }
    if (!p.selectedPending || typeof p.selectedPending !== 'object') {
      p.selectedPending = {};
    }
    if (typeof p.selectedId !== 'string') {
      p.selectedId = '';
    }
    if (typeof p.editingOriginalId !== 'string') {
      p.editingOriginalId = '';
    }
    if (typeof p.status !== 'string') {
      p.status = '';
    }
    return p;
  }

  function recordsList() {
    var st = stateApi.get();
    if (isMock()) {
      return Array.isArray(st.productRecords) ? st.productRecords : [];
    }
    if (Array.isArray(st.productManagerRecords) && st.productManagerRecords.length) {
      return st.productManagerRecords;
    }
    if (st.productManagerRecords && Array.isArray(st.productManagerRecords)) {
      return st.productManagerRecords;
    }
    return pu().records || [];
  }

  function pendingList() {
    var p = pu();
    if (isMock()) {
      return [];
    }
    return p.pending || [];
  }

  function applyRecords(records) {
    var st = stateApi.get();
    if (Array.isArray(records)) {
      st.productManagerRecords = records;
      st.productRecords = records.map(function (record) {
        return {
          id: record.id || '',
          kind: record.kind || '',
          path: record.path || '',
          note: record.note || ''
        };
      });
      pu().records = records;
    }
  }

  function normalizePending(list) {
    var out = [];
    var seen = {};
    (Array.isArray(list) ? list : []).forEach(function (item) {
      if (!item) {
        return;
      }
      var root = typeof item === 'string' ? item : (item.root || (item.record && item.record.path) || '');
      var record = typeof item === 'string' ? null : (item.record || item);
      if (!root || seen[root]) {
        return;
      }
      seen[root] = true;
      out.push({
        root: root,
        record: record || { id: basename(root), displayName: basename(root), path: root, kind: '', note: '' }
      });
    });
    return out;
  }

  function mergePending(primary, extra) {
    var merged = normalizePending(primary).concat(normalizePending(extra));
    var seen = {};
    var result = [];
    merged.forEach(function (item) {
      if (seen[item.root]) {
        return;
      }
      seen[item.root] = true;
      result.push(item);
    });
    return result;
  }

  function refreshDiscover() {
    var p = pu();
    if (isMock()) {
      render();
      return Promise.resolve(null);
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return Promise.resolve(null);
    }
    p.discovering = true;
    render();
    return api().call('products.discover', {}).then(function (res) {
      p.discovering = false;
      if (Array.isArray(res && res.records)) {
        applyRecords(res.records);
      }
      var discovered = Array.isArray(res && res.discovered) ? res.discovered : [];
      var existing = (st.productManagerPending || []).slice();
      p.pending = mergePending(discovered, existing);
      render();
      return res;
    }, function (err) {
      p.discovering = false;
      p.status = err && err.message ? err.message : t('products.discoverFailed');
      render();
      showError(err, 'products.discoverFailed');
      return null;
    });
  }

  function open() {
    var p = pu();
    p.selectedId = '';
    p.selectedPending = {};
    p.status = '';
    p.editingOriginalId = '';
    showEditor(false);
    UI.openDialog('ui-dlg-products');
    render();
    if (isMock()) {
      return;
    }
    refreshDiscover();
  }

  function render() {
    var p = pu();
    var records = recordsList();
    if (!isMock() && Array.isArray(stateApi.get().productManagerRecords)) {
      p.records = stateApi.get().productManagerRecords;
    }
    var body = el('ui-products-body');
    if (body) {
      body.textContent = '';
      records.forEach(function (record) {
        var tr = document.createElement('tr');
        tr.setAttribute('data-action', 'products.row.select');
        tr.setAttribute('data-id', record.id || '');
        tr.className = 'is-selectable';
        if (p.selectedId && p.selectedId === record.id) {
          tr.classList.add('is-selected');
          tr.setAttribute('aria-selected', 'true');
        } else {
          tr.setAttribute('aria-selected', 'false');
        }
        tr.appendChild(makeTd('id', record.id));
        tr.appendChild(makeTd('kind', record.kind));
        tr.appendChild(makeTd('path', record.path));
        tr.appendChild(makeTd('note', record.note));
        body.appendChild(tr);
      });
      if (!records.length) {
        var trEmpty = document.createElement('tr');
        var tdEmpty = document.createElement('td');
        tdEmpty.setAttribute('colspan', '4');
        tdEmpty.className = 'ui-muted';
        tdEmpty.textContent = t('products.empty');
        trEmpty.appendChild(tdEmpty);
        body.appendChild(trEmpty);
      }
    }
    var pending = pendingList();
    var pendingListEl = el('ui-products-pending-list');
    if (pendingListEl) {
      pendingListEl.textContent = '';
      pending.forEach(function (item) {
        var li = document.createElement('li');
        var label = document.createElement('label');
        label.className = 'ui-check products-pending-item';
        var checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.className = 'ui-checkbox';
        checkbox.setAttribute('data-action', 'products.pending.check');
        checkbox.setAttribute('data-key', item.root);
        checkbox.checked = !!p.selectedPending[item.root];
        label.appendChild(checkbox);
        var span = document.createElement('span');
        var record = item.record || {};
        var kind = record.kind || '—';
        span.textContent = (record.displayName || record.id || basename(item.root)) +
          ' · ' + kind + ' · ' + item.root;
        label.appendChild(span);
        li.appendChild(label);
        pendingListEl.appendChild(li);
      });
      if (!pending.length) {
        var emptyLi = document.createElement('li');
        emptyLi.className = 'file-tree__empty';
        emptyLi.textContent = t('products.pendingEmpty');
        pendingListEl.appendChild(emptyLi);
      }
    }
    var pendingPanel = el('ui-products-pending-panel');
    if (pendingPanel) {
      pendingPanel.hidden = pending.length === 0 && isMock();
    }
    var summary = el('ui-products-summary');
    if (summary) {
      if (isMock()) {
        setText(summary, records.length ? t('products.summary') : t('common.phase1.noData'));
      } else if (records.length || pending.length) {
        setText(summary, tf('products.summaryFormat', {
          count: records.length,
          pending: pending.length
        }));
      } else {
        setText(summary, t('common.phase1.noData'));
      }
    }
    var status = el('ui-products-status');
    if (status) {
      setText(status, p.status || '');
    }
    var editor = el('ui-products-editor');
    if (editor) {
      editor.hidden = !p.editingOriginalId;
    }
    var hasSelection = !!p.selectedId;
    var blocked = !!stateApi.get().sessionLost || !!stateApi.get().tokenMissing;
    qsa('[data-action="products.edit"], [data-action="products.delete"]').forEach(function (btn) {
      btn.disabled = blocked || !hasSelection;
    });
    ['products.add-pending', 'products.scan', 'products.open-json'].forEach(function (action) {
      qsa('[data-action="' + action + '"]').forEach(function (btn) {
        btn.disabled = blocked;
      });
    });
  }

  function makeTd(col, text) {
    var td = document.createElement('td');
    td.setAttribute('data-column', col);
    td.textContent = text == null || text === '' ? '—' : String(text);
    return td;
  }

  function onRowClick(ctx) {
    var p = pu();
    var element = ctx && ctx.element;
    if (!element) {
      return;
    }
    var id = element.getAttribute('data-id') || '';
    p.selectedId = id;
    render();
  }

  function onPendingCheck(ctx) {
    var p = pu();
    var element = ctx && ctx.element;
    if (!element) {
      return;
    }
    var root = element.getAttribute('data-key') || '';
    if (!root) {
      return;
    }
    if (element.checked) {
      p.selectedPending[root] = true;
    } else {
      delete p.selectedPending[root];
    }
    render();
  }

  function selectedRecord() {
    var p = pu();
    var records = recordsList();
    for (var i = 0; i < records.length; i += 1) {
      if (records[i].id === p.selectedId) {
        return records[i];
      }
    }
    return null;
  }

  function showEditor(show) {
    var editor = el('ui-products-editor');
    if (editor) {
      editor.hidden = !show;
    }
  }

  function edit() {
    var p = pu();
    var record = selectedRecord();
    if (!record) {
      p.status = t('products.pickRow');
      UI.toast('info', p.status);
      render();
      return;
    }
    p.editingOriginalId = record.id || '';
    p.status = '';
    setValue('ui-products-edit-id', record.id || '');
    setValue('ui-products-edit-display', record.displayName || record.display_name || '');
    setValue('ui-products-edit-path', record.path || '');
    var kind = record.kind || 'team-dev';
    var kindSelect = el('ui-products-edit-kind');
    if (kindSelect) {
      kindSelect.value = kind;
      if (kindSelect.value !== kind) {
        kindSelect.value = 'team-dev';
      }
    }
    setValue('ui-products-edit-note', record.note || '');
    setValue('ui-products-edit-opt', record.optimizationVariable || '');
    render();
    var idInput = el('ui-products-edit-id');
    if (idInput && typeof idInput.focus === 'function') {
      idInput.focus();
    }
  }

  function setValue(id, value) {
    var node = el(id);
    if (node) {
      node.value = value == null ? '' : String(value);
    }
  }

  function inputValue(id) {
    var node = el(id);
    return node ? String(node.value == null ? '' : node.value) : '';
  }

  function cancelEdit() {
    var p = pu();
    p.editingOriginalId = '';
    render();
  }

  function saveEditor() {
    var p = pu();
    if (isMock()) {
      placeholder();
      return;
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    var originalId = p.editingOriginalId;
    if (!originalId) {
      return;
    }
    if (p.saving) {
      return;
    }
    var record = {
      id: inputValue('ui-products-edit-id').trim(),
      displayName: inputValue('ui-products-edit-display').trim(),
      path: inputValue('ui-products-edit-path').trim(),
      kind: inputValue('ui-products-edit-kind') || 'team-dev',
      note: inputValue('ui-products-edit-note'),
      optimizationVariable: inputValue('ui-products-edit-opt').trim()
    };
    p.saving = true;
    p.status = t('products.saving');
    render();
    api().call('products.edit', { original_id: originalId, record: record }).then(function (res) {
      p.saving = false;
      if (Array.isArray(res && res.records)) {
        applyRecords(res.records);
      }
      p.editingOriginalId = '';
      if (res && res.product) {
        p.selectedId = res.product;
      }
      p.status = t('products.saved');
      UI.toast('success', p.status);
      render();
      if (app().refreshBootstrap) {
        app().refreshBootstrap({ preserveSelection: true, reason: 'products' }).catch(function () {});
      }
    }, function (err) {
      p.saving = false;
      p.status = err && err.message ? err.message : t('products.saveFailed');
      render();
      showError(err, 'products.saveFailed');
    });
  }

  function addPending() {
    var p = pu();
    if (isMock()) {
      placeholder();
      return;
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    var pending = pendingList();
    var selected = [];
    pending.forEach(function (item) {
      if (p.selectedPending[item.root]) {
        selected.push(item);
      }
    });
    if (!selected.length) {
      p.status = t('products.pendingPick');
      UI.toast('info', p.status);
      render();
      return;
    }
    if (p.saving) {
      return;
    }
    p.saving = true;
    p.status = t('products.adding');
    render();
    var roots = selected.map(function (item) { return item.root; });
    api().call('products.add', { roots: roots, source: 'discovered' }).then(function (res) {
      p.saving = false;
      if (Array.isArray(res && res.records)) {
        applyRecords(res.records);
      }
      var added = Array.isArray(res && res.added) ? res.added : [];
      var skipped = Array.isArray(res && res.skipped) ? res.skipped : [];
      roots.forEach(function (root) {
        delete p.selectedPending[root];
      });
      var addedSet = {};
      added.forEach(function (item) { addedSet[item.id] = true; });
      p.pending = pending.filter(function (item) {
        return roots.indexOf(item.root) < 0 || !addedSet[item.record && item.record.id];
      });
      var message = tf('products.added', { count: added.length });
      if (skipped.length) {
        message += t('common.listSep') + tf('products.skipped', {
          items: skipped.map(function (item) {
            return (item.path || '') + ' ' + (item.reason || '');
          }).join(t('common.listSep'))
        });
      }
      p.status = message;
      UI.toast(added.length ? 'success' : 'warn', message);
      render();
      if (app().refreshBootstrap) {
        app().refreshBootstrap({ preserveSelection: true, reason: 'products' }).catch(function () {});
      }
    }, function (err) {
      p.saving = false;
      p.status = err && err.message ? err.message : t('products.addFailed');
      render();
      showError(err, 'products.addFailed');
    });
  }

  function addDirs(paths) {
    if (isMock()) {
      placeholder();
      return;
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    if (!paths || !paths.length) {
      return;
    }
    var p = pu();
    p.saving = true;
    api().call('products.add', { roots: paths, source: 'chooser' }).then(function (res) {
      p.saving = false;
      if (Array.isArray(res && res.records)) {
        applyRecords(res.records);
      }
      var added = Array.isArray(res && res.added) ? res.added : [];
      var skipped = Array.isArray(res && res.skipped) ? res.skipped : [];
      var message = tf('products.added', { count: added.length });
      if (skipped.length) {
        message += t('common.listSep') + tf('products.skipped', {
          items: skipped.map(function (item) {
            return (item.path || '') + ' ' + (item.reason || '');
          }).join(t('common.listSep'))
        });
      }
      p.status = message;
      UI.toast(added.length ? 'success' : 'warn', message);
      if (app().localLog) {
        app().localLog(message, added.length ? 'ok' : 'warn');
      }
      render();
      if (app().refreshBootstrap) {
        app().refreshBootstrap({ preserveSelection: true, reason: 'products' }).catch(function () {});
      }
    }, function (err) {
      p.saving = false;
      p.status = err && err.message ? err.message : t('products.addFailed');
      render();
      showError(err, 'products.addFailed');
    });
  }

  function scan() {
    if (isMock()) {
      placeholder();
      return;
    }
    var p = pu();
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    global.BotyardViews.dirbrowser.open({
      mode: 'dirs',
      multi: false,
      initialPath: '',
      titleKey: 'products.scanTitle',
      confirmKey: 'dirbrowser.select',
      showCurrent: true,
      onPick: function (paths) {
        if (!paths || !paths.length) {
          return;
        }
        p.status = t('products.scanning');
        render();
        api().call('products.scan', { path: paths[0] }).then(function (res) {
          var incoming = Array.isArray(res && res.pending) ? res.pending : [];
          p.pending = mergePending(incoming, p.pending);
          p.status = res && res.message ? String(res.message) : tf('products.scanned', { count: incoming.length });
          UI.toast('info', p.status);
          render();
        }, function (err) {
          p.status = err && err.message ? err.message : t('products.scanFailed');
          render();
          showError(err, 'products.scanFailed');
        });
      }
    });
  }

  function deleteRecord() {
    var p = pu();
    if (isMock()) {
      placeholder();
      return;
    }
    var record = selectedRecord();
    if (!record) {
      p.status = t('products.pickRow');
      UI.toast('info', p.status);
      render();
      return;
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    app().confirm(t('products.deleteTitle'), tf('products.deleteConfirm', {
      id: record.id || '',
      path: record.path || ''
    })).then(function (ok) {
      if (!ok) {
        return;
      }
      api().call('products.delete', { id: record.id }).then(function (res) {
        if (Array.isArray(res && res.records)) {
          applyRecords(res.records);
        }
        p.selectedId = '';
        p.status = tf('products.deleted', { id: record.id });
        UI.toast('success', p.status);
        render();
        if (app().refreshBootstrap) {
          app().refreshBootstrap({ preserveSelection: true, reason: 'products' }).catch(function () {});
        }
      }, function (err) {
        p.status = err && err.message ? err.message : t('products.deleteFailed');
        render();
        showError(err, 'products.deleteFailed');
      });
    });
  }

  function openJson() {
    if (isMock()) {
      placeholder();
      return;
    }
    api().call('open', { target: 'products_json' }).then(function (res) {
      if (res && res.launched === false) {
        UI.toast('warn', res.message || t('common.open.failed'));
      }
    }, function (err) {
      showError(err, 'common.open.failed');
    });
  }

  function onProductsChanged() {
    if (isMock()) {
      return;
    }
    var dlg = el('ui-dlg-products');
    if (!dlg || !dlg.open) {
      return;
    }
    if (productsChangedTimer) {
      global.clearTimeout(productsChangedTimer);
    }
    productsChangedTimer = global.setTimeout(function () {
      productsChangedTimer = null;
      render();
      refreshDiscover();
    }, 200);
  }

  function renderIfOpen() {
    var dlg = el('ui-dlg-products');
    if (dlg && dlg.open) {
      render();
    }
  }

  global.BotyardViews = global.BotyardViews || {};
  global.BotyardViews.products = {
    open: open,
    render: render,
    renderIfOpen: renderIfOpen,
    refreshDiscover: refreshDiscover,
    onRowClick: onRowClick,
    onPendingCheck: onPendingCheck,
    edit: edit,
    cancelEdit: cancelEdit,
    saveEditor: saveEditor,
    addPending: addPending,
    addDirs: addDirs,
    scan: scan,
    deleteRecord: deleteRecord,
    openJson: openJson,
    onProductsChanged: onProductsChanged
  };
}(window));
