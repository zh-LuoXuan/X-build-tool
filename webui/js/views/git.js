/* ==========================================================================
   build-gui Git 五对话框视图（webui/js/views/git.js）
   --------------------------------------------------------------------------
   职责（契约 3.8；对应旧 Tk git_ui.py）：
     - 分支切换：GET /api/git/branches + POST /api/git/switch；脏工作区先以
       409 dirty 询问，展示全部改动文件后由用户显式确认才带 stash_confirm:true
       重发；受保护文件 products/common/app/src/control.c 触发 409
       protected_dirty_file 时只展示后端提示与清单，不提供继续/不重试/不自动处理；
     - 获取：POST /api/git/fetch（后台任务，结果由 SSE git_done 通知）；
     - 拉取：GET /api/git/status 展示当前/上游 + POST /api/git/pull 三策略
       （仅快进 ff / 合并 merge / 变基 rebase）；
     - 提交：GET /api/git/status + POST /api/git/commit，文件勾选/提交信息；
       文案明确「仅提交勾选文件」，不提供 reset/stash/clean/checkout 入口；
     - 历史：GET /api/git/log 只读输出/刷新/复制；
     - 工作树管理：GET /api/git/worktrees 列表 + create/remove(force 二次确认)/
       prune/repair/register。
   预览模式：使用 mock 场景数据渲染，动作给占位提示；不访问后端。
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

  function gt() {
    var st = stateApi.get();
    if (!st.git || typeof st.git !== 'object') {
      st.git = {};
    }
    var g = st.git;
    if (!g.branchSelection || typeof g.branchSelection !== 'object') {
      g.branchSelection = { name: '', kind: '' };
    }
    if (!g.status || typeof g.status !== 'object') {
      g.status = { branch: '', commit: '', upstream: '', dirty: false, entries: [] };
    }
    if (!Array.isArray(g.commitFiles)) {
      g.commitFiles = [];
    }
    if (!g.commitChecked || typeof g.commitChecked !== 'object') {
      g.commitChecked = {};
    }
    if (!Array.isArray(g.worktrees)) {
      g.worktrees = [];
    }
    if (!Array.isArray(g.locals)) {
      g.locals = [];
    }
    if (!Array.isArray(g.remotes)) {
      g.remotes = [];
    }
    if (!g.statuses || typeof g.statuses !== 'object') {
      g.statuses = { branch: '', pull: '', commit: '', history: '', worktree: '', create: '' };
    }
    if (typeof g.logText !== 'string') {
      g.logText = '';
    }
    if (typeof g.logLimit !== 'number' || !g.logLimit) {
      g.logLimit = 300;
    }
    return g;
  }

  function currentProductId() {
    return stateApi.get().selectedProductId || '';
  }

  function requireProduct() {
    var productId = currentProductId();
    if (!productId) {
      UI.toast('info', t('git.noProduct'));
      return '';
    }
    return productId;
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

  function basename(path) {
    var parts = String(path || '').split(/[\\/]/);
    return parts[parts.length - 1] || String(path || '');
  }

  function entriesText(entries) {
    return (entries || []).map(function (item) {
      return String(item.status || '') + ' ' + String(item.path || '');
    }).join('\n');
  }

  /* 后台 git 任务（fetch/pull/commit）完成通知（由 app.js 的 SSE git_done 调用） */
  function onGitDone(payload) {
    var g = gt();
    var data = payload || {};
    var task = g.busyTask || null;
    var matched = false;
    if (task) {
      if (data.task_id && task.task_id === data.task_id) {
        matched = true;
      } else if (!data.task_id && task.product === data.product) {
        matched = true;
      } else if (data.product === task.product) {
        matched = true;
      }
    }
    var kind = matched && task ? task.kind : '';
    if (!kind) {
      /* 无法匹配任务时按标题推断 */
      var title = String(data.title || '');
      if (title.indexOf(t('git.pull.title')) === 0) {
        kind = 'pull';
      } else if (title.indexOf(t('git.commit.title')) === 0) {
        kind = 'commit';
      } else {
        kind = 'fetch';
      }
    }
    if (matched) {
      g.busyTask = null;
    }
    var rc = Number(data.rc);
    if (!isFinite(rc)) {
      rc = 0;
    }
    var errorText = data.error ? String(data.error) : '';
    if (kind === 'pull') {
      g.dialogBusy = false;
      if (rc === 0) {
        g.statuses.pull = t('git.pull.done');
        UI.toast('success', g.statuses.pull);
        UI.closeDialog('ui-dlg-git-pull');
        renderPull();
      } else {
        g.statuses.pull = t('git.pull.failed');
        renderPull();
        showError({ status: 0, code: 'git_error', message: errorText || t('git.pull.failed') });
      }
      if (rc === 0 && app().refreshBootstrap) {
        app().refreshBootstrap({ preserveSelection: true, reason: 'git' }).catch(function () {});
      }
      return;
    }
    if (kind === 'commit') {
      g.dialogBusy = false;
      if (rc === 0) {
        g.statuses.commit = t('git.commit.done');
        UI.toast('success', g.statuses.commit);
        UI.closeDialog('ui-dlg-git-commit');
        renderCommit();
      } else {
        g.statuses.commit = t('git.commit.failed');
        renderCommit();
        showError({ status: 0, code: 'git_error', message: errorText || t('git.commit.failed') });
      }
      if (rc === 0 && app().refreshBootstrap) {
        app().refreshBootstrap({ preserveSelection: true, reason: 'git' }).catch(function () {});
      }
      return;
    }
    /* fetch */
    if (rc === 0) {
      UI.toast('success', t('git.fetch.done'));
      if (app().refreshBootstrap) {
        app().refreshBootstrap({ preserveSelection: true, reason: 'git' }).catch(function () {});
      }
    } else {
      showError({ status: 0, code: 'git_error', message: errorText || t('git.fetch.failed') });
    }
  }

  /* ======================================================================
     分支切换
     ====================================================================== */
  function openBranch() {
    var productId = requireProduct();
    if (!productId) {
      return;
    }
    var g = gt();
    g.productId = productId;
    g.branchSelection = { name: '', kind: '' };
    g.statuses.branch = '';
    UI.openDialog('ui-dlg-git-branch');
    renderBranch();
    if (isMock()) {
      return;
    }
    loadBranches();
  }

  function loadBranches() {
    var g = gt();
    if (isMock()) {
      renderBranch();
      return Promise.resolve(null);
    }
    var productId = g.productId || requireProduct();
    if (!productId) {
      return Promise.resolve(null);
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return Promise.resolve(null);
    }
    return api().call('git.branches', { product: productId }).then(function (res) {
      if (g.productId !== productId) {
        return null;
      }
      g.currentBranch = res && res.current ? String(res.current) : '';
      g.locals = Array.isArray(res && res.locals) ? res.locals.slice() : [];
      g.remotes = Array.isArray(res && res.remotes) ? res.remotes.slice() : [];
      g.statuses.branch = '';
      renderBranch();
      renderWorktreeBaseSelect();
      return res;
    }, function (err) {
      g.statuses.branch = err && err.message ? err.message : t('git.branch.loadFailed');
      renderBranch();
      if (!(err && err.code === 'not_a_repo')) {
        showError(err, 'git.branch.loadFailed');
      } else {
        showError(err, 'git.branch.loadFailed');
      }
      return null;
    });
  }

  function branchRows() {
    var g = gt();
    if (isMock()) {
      return Array.isArray(g.branches) ? g.branches.map(function (item) {
        return { name: item.branch || item.name || '', kind: item.kind === 'remote' || item.kind === '远端' ? 'remote' : 'local' };
      }) : [];
    }
    var rows = [];
    (g.locals || []).forEach(function (name) {
      rows.push({ name: name, kind: 'local' });
    });
    (g.remotes || []).forEach(function (name) {
      rows.push({ name: name, kind: 'remote' });
    });
    return rows;
  }

  function renderBranch() {
    var g = gt();
    var current = isMock() ? (g.currentBranch || '') : (g.currentBranch || '');
    qsa('[data-bind="git.branch.current.name"]').forEach(function (node) {
      node.textContent = current || '—';
    });
    var body = el('ui-git-branch-body');
    var rows = branchRows();
    if (body) {
      body.textContent = '';
      rows.forEach(function (row) {
        var tr = document.createElement('tr');
        tr.setAttribute('data-action', 'git.branch.row.select');
        tr.setAttribute('data-branch', row.name);
        tr.setAttribute('data-kind', row.kind);
        tr.className = 'is-selectable';
        if (g.branchSelection && g.branchSelection.name === row.name &&
          g.branchSelection.kind === row.kind) {
          tr.classList.add('is-selected');
          tr.setAttribute('aria-selected', 'true');
        } else {
          tr.setAttribute('aria-selected', 'false');
        }
        var tdName = document.createElement('td');
        tdName.setAttribute('data-column', 'branch');
        var isCurrent = row.kind === 'local' && row.name === current;
        tdName.textContent = row.name + (isCurrent ? '  ' + t('git.branch.currentTag') : '');
        tr.appendChild(tdName);
        var tdKind = document.createElement('td');
        tdKind.setAttribute('data-column', 'kind');
        tdKind.textContent = t(row.kind === 'remote' ? 'git.branch.kindRemote' : 'git.branch.kindLocal');
        tr.appendChild(tdKind);
        body.appendChild(tr);
      });
      if (!rows.length) {
        var trEmpty = document.createElement('tr');
        var tdEmpty = document.createElement('td');
        tdEmpty.setAttribute('colspan', '2');
        tdEmpty.className = 'ui-muted';
        tdEmpty.textContent = t('git.branch.empty');
        trEmpty.appendChild(tdEmpty);
        body.appendChild(trEmpty);
      }
    }
    var status = el('ui-git-branch-status');
    if (status) {
      var sel = g.branchSelection && g.branchSelection.name
        ? tf('git.branch.selected', { branch: g.branchSelection.name }) : '';
      status.textContent = [g.statuses.branch, sel].filter(function (item) { return !!item; }).join(t('common.listSep'));
    }
    var blocked = !!stateApi.get().sessionLost || !!stateApi.get().tokenMissing || !!g.dialogBusy;
    qsa('[data-action="git.branch.refresh"], [data-action="git.branch.switch"]').forEach(function (btn) {
      btn.disabled = blocked;
    });
  }

  function selectBranch(ctx) {
    var g = gt();
    var element = ctx && ctx.element;
    if (!element) {
      return;
    }
    g.branchSelection = {
      name: element.getAttribute('data-branch') || '',
      kind: element.getAttribute('data-kind') || 'local'
    };
    renderBranch();
  }

  function doSwitch(stashConfirm) {
    var g = gt();
    if (isMock()) {
      placeholder();
      return;
    }
    if (g.dialogBusy) {
      return;
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    var sel = g.branchSelection || {};
    if (!sel.name) {
      UI.toast('info', t('git.branch.pick'));
      g.statuses.branch = t('git.branch.pick');
      renderBranch();
      return;
    }
    var productId = g.productId || requireProduct();
    if (!productId) {
      return;
    }
    g.dialogBusy = true;
    g.statuses.branch = t('git.branch.switching');
    renderBranch();
    api().call('git.switch', {
      product: productId,
      branch: sel.name,
      remote: sel.kind === 'remote',
      stash_confirm: !!stashConfirm
    }).then(function (res) {
      g.dialogBusy = false;
      var message = tf('git.branch.switched', { branch: sel.name });
      if (res && res.stashed) {
        message = tf('git.branch.switchedStashed', { branch: sel.name });
      }
      g.statuses.branch = message;
      UI.toast('success', message);
      if (app().localLog) {
        app().localLog(message, 'ok');
      }
      renderBranch();
      UI.closeDialog('ui-dlg-git-branch');
      if (app().refreshBootstrap) {
        app().refreshBootstrap({ preserveSelection: true, reason: 'git' }).catch(function () {});
      }
    }, function (err) {
      g.dialogBusy = false;
      var code = err && err.code ? err.code : '';
      if (code === 'dirty' && !stashConfirm) {
        var entries = err && err.details && Array.isArray(err.details.entries) ? err.details.entries : [];
        var message = tf('git.branch.dirtyConfirmReal', { files: entriesText(entries) });
        app().confirm(t('git.branch.dirtyTitle'), message).then(function (ok) {
          if (ok) {
            doSwitch(true);
          } else {
            g.statuses.branch = t('git.branch.switchCancelled');
            renderBranch();
          }
        });
        return;
      }
      if (code === 'protected_dirty_file') {
        /* 红线：受保护文件有未提交改动，只展示后端提示与清单，不重试、不自动处理 */
        var entries2 = err && err.details && Array.isArray(err.details.entries) ? err.details.entries : [];
        var text = (err && err.message ? String(err.message) : t('git.branch.protected')) +
          (entries2.length ? '\n\n' + entriesText(entries2) : '');
        g.statuses.branch = err && err.message ? String(err.message) : t('git.branch.protected');
        renderBranch();
        if (app().alert) {
          app().alert(t('git.branch.protectedTitle'), text);
        } else {
          UI.toast('error', g.statuses.branch, { timeout: 0 });
        }
        if (app().localLog) {
          app().localLog(text, 'err');
        }
        return;
      }
      if (code === 'already_on_branch') {
        g.statuses.branch = err.message || t('git.branch.already');
        UI.toast('info', g.statuses.branch);
        renderBranch();
        return;
      }
      if (code === 'stash_failed' || code === 'switch_failed' || code === 'git_busy' || code === 'not_a_repo') {
        g.statuses.branch = err.message || t('git.branch.switchFailed');
        renderBranch();
        showError(err, 'git.branch.switchFailed');
        return;
      }
      g.statuses.branch = err && err.message ? err.message : t('git.branch.switchFailed');
      renderBranch();
      showError(err, 'git.branch.switchFailed');
    });
  }

  function switchBranch() {
    var g = gt();
    if (isMock()) {
      placeholder();
      return;
    }
    var sel = g.branchSelection || {};
    if (sel.name && sel.kind === 'local' && sel.name === g.currentBranch) {
      g.statuses.branch = t('git.branch.already');
      UI.toast('info', g.statuses.branch);
      renderBranch();
      return;
    }
    doSwitch(false);
  }

  /* ======================================================================
     获取 fetch
     ====================================================================== */
  function fetchProduct() {
    if (isMock()) {
      placeholder();
      return;
    }
    var productId = requireProduct();
    if (!productId) {
      return;
    }
    var g = gt();
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    api().call('git.fetch', { product: productId }).then(function (res) {
      g.busyTask = {
        kind: 'fetch',
        product: productId,
        task_id: res && res.task_id ? res.task_id : '',
        title: res && res.title ? res.title : ''
      };
      UI.toast('info', t('git.fetch.started'));
    }, function (err) {
      if (err && err.code === 'git_busy') {
        UI.toast('warn', t('git.busy'));
        return;
      }
      showError(err, 'git.fetch.failed');
    });
  }

  /* ======================================================================
     拉取 pull
     ====================================================================== */
  function openPull() {
    var productId = requireProduct();
    if (!productId) {
      return;
    }
    var g = gt();
    g.productId = productId;
    g.statuses.pull = '';
    UI.openDialog('ui-dlg-git-pull');
    renderPull();
    if (isMock()) {
      return;
    }
    loadStatus({ silent: true });
  }

  function loadStatus(opts) {
    var options = opts || {};
    var g = gt();
    if (isMock()) {
      return Promise.resolve(null);
    }
    var productId = g.productId || requireProduct();
    if (!productId) {
      return Promise.resolve(null);
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return Promise.resolve(null);
    }
    return api().call('git.status', { product: productId }).then(function (res) {
      if (g.productId !== productId) {
        return null;
      }
      g.status = {
        branch: res && res.branch ? String(res.branch) : '',
        commit: res && res.commit ? String(res.commit) : '',
        upstream: res && res.upstream ? String(res.upstream) : '',
        dirty: !!(res && res.dirty),
        entries: Array.isArray(res && res.entries) ? res.entries.slice() : []
      };
      g.currentBranch = g.status.branch || g.currentBranch;
      if (!options.keepCommitChecked) {
        g.commitFiles = g.status.entries.map(function (item) {
          return { status: item.status || '', path: item.path || '' };
        });
        g.commitChecked = {};
        g.commitFiles.forEach(function (item) {
          g.commitChecked[item.path] = true;
        });
      }
      renderPull();
      renderCommit();
      return res;
    }, function (err) {
      if (options.silent && err && err.code === 'not_a_repo') {
        g.statuses.pull = err.message || t('git.notRepo');
        renderPull();
        return null;
      }
      showError(err, 'git.status.failed');
      return null;
    });
  }

  function renderPull() {
    var g = gt();
    var current;
    var upstream;
    if (isMock()) {
      current = (g.pull && g.pull.current) || g.currentBranch || '—';
      upstream = (g.pull && g.pull.upstream) || '—';
    } else {
      current = g.status.branch || g.currentBranch || '—';
      upstream = g.status.upstream || t('git.pull.noUpstream');
    }
    setText(el('ui-git-pull-current'), current);
    setText(el('ui-git-pull-upstream'), upstream);
    var status = el('ui-git-pull-status');
    if (status) {
      var parts = [];
      if (g.statuses.pull) {
        parts.push(g.statuses.pull);
      }
      if (!isMock() && g.status.dirty) {
        parts.push(t('git.pull.dirtyHintReal'));
      }
      status.textContent = parts.join(t('common.listSep'));
    }
    var blocked = !!stateApi.get().sessionLost || !!stateApi.get().tokenMissing || !!g.dialogBusy;
    qsa('[data-action="git.pull.run"]').forEach(function (btn) {
      btn.disabled = blocked;
    });
  }

  function runPull() {
    if (isMock()) {
      placeholder();
      return;
    }
    var g = gt();
    if (g.dialogBusy) {
      return;
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    var productId = g.productId || requireProduct();
    if (!productId) {
      return;
    }
    var checked = document.querySelector('input[name="ui-git-pull-strategy"]:checked');
    var raw = checked ? String(checked.value || 'ff') : 'ff';
    var mode = raw === 'ff-only' ? 'ff' : raw;
    if (['ff', 'merge', 'rebase'].indexOf(mode) < 0) {
      mode = 'ff';
    }
    g.dialogBusy = true;
    g.statuses.pull = t('git.pull.running');
    renderPull();
    api().call('git.pull', { product: productId, mode: mode }).then(function (res) {
      g.busyTask = {
        kind: 'pull',
        product: productId,
        task_id: res && res.task_id ? res.task_id : '',
        title: res && res.title ? res.title : ''
      };
      renderPull();
    }, function (err) {
      g.dialogBusy = false;
      if (err && err.code === 'dirty') {
        g.statuses.pull = err.message || t('git.pull.dirtyHintReal');
        UI.toast('warn', g.statuses.pull);
        renderPull();
        return;
      }
      if (err && err.code === 'git_busy') {
        g.statuses.pull = t('git.busy');
        UI.toast('warn', g.statuses.pull);
        renderPull();
        return;
      }
      g.statuses.pull = err && err.message ? err.message : t('git.pull.failed');
      renderPull();
      showError(err, 'git.pull.failed');
    });
  }

  /* ======================================================================
     提交 commit
     ====================================================================== */
  function openCommit() {
    var productId = requireProduct();
    if (!productId) {
      return;
    }
    var g = gt();
    g.productId = productId;
    g.statuses.commit = '';
    if (!isMock()) {
      g.commitFiles = [];
      g.commitChecked = {};
    }
    var textarea = el('ui-git-commit-message');
    if (textarea) {
      textarea.value = '';
    }
    UI.openDialog('ui-dlg-git-commit');
    renderCommit();
    if (isMock()) {
      return;
    }
    loadStatus({ silent: true });
  }

  function commitRows() {
    var g = gt();
    if (isMock()) {
      return (g.commitFiles || []).map(function (item) {
        return { path: item.path || item.file || '', status: item.status || '' };
      });
    }
    return (g.commitFiles || []).map(function (item) {
      return { path: item.path || '', status: item.status || '' };
    });
  }

  function renderCommit() {
    var g = gt();
    var body = el('ui-git-commit-body');
    var rows = commitRows();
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
        checkbox.setAttribute('data-role', 'git-commit-check');
        checkbox.setAttribute('data-bind', 'git.commit.check');
        checkbox.setAttribute('data-path', row.path);
        checkbox.checked = g.commitChecked[row.path] !== false;
        tdSelect.appendChild(checkbox);
        tr.appendChild(tdSelect);
        tr.appendChild(makeTd('path', row.path));
        tr.appendChild(makeTd('status', row.status));
        body.appendChild(tr);
      });
      if (!rows.length) {
        var trEmpty = document.createElement('tr');
        var tdEmpty = document.createElement('td');
        tdEmpty.setAttribute('colspan', '3');
        tdEmpty.className = 'ui-muted';
        tdEmpty.textContent = t('git.commit.noChanges');
        trEmpty.appendChild(tdEmpty);
        body.appendChild(trEmpty);
      }
    }
    var info = el('ui-git-commit-info');
    if (info) {
      var branch = isMock() ? (g.currentBranch || '—') : (g.status.branch || g.currentBranch || '—');
      var checkedCount = rows.filter(function (row) {
        return g.commitChecked[row.path] !== false;
      }).length;
      info.textContent = tf('git.commit.info', {
        branch: branch,
        count: rows.length,
        checked: checkedCount
      });
    }
    var status = el('ui-git-commit-status');
    if (status) {
      setText(status, g.statuses.commit || '');
    }
    var blocked = !!stateApi.get().sessionLost || !!stateApi.get().tokenMissing || !!g.dialogBusy;
    qsa('[data-action="git.commit.run"]').forEach(function (btn) {
      btn.disabled = blocked;
    });
  }

  function makeTd(col, text) {
    var td = document.createElement('td');
    td.setAttribute('data-column', col);
    td.textContent = text == null || text === '' ? '—' : String(text);
    return td;
  }

  function toggleCommitChecks(checked) {
    var g = gt();
    commitRows().forEach(function (row) {
      g.commitChecked[row.path] = !!checked;
    });
    renderCommit();
  }

  function onCommitCheckChange(target) {
    if (!target) {
      return;
    }
    var g = gt();
    var path = target.getAttribute('data-path') || '';
    g.commitChecked[path] = !!target.checked;
    renderCommit();
  }

  function runCommit() {
    if (isMock()) {
      placeholder();
      return;
    }
    var g = gt();
    if (g.dialogBusy) {
      return;
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    var rows = commitRows();
    var files = rows.filter(function (row) {
      return g.commitChecked[row.path] !== false;
    }).map(function (row) { return row.path; });
    var textarea = el('ui-git-commit-message');
    var message = textarea ? String(textarea.value || '').trim() : '';
    if (!files.length) {
      UI.toast('info', t('git.commit.needFiles'));
      g.statuses.commit = t('git.commit.needFiles');
      renderCommit();
      return;
    }
    if (!message) {
      UI.toast('info', t('git.commit.needMessage'));
      g.statuses.commit = t('git.commit.needMessage');
      renderCommit();
      return;
    }
    var productId = g.productId || requireProduct();
    if (!productId) {
      return;
    }
    g.dialogBusy = true;
    g.statuses.commit = t('git.commit.running');
    renderCommit();
    api().call('git.commit', {
      product: productId,
      files: files,
      message: message
    }).then(function (res) {
      g.busyTask = {
        kind: 'commit',
        product: productId,
        task_id: res && res.task_id ? res.task_id : '',
        title: res && res.title ? res.title : ''
      };
      renderCommit();
    }, function (err) {
      g.dialogBusy = false;
      if (err && err.code === 'git_busy') {
        g.statuses.commit = t('git.busy');
        UI.toast('warn', g.statuses.commit);
        renderCommit();
        return;
      }
      g.statuses.commit = err && err.message ? err.message : t('git.commit.failed');
      renderCommit();
      showError(err, 'git.commit.failed');
    });
  }

  /* ======================================================================
     历史 history
     ====================================================================== */
  function openHistory() {
    var productId = requireProduct();
    if (!productId) {
      return;
    }
    var g = gt();
    g.productId = productId;
    g.statuses.history = '';
    UI.openDialog('ui-dlg-git-history');
    if (isMock()) {
      renderHistory();
      return;
    }
    g.logText = '';
    renderHistory();
    loadLog();
  }

  function loadLog() {
    var g = gt();
    if (isMock()) {
      renderHistory();
      return Promise.resolve(null);
    }
    var productId = g.productId || requireProduct();
    if (!productId) {
      return Promise.resolve(null);
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return Promise.resolve(null);
    }
    return api().call('git.log', { product: productId, limit: g.logLimit || 300 }).then(function (res) {
      g.logText = res && res.text != null ? String(res.text) : '';
      g.logLines = res && typeof res.lines === 'number' ? res.lines : g.logText.split('\n').length;
      g.statuses.history = '';
      renderHistory();
      return res;
    }, function (err) {
      g.logText = err && err.message ? String(err.message) : t('git.history.failed');
      g.logLines = 0;
      g.statuses.history = t('git.history.failed');
      renderHistory();
      showError(err, 'git.history.failed');
      return null;
    });
  }

  function renderHistory() {
    var g = gt();
    var output = el('ui-git-history-output');
    var text = isMock() ? String(g.history || '') : String(g.logText || '');
    if (output) {
      output.textContent = text || t('git.history.empty');
    }
    var status = el('ui-git-history-status');
    if (status) {
      var lines = isMock() ? text.split('\n').length : (g.logLines || 0);
      status.textContent = g.statuses.history || tf('git.history.lines', { count: lines });
    }
    qsa('[data-action="git.history.refresh"], [data-action="git.history.copy"]').forEach(function (btn) {
      btn.disabled = !!stateApi.get().sessionLost || !!stateApi.get().tokenMissing;
    });
  }

  function copyHistory() {
    var g = gt();
    var text = isMock() ? String(g.history || '') : String(g.logText || '');
    if (!text) {
      UI.toast('info', t('git.history.empty'));
      return;
    }
    UI.copyText(text).then(function (ok) {
      if (ok) {
        g.statuses.history = t('common.phase1.copied');
        UI.toast('success', t('git.history.copied'));
      } else {
        UI.toast('error', t('common.copyFailed'));
      }
      renderHistory();
    });
  }

  /* ======================================================================
     工作树管理
     ====================================================================== */
  function openWorktree() {
    var productId = requireProduct();
    if (!productId) {
      return;
    }
    var g = gt();
    g.productId = productId;
    g.worktreeSelection = '';
    g.statuses.worktree = '';
    g.statuses.create = '';
    UI.openDialog('ui-dlg-git-worktree');
    showCreateForm(false);
    if (isMock()) {
      renderWorktree();
      return;
    }
    g.worktrees = [];
    g.registeredRoots = [];
    renderWorktree();
    loadWorktrees();
    loadBranches();
  }

  function loadWorktrees() {
    var g = gt();
    if (isMock()) {
      renderWorktree();
      return Promise.resolve(null);
    }
    var productId = g.productId || requireProduct();
    if (!productId) {
      return Promise.resolve(null);
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return Promise.resolve(null);
    }
    return api().call('git.worktrees', { product: productId }).then(function (res) {
      if (g.productId !== productId) {
        return null;
      }
      g.worktrees = Array.isArray(res && res.worktrees) ? res.worktrees.slice() : [];
      g.registeredRoots = Array.isArray(res && res.registered_roots)
        ? res.registered_roots.slice() : [];
      renderWorktree();
      return res;
    }, function (err) {
      g.statuses.worktree = err && err.message ? err.message : t('git.worktree.loadFailed');
      renderWorktree();
      showError(err, 'git.worktree.loadFailed');
      return null;
    });
  }

  function worktreeRows() {
    var g = gt();
    if (isMock()) {
      return (g.worktrees || []).map(function (item) {
        return {
          path: item.path || '',
          branch: item.branch || '',
          head: item.head || '',
          state: item.state || '',
          registered: item.registered || '',
          isMock: true
        };
      });
    }
    var product = productById(g.productId);
    var root = product && product.root ? String(product.root) : '';
    return (g.worktrees || []).map(function (item) {
      var path = String(item.path || '');
      var notes = [];
      if (item.is_main || (root && path === root)) {
        notes.push(t('git.worktree.noteMain'));
      }
      if (!item.is_dir) {
        notes.push(t('git.worktree.noteBroken'));
      }
      if (item.prunable) {
        notes.push(t('git.worktree.notePrunable'));
      }
      var registered = item.registered !== undefined
        ? !!item.registered
        : (g.registeredRoots || []).indexOf(path) >= 0;
      notes.push(t(registered ? 'git.worktree.registered' : 'git.worktree.unregistered'));
      return {
        path: path,
        branch: item.branch_label || item.branch || '',
        head: item.head || '',
        state: notes.join(t('common.listSep')),
        registered: registered ? t('git.worktree.registered') : t('git.worktree.unregistered'),
        is_main: !!(item.is_main || (root && path === root)),
        is_dir: item.is_dir !== undefined ? !!item.is_dir : true
      };
    });
  }

  function renderWorktree() {
    var g = gt();
    var body = el('ui-git-worktree-body');
    var rows = worktreeRows();
    if (body) {
      body.textContent = '';
      rows.forEach(function (row) {
        var tr = document.createElement('tr');
        tr.setAttribute('data-action', 'git.worktree.row.select');
        tr.setAttribute('data-path', row.path);
        tr.className = 'is-selectable';
        if (g.worktreeSelection === row.path) {
          tr.classList.add('is-selected');
          tr.setAttribute('aria-selected', 'true');
        } else {
          tr.setAttribute('aria-selected', 'false');
        }
        tr.appendChild(makeTd('path', row.path));
        tr.appendChild(makeTd('branch', row.branch));
        tr.appendChild(makeTd('head', row.head));
        tr.appendChild(makeTd('state', row.state));
        tr.appendChild(makeTd('registered', row.registered));
        body.appendChild(tr);
      });
      if (!rows.length) {
        var trEmpty = document.createElement('tr');
        var tdEmpty = document.createElement('td');
        tdEmpty.setAttribute('colspan', '5');
        tdEmpty.className = 'ui-muted';
        tdEmpty.textContent = t('git.worktree.empty');
        trEmpty.appendChild(tdEmpty);
        body.appendChild(trEmpty);
      }
    }
    var status = el('ui-git-worktree-status');
    if (status) {
      var parts = [];
      if (g.statuses.worktree) {
        parts.push(g.statuses.worktree);
      }
      if (g.worktreeSelection) {
        parts.push(tf('git.worktree.selected', { path: g.worktreeSelection }));
      }
      status.textContent = parts.join(t('common.listSep'));
    }
    var createStatus = el('ui-git-worktree-create-status');
    if (createStatus) {
      setText(createStatus, g.statuses.create || '');
    }
    var blocked = !!stateApi.get().sessionLost || !!stateApi.get().tokenMissing;
    ['git.worktree.create', 'git.worktree.remove', 'git.worktree.prune', 'git.worktree.repair',
      'git.worktree.register', 'git.worktree.refresh'].forEach(function (action) {
      qsa('[data-action="' + action + '"]').forEach(function (btn) {
        btn.disabled = blocked;
      });
    });
  }

  function selectWorktree(ctx) {
    var g = gt();
    var element = ctx && ctx.element;
    if (!element) {
      return;
    }
    g.worktreeSelection = element.getAttribute('data-path') || '';
    renderWorktree();
  }

  function renderWorktreeBaseSelect() {
    var select = el('ui-git-worktree-new-base');
    if (!select) {
      return;
    }
    var g = gt();
    var options = isMock()
      ? (g.branches || []).filter(function (item) {
        return item.kind === 'local' || item.kind === '本地';
      }).map(function (item) { return item.branch || item.name || ''; })
      : (g.locals || []);
    var previous = select.value;
    select.textContent = '';
    options.forEach(function (name) {
      var option = document.createElement('option');
      option.value = name;
      option.textContent = name;
      select.appendChild(option);
    });
    var current = isMock() ? (g.currentBranch || '') : (g.currentBranch || '');
    var chosen = previous && options.indexOf(previous) >= 0 ? previous :
      (current && options.indexOf(current) >= 0 ? current : (options[0] || ''));
    select.value = chosen;
    var pathInput = el('ui-git-worktree-new-path');
    if (pathInput && !pathInput.value && chosen) {
      var product = productById(g.productId);
      if (product && product.root) {
        var root = String(product.root).replace(/\\/g, '/');
        var idx = root.lastIndexOf('/');
        var parent = idx >= 0 ? root.slice(0, idx + 1) : '';
        var name = idx >= 0 ? root.slice(idx + 1) : root;
        pathInput.value = parent + name + '-' + chosen.replace(/\//g, '-');
      }
    }
  }

  function showCreateForm(show) {
    var form = el('ui-git-worktree-create-form');
    if (form) {
      form.hidden = !show;
    }
    if (show) {
      var g = gt();
      g.statuses.create = '';
      if (isMock()) {
        renderWorktreeBaseSelect();
        renderWorktree();
      } else if (!(g.locals || []).length) {
        loadBranches();
      } else {
        renderWorktreeBaseSelect();
      }
      var branchInput = el('ui-git-worktree-new-branch');
      if (branchInput) {
        branchInput.value = '';
      }
    }
  }

  function worktreeCreateConfirm() {
    if (isMock()) {
      placeholder();
      return;
    }
    var g = gt();
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    var baseSelect = el('ui-git-worktree-new-base');
    var branchInput = el('ui-git-worktree-new-branch');
    var pathInput = el('ui-git-worktree-new-path');
    var newBranchBox = el('ui-git-worktree-new-branch-flag');
    var registerBox = el('ui-git-worktree-new-register');
    var base = baseSelect ? String(baseSelect.value || '').trim() : (g.currentBranch || '');
    var branch = branchInput ? String(branchInput.value || '').trim() : '';
    var path = pathInput ? String(pathInput.value || '').trim() : '';
    var newBranch = newBranchBox ? !!newBranchBox.checked : true;
    var register = registerBox ? !!registerBox.checked : true;
    if (!base) {
      g.statuses.create = t('git.worktree.needBase');
      renderWorktree();
      return;
    }
    var target = branch || base;
    if (/\s/.test(target) || target.charAt(0) === '-') {
      g.statuses.create = t('git.worktree.invalidBranch');
      renderWorktree();
      return;
    }
    if (!path) {
      g.statuses.create = t('git.worktree.needPath');
      renderWorktree();
      return;
    }
    var productId = g.productId || requireProduct();
    if (!productId) {
      return;
    }
    g.statuses.create = t('git.worktree.creating');
    renderWorktree();
    api().call('git.worktrees.create', {
      product: productId,
      base: base,
      branch: target,
      path: path,
      new_branch: newBranch,
      register: register
    }).then(function (res) {
      g.statuses.create = '';
      var message = res && res.already_registered
        ? tf('git.worktree.createdRegistered', { path: path })
        : tf('git.worktree.created', { path: path });
      UI.toast('success', message);
      showCreateForm(false);
      renderWorktree();
      loadWorktrees();
      if (app().refreshBootstrap) {
        app().refreshBootstrap({ preserveSelection: true, reason: 'git' }).catch(function () {});
      }
    }, function (err) {
      g.statuses.create = err && err.message ? err.message : t('git.worktree.createFailed');
      renderWorktree();
      if (app().localLog) {
        app().localLog(g.statuses.create, 'err');
      }
    });
  }

  function selectedWorktree() {
    var g = gt();
    var path = g.worktreeSelection || '';
    if (!path) {
      return null;
    }
    var rows = worktreeRows();
    for (var i = 0; i < rows.length; i += 1) {
      if (rows[i].path === path) {
        return rows[i];
      }
    }
    return null;
  }

  function worktreeRemove() {
    if (isMock()) {
      placeholder();
      return;
    }
    var g = gt();
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    var item = selectedWorktree();
    if (!item) {
      UI.toast('info', t('git.worktree.pick'));
      return;
    }
    if (item.is_main) {
      g.statuses.worktree = t('git.worktree.mainCannotRemove');
      UI.toast('info', g.statuses.worktree);
      renderWorktree();
      return;
    }
    var productId = g.productId || requireProduct();
    if (!productId) {
      return;
    }
    app().confirm(t('git.worktree.removeTitle'), tf('git.worktree.removeConfirm', {
      path: item.path
    })).then(function (ok) {
      if (!ok) {
        return;
      }
      api().call('git.worktrees.remove', {
        product: productId,
        path: item.path,
        force: false
      }).then(function () {
        g.statuses.worktree = tf('git.worktree.removed', { path: item.path });
        UI.toast('success', g.statuses.worktree);
        g.worktreeSelection = '';
        renderWorktree();
        loadWorktrees();
        if (app().refreshBootstrap) {
          app().refreshBootstrap({ preserveSelection: true, reason: 'git' }).catch(function () {});
        }
      }, function (err) {
        if (err && (err.code === 'remove_failed' || err.code === 'git_error')) {
          app().confirm(t('git.worktree.forceTitle'), tf('git.worktree.forceConfirm', {
            error: err.message || ''
          })).then(function (forceOk) {
            if (!forceOk) {
              return;
            }
            api().call('git.worktrees.remove', {
              product: productId,
              path: item.path,
              force: true
            }).then(function () {
              g.statuses.worktree = tf('git.worktree.removed', { path: item.path });
              UI.toast('success', g.statuses.worktree);
              g.worktreeSelection = '';
              renderWorktree();
              loadWorktrees();
              if (app().refreshBootstrap) {
                app().refreshBootstrap({ preserveSelection: true, reason: 'git' }).catch(function () {});
              }
            }, function (forceErr) {
              g.statuses.worktree = forceErr && forceErr.message ? forceErr.message : t('git.worktree.removeFailed');
              renderWorktree();
              showError(forceErr, 'git.worktree.removeFailed');
            });
          });
          return;
        }
        g.statuses.worktree = err && err.message ? err.message : t('git.worktree.removeFailed');
        renderWorktree();
        showError(err, 'git.worktree.removeFailed');
      });
    });
  }

  function worktreePrune() {
    if (isMock()) {
      placeholder();
      return;
    }
    var g = gt();
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    var productId = g.productId || requireProduct();
    if (!productId) {
      return;
    }
    api().call('git.worktrees.prune', { product: productId }).then(function () {
      g.statuses.worktree = t('git.worktree.pruned');
      UI.toast('success', g.statuses.worktree);
      renderWorktree();
      loadWorktrees();
    }, function (err) {
      g.statuses.worktree = err && err.message ? err.message : t('git.worktree.pruneFailed');
      renderWorktree();
      showError(err, 'git.worktree.pruneFailed');
    });
  }

  function worktreeRepair() {
    if (isMock()) {
      placeholder();
      return;
    }
    var g = gt();
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    var item = selectedWorktree();
    if (!item) {
      UI.toast('info', t('git.worktree.pick'));
      return;
    }
    var productId = g.productId || requireProduct();
    if (!productId) {
      return;
    }
    api().call('git.worktrees.repair', { product: productId, path: item.path }).then(function () {
      g.statuses.worktree = tf('git.worktree.repaired', { path: item.path });
      UI.toast('success', g.statuses.worktree);
      renderWorktree();
      loadWorktrees();
    }, function (err) {
      g.statuses.worktree = err && err.message ? err.message : t('git.worktree.repairFailed');
      renderWorktree();
      showError(err, 'git.worktree.repairFailed');
    });
  }

  function worktreeRegister() {
    if (isMock()) {
      placeholder();
      return;
    }
    var g = gt();
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    var item = selectedWorktree();
    if (!item) {
      UI.toast('info', t('git.worktree.pick'));
      return;
    }
    var productId = g.productId || requireProduct();
    if (!productId) {
      return;
    }
    api().call('git.worktrees.register', { product: productId, path: item.path }).then(function (res) {
      if (res && res.already) {
        g.statuses.worktree = tf('git.worktree.alreadyRegistered', { path: item.path });
        UI.toast('info', g.statuses.worktree);
      } else {
        g.statuses.worktree = tf('git.worktree.registeredDone', { path: item.path });
        UI.toast('success', g.statuses.worktree);
      }
      renderWorktree();
      loadWorktrees();
      if (app().refreshBootstrap) {
        app().refreshBootstrap({ preserveSelection: true, reason: 'git' }).catch(function () {});
      }
    }, function (err) {
      g.statuses.worktree = err && err.message ? err.message : t('git.worktree.registerFailed');
      renderWorktree();
      showError(err, 'git.worktree.registerFailed');
    });
  }

  /* ======================================================================
     products_changed 后刷新已打开的模态
     ====================================================================== */
  function dialogOpen(id) {
    var node = el(id);
    return !!(node && node.open);
  }

  function onProductsChanged() {
    if (isMock()) {
      return;
    }
    if (productsChangedTimer) {
      global.clearTimeout(productsChangedTimer);
    }
    productsChangedTimer = global.setTimeout(function () {
      productsChangedTimer = null;
      var g = gt();
      if (g.dialogBusy) {
        return;
      }
      if (dialogOpen('ui-dlg-git-branch')) {
        loadBranches();
      }
      if (dialogOpen('ui-dlg-git-pull')) {
        loadStatus({ silent: true, keepCommitChecked: true });
      }
      if (dialogOpen('ui-dlg-git-commit')) {
        loadStatus({ silent: true });
      }
      if (dialogOpen('ui-dlg-git-worktree')) {
        loadWorktrees();
        loadBranches();
      }
      if (dialogOpen('ui-dlg-git-history')) {
        loadLog();
      }
    }, 180);
  }

  function render() {
    renderBranch();
    renderPull();
    renderCommit();
    renderHistory();
    renderWorktree();
  }

  global.BotyardViews = global.BotyardViews || {};
  global.BotyardViews.git = {
    render: render,
    openBranch: openBranch,
    loadBranches: loadBranches,
    selectBranch: selectBranch,
    switchBranch: switchBranch,
    fetchProduct: fetchProduct,
    openPull: openPull,
    loadStatus: loadStatus,
    runPull: runPull,
    openCommit: openCommit,
    toggleCommitChecks: toggleCommitChecks,
    onCommitCheckChange: onCommitCheckChange,
    runCommit: runCommit,
    openHistory: openHistory,
    loadLog: loadLog,
    copyHistory: copyHistory,
    openWorktree: openWorktree,
    loadWorktrees: loadWorktrees,
    selectWorktree: selectWorktree,
    showCreateForm: showCreateForm,
    worktreeCreateConfirm: worktreeCreateConfirm,
    worktreeRemove: worktreeRemove,
    worktreePrune: worktreePrune,
    worktreeRepair: worktreeRepair,
    worktreeRegister: worktreeRegister,
    onGitDone: onGitDone,
    onProductsChanged: onProductsChanged
  };
}(window));
