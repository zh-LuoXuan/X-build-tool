/* ==========================================================================
   build-gui 环境页视图（webui/js/views/env.js）
   --------------------------------------------------------------------------
   职责（Phase 2a 环境页真实交互）：
     - 工具链表格（组件/期望/实际/路径/状态）来源 GET /api/env 或 bootstrap.env，
       字段兼容契约 tool.key 与预览 mock tool.component；
     - 重新检测（GET /api/env?product=）；同步 botyard-skills（POST /api/skills/sync）；
     - 安装/修复工具链（POST /api/toolchain/install 前确认）与取消
       （POST /api/toolchain/cancel）；进度/百分比/不确定态由 progress 事件驱动；
     - 安装/同步的日志与完成事件由 app.js 的 SSE 统一处理，本文件负责
       表格与进度/提示的渲染与按钮状态。
   启动自检缺失时：不在此处自动触发下载（后端可按契约启动自检；前端展示
   缺失提示并保留一键安装按钮，避免浏览器重复触发安装）。
   ========================================================================== */
(function (global) {
  'use strict';

  var UI = global.BotyardUI;
  var stateApi = global.BotyardState;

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

  function setText(node, text) {
    if (node) {
      node.textContent = text == null ? '' : String(text);
    }
  }

  function makeCell(col, text) {
    var td = document.createElement('td');
    td.setAttribute('data-column', col);
    td.textContent = text == null || text === '' ? '—' : String(text);
    return td;
  }

  function toolComponent(tool) {
    return tool.component || tool.key || tool.name || '';
  }

  function normalizeEnv(res) {
    var src = res && typeof res === 'object' ? res : {};
    return {
      product: src.product || '',
      root: src.root || '',
      lock_path: src.lock_path || '',
      ready: !!src.ready,
      problems: Array.isArray(src.problems) ? src.problems : [],
      tools: Array.isArray(src.tools) ? src.tools : [],
      integrity: src.integrity || '',
      error: src.error || ''
    };
  }

  function installStatusText() {
    var st = stateApi.get();
    if (!st.installing) {
      return st.install.statusText || t('env.install.idle');
    }
    if (st.install.statusText) {
      return st.install.statusText;
    }
    var indeterminate = st.install.percent === null || st.install.percent === undefined ||
      !!st.install.indeterminate;
    if (indeterminate) {
      return tf('status.installIndeterminate', {
        text: st.install.text || t('status.installDownloading')
      });
    }
    var percent = Number(st.install.percent);
    if (!isFinite(percent)) {
      percent = 0;
    }
    if (st.install.text) {
      return tf('status.installRunningText', { percent: percent, text: st.install.text });
    }
    return tf('status.installRunning', { percent: percent });
  }

  function renderInstall() {
    var st = stateApi.get();
    var statusNode = el('ui-env-install-status');
    var track = el('ui-env-install-progress');
    setText(statusNode, installStatusText());
    if (!track) {
      return;
    }
    if (st.installing) {
      var indeterminate = st.install.percent === null || st.install.percent === undefined ||
        !!st.install.indeterminate;
      var percent = Number(st.install.percent);
      if (!isFinite(percent)) {
        percent = 0;
      }
      UI.setProgress(track, indeterminate ? 0 : percent, indeterminate);
    } else {
      UI.setProgress(track, 0, false);
    }
  }

  function render() {
    var st = stateApi.get();
    var env = st.env || { ready: false, tools: [] };
    var tools = Array.isArray(env.tools) ? env.tools : [];
    var body = el('ui-env-tools-body');
    if (body) {
      body.textContent = '';
      tools.forEach(function (tool) {
        var tr = document.createElement('tr');
        tr.appendChild(makeCell('component', toolComponent(tool)));
        tr.appendChild(makeCell('expected', tool.expected));
        tr.appendChild(makeCell('actual', tool.actual || '—'));
        tr.appendChild(makeCell('path', tool.path || ''));
        var tdStatus = document.createElement('td');
        tdStatus.setAttribute('data-column', 'status');
        var ok = !!tool.ok;
        var badge = document.createElement('span');
        badge.className = 'ui-badge ui-badge--' + (ok ? 'ok' : 'error');
        badge.textContent = t(ok ? 'env.status.ok' : 'env.status.missing');
        if (tool.note) {
          badge.title = String(tool.note);
        }
        tdStatus.appendChild(badge);
        tr.appendChild(tdStatus);
        body.appendChild(tr);
      });
    }
    var emptyBox = el('ui-env-tools-empty');
    var table = el('ui-env-tools-table');
    if (emptyBox) {
      emptyBox.hidden = tools.length > 0;
    }
    if (table && table.parentElement) {
      table.parentElement.hidden = tools.length === 0;
    }
    setText(el('ui-env-ready'), t(env.ready ? 'env.status.ok' : 'env.status.missing'));

    var problems = Array.isArray(env.problems) ? env.problems : [];
    var missingNote = el('ui-env-missing-note');
    if (missingNote) {
      var note = '';
      if (env.error) {
        note = String(env.error);
      } else if (problems.length) {
        note = tf('env.missing.note', { items: problems.join(t('common.listSep')) });
      } else if (env.ready && env.root) {
        note = tf('env.ready.note', { root: env.root });
      }
      missingNote.hidden = !note;
      missingNote.textContent = note;
    }
    renderInstall();
  }

  function applyEnv(res) {
    var st = stateApi.get();
    st.env = normalizeEnv(res);
    render();
    if (app().renderStatus) {
      app().renderStatus();
    }
  }

  function refresh() {
    var st = stateApi.get();
    if (isMock()) {
      api().call('env.refresh', {});
      UI.toast('info', t('common.phase1.placeholder'));
      return;
    }
    if (st.sessionLost || st.tokenMissing || st.envLoading) {
      return;
    }
    st.envLoading = true;
    if (app().updateControls) {
      app().updateControls();
    }
    api().call('env.get', { product: st.selectedProductId || null }).then(function (res) {
      st.envLoading = false;
      applyEnv(res);
      if (app().updateControls) {
        app().updateControls();
      }
    }, function (err) {
      st.envLoading = false;
      if (app().updateControls) {
        app().updateControls();
      }
      if (app().showError) {
        app().showError(err);
      }
    });
  }

  function install() {
    var st = stateApi.get();
    if (isMock()) {
      api().call('toolchain.install', {});
      UI.toast('info', t('common.phase1.placeholder'));
      return;
    }
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    if (st.installing) {
      UI.toast('info', t('env.install.busy'));
      return;
    }
    var productId = st.selectedProductId ||
      (st.products && st.products[0] ? st.products[0].id : '');
    if (!productId) {
      UI.toast('info', t('env.install.noProduct'));
      return;
    }
    app().confirm(t('env.install'), t('env.install.confirm')).then(function (ok) {
      if (!ok) {
        return;
      }
      api().call('toolchain.install', { product: productId }).then(function (res) {
        var installId = res && res.install_id ? res.install_id : '';
        if (installId && st.lastFinishedInstallId === installId) {
          /* 极快的安装（例如工具链已全部就绪）可能在响应返回前已收到 toolchain_done */
          if (app().updateControls) {
            app().updateControls();
          }
          if (app().renderStatus) {
            app().renderStatus();
          }
          return;
        }
        if (!st.installing) {
          st.installing = true;
          st.install = {
            id: installId,
            percent: 0,
            indeterminate: false,
            text: '',
            statusKey: '',
            statusText: ''
          };
        } else if (installId) {
          st.install.id = installId;
        }
        render();
        if (app().updateControls) {
          app().updateControls();
        }
        if (app().renderStatus) {
          app().renderStatus();
        }
      }, function (err) {
        if (err && err.code === 'install_busy') {
          UI.toast('info', t('env.install.busy'));
          return;
        }
        if (err && err.code === 'no_product') {
          UI.toast('info', t('env.install.noProduct'));
          return;
        }
        if (app().showError) {
          app().showError(err);
        }
      });
    });
  }

  function cancel() {
    var st = stateApi.get();
    if (isMock()) {
      api().call('toolchain.cancel', {});
      UI.toast('info', t('common.phase1.placeholder'));
      return;
    }
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    api().call('toolchain.cancel', {}).then(function (res) {
      if (res && res.requested) {
        UI.toast('info', t('env.cancel.requested'));
      } else {
        UI.toast('info', t('env.cancel.none'));
        if (app().localLog) {
          app().localLog(t('env.cancel.none'), 'info');
        }
      }
    }, function (err) {
      if (app().showError) {
        app().showError(err);
      }
    });
  }

  function syncSkills() {
    var st = stateApi.get();
    if (isMock()) {
      api().call('skills.sync', {});
      UI.toast('info', t('common.phase1.placeholder'));
      return;
    }
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    if (st.skills && st.skills.running) {
      UI.toast('info', t('env.skills.busy'));
      return;
    }
    st.skills = st.skills || { running: false, last: '' };
    st.skills.running = true;
    if (app().updateControls) {
      app().updateControls();
    }
    api().call('skills.sync', { root: null, auto: false }).then(function () {
      if (app().updateControls) {
        app().updateControls();
      }
      UI.toast('info', t('env.skills.accepted'));
    }, function (err) {
      st.skills.running = false;
      if (app().updateControls) {
        app().updateControls();
      }
      if (err && err.code === 'skills_busy') {
        UI.toast('info', t('env.skills.busy'));
        return;
      }
      if (app().showError) {
        app().showError(err);
      }
    });
  }

  function handleProgress(payload) {
    var st = stateApi.get();
    var data = payload || {};
    st.installing = true;
    st.install = st.install || { id: '', percent: 0, indeterminate: false, text: '', statusKey: '', statusText: '' };
    if (data.install_id) {
      st.install.id = data.install_id;
    }
    var percent = data.percent;
    st.install.percent = percent === null || percent === undefined ? null : Number(percent);
    st.install.indeterminate = st.install.percent === null;
    st.install.text = data.text || '';
    st.install.statusText = '';
    if (app().renderStatus) {
      app().renderStatus();
    }
    render();
    if (app().updateControls) {
      app().updateControls();
    }
  }

  global.BotyardViews = global.BotyardViews || {};
  global.BotyardViews.env = {
    render: render,
    applyEnv: applyEnv,
    refresh: refresh,
    install: install,
    cancel: cancel,
    syncSkills: syncSkills,
    handleProgress: handleProgress,
    normalizeEnv: normalizeEnv
  };
}(window));
