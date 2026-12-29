/* ==========================================================================
   build-gui 合并烧录模态视图（webui/js/views/merge.js）
   --------------------------------------------------------------------------
   职责（契约 3.11；对应旧 Tk merge_ui.py）：
     - App 产品/preset 上下文；Boot 产品与变体下拉（候选 boot 产品来自已加载
       产品清单，按 merge.find_boot_product 同款规则匹配，boot 变体取该项 entries）；
     - app 基址输入 / 重置为链接脚本值 / 警告显示；boot/app 产物路径与大小、
       合并输出路径（全部来自 POST /api/merge/plan）；
     - 合并（POST /api/merge/merge）：结果面板（路径/大小/字节数）；
     - 合并并烧录（POST /api/merge/flash）：二次确认、流式日志（SSE log）与
       busy 进度、结束事件 merge_flash_done + job_done 的结果/差异地址展示；
       失败时询问「要重试烧录吗？」（重试重新调用本端点，会重新合并）。
     - 红线：绝不主动调用真实烧录；仅实现 UI 与接口调用路径；验证时只用
       mock/不点击真实烧录。
   preview.html：使用 mock 场景数据，按钮给占位提示。
   文案一律来自 labels 键。
   ========================================================================== */
(function (global) {
  'use strict';

  var UI = global.BotyardUI;
  var stateApi = global.BotyardState;

  var planTimer = null;
  var productsTimer = null;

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

  function humanSize(size) {
    var value = Number(size);
    if (!isFinite(value) || value < 0) {
      return '';
    }
    return value.toLocaleString ? value.toLocaleString() : String(Math.round(value));
  }

  function mg() {
    var st = stateApi.get();
    if (!st.merge || typeof st.merge !== 'object') {
      st.merge = {};
    }
    var m = st.merge;
    if (!Array.isArray(m.bootProducts)) {
      m.bootProducts = [];
    }
    if (!Array.isArray(m.bootOptions)) {
      m.bootOptions = [];
    }
    if (!Array.isArray(m.warnings)) {
      m.warnings = [];
    }
    if (typeof m.bootProductId !== 'string') {
      m.bootProductId = '';
    }
    if (typeof m.bootPreset !== 'string') {
      m.bootPreset = '';
    }
    if (typeof m.appBaseInput !== 'string') {
      m.appBaseInput = m.appBase ? String(m.appBase) : '';
    }
    if (typeof m.status !== 'string') {
      m.status = '';
    }
    if (typeof m.appText !== 'string') {
      m.appText = m.app || '';
    }
    return m;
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

  function entryOf(product, preset) {
    var entries = (product && product.entries) || [];
    for (var i = 0; i < entries.length; i += 1) {
      if (entries[i].preset === preset) {
        return entries[i];
      }
    }
    return null;
  }

  function isBootProduct(product) {
    if (!product) {
      return false;
    }
    if (product.id === 'botyard-hand-boot' || product.id === 'botyard-hand3-bootloader') {
      return true;
    }
    var labels = [product.id, product.display_name, product.name, product.root]
      .join(' ').toLowerCase();
    return labels.indexOf('boot') >= 0;
  }

  function bootPresetFor(appVariant, presets) {
    if (!appVariant) {
      return null;
    }
    if (presets.indexOf(appVariant) >= 0) {
      return appVariant;
    }
    if (appVariant === 'core') {
      var candidates = ['ctrl-s2-core_h7', 'ctrl-s1-core_h7'];
      for (var i = 0; i < candidates.length; i += 1) {
        if (presets.indexOf(candidates[i]) >= 0) {
          return candidates[i];
        }
      }
    }
    return null;
  }

  function bootCandidates(appProductId, appVariant) {
    var products = stateApi.get().products || [];
    var candidates = products.filter(function (product) {
      return isBootProduct(product) && product.id !== appProductId;
    });
    return candidates.map(function (product) {
      var presets = (product.entries || []).map(function (entry) { return entry.preset; });
      return {
        id: product.id,
        name: productDisplayName(product),
        presets: presets
      };
    });
  }

  function savedMergeState(productId) {
    var st = stateApi.get();
    var all = (st.serverState && st.serverState.merge) || {};
    return all && all[productId] ? all[productId] : {};
  }

  function currentAppVariant() {
    var st = stateApi.get();
    var m = mg();
    var product = productById(m.productId);
    var entry = entryOf(product, m.preset);
    return entry ? entry.variant : '';
  }

  /* ======================================================================
     计划 / 刷新
     ====================================================================== */
  function planPayload() {
    var m = mg();
    var payload = {
      product: m.productId,
      preset: m.preset,
      boot_product: m.bootProductId || null,
      boot_preset: m.bootPreset || null,
      app_base: null
    };
    var base = String(m.appBaseInput || '').trim();
    if (base) {
      payload.app_base = base;
    }
    return payload;
  }

  function requestPlan(options) {
    var opts = options || {};
    var m = mg();
    if (isMock()) {
      render();
      return Promise.resolve(null);
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return Promise.resolve(null);
    }
    if (!m.productId || !m.preset) {
      m.status = t('build.jobs.noTarget');
      render();
      return Promise.resolve(null);
    }
    if (m.planLoading) {
      if (opts.debounce) {
        if (planTimer) {
          global.clearTimeout(planTimer);
        }
        planTimer = global.setTimeout(function () {
          planTimer = null;
          requestPlan();
        }, 260);
      }
      return m.planPromise || Promise.resolve(null);
    }
    m.planLoading = true;
    m.status = t('merge.planning');
    m.statusError = false;
    render();
    var promise = api().call('merge.plan', planPayload()).then(function (res) {
      m.planLoading = false;
      m.planPromise = null;
      m.status = '';
      m.statusError = false;
      m.plan = res && res.plan && typeof res.plan === 'object' ? res.plan : null;
      applyPlan(m.plan, res);
      render();
      return res;
    }, function (err) {
      m.planLoading = false;
      m.planPromise = null;
      var message = err && err.message ? err.message : t('merge.planFailed');
      m.status = message;
      m.statusError = true;
      m.warnings = [message];
      if (!opts.silent) {
        showError(err, 'merge.planFailed');
      }
      render();
      return null;
    });
    m.planPromise = promise;
    return promise;
  }

  function applyPlan(plan, res) {
    var m = mg();
    if (!plan) {
      return;
    }
    if (plan.boot_product_id) {
      m.bootProductId = String(plan.boot_product_id);
    }
    if (plan.boot_preset) {
      m.bootPreset = String(plan.boot_preset);
    }
    if (plan.app_base) {
      m.appBaseInput = String(plan.app_base);
    }
    m.linkerBase = plan.linker_base ? String(plan.linker_base) : '';
    m.defaultBase = m.linkerBase || m.appBaseInput;
    m.bootVersion = plan.boot_version ? String(plan.boot_version) : '';
    m.bootArtifact = formatArtifact(plan.boot_bin, plan.boot_bin_size, 'merge.missingBoot');
    m.appArtifact = formatArtifact(plan.app_bin, plan.app_bin_size, 'merge.missingApp');
    m.output = plan.merged_path ? String(plan.merged_path) : t('merge.outputPending');
    m.warnings = Array.isArray(plan.warnings) ? plan.warnings.slice() : [];
    m.planDetails = plan;
    if (res && res.saved && typeof res.saved === 'object') {
      var st = stateApi.get();
      st.serverState = st.serverState || {};
      st.serverState.merge = st.serverState.merge || {};
      st.serverState.merge[m.productId] = res.saved;
    }
    refreshBootOptions();
  }

  function formatArtifact(path, size, missingKey) {
    if (!path) {
      return t(missingKey);
    }
    var bytes = Number(size);
    if (isFinite(bytes) && bytes >= 0) {
      return String(path) + ' (' + humanSize(bytes) + ' B)';
    }
    return String(path);
  }

  function refreshBootOptions() {
    var m = mg();
    if (isMock()) {
      return;
    }
    var chosen = null;
    (m.bootProducts || []).forEach(function (item) {
      if (item.id === m.bootProductId) {
        chosen = item;
      }
    });
    if (!chosen && m.bootProductId) {
      /* 后端解析出的 boot 产品不在本地候选（例如命名不合启发式）时按产品清单补上 */
      var product = productById(m.bootProductId);
      if (product) {
        chosen = {
          id: product.id,
          name: productDisplayName(product),
          presets: (product.entries || []).map(function (entry) { return entry.preset; })
        };
        m.bootProducts.push(chosen);
      }
    }
    if (!chosen && m.bootProducts.length) {
      chosen = m.bootProducts[0];
      m.bootProductId = chosen.id;
    }
    var presets = chosen ? chosen.presets || [] : [];
    m.bootOptions = presets.map(function (preset) {
      return { value: preset, label: preset };
    });
    if (presets.indexOf(m.bootPreset) < 0) {
      var appVariant = currentAppVariant();
      var saved = savedMergeState(m.productId);
      var savedPreset = saved && saved.bootPreset;
      var next = null;
      if (savedPreset && presets.indexOf(savedPreset) >= 0) {
        next = savedPreset;
      } else {
        next = bootPresetFor(appVariant, presets);
      }
      m.bootPreset = next || presets[0] || '';
    }
  }

  /* ======================================================================
     打开对话框
     ====================================================================== */
  function open() {
    var st = stateApi.get();
    if (!st.selectedProductId || !st.selectedPreset) {
      UI.toast('info', t('build.jobs.noTarget'));
      return;
    }
    var m = mg();
    if (isMock()) {
      UI.openDialog('ui-dlg-merge');
      render();
      return;
    }
    m.productId = st.selectedProductId;
    m.preset = st.selectedPreset;
    m.plan = null;
    m.planDetails = null;
    m.warnings = [];
    m.warning = false;
    m.result = '';
    m.resultOk = null;
    m.resultPanel = false;
    m.retryable = false;
    m.busy = false;
    m.flashBusy = false;
    m.status = '';
    m.statusError = false;
    m.appBaseInput = '';
    m.linkerBase = '';
    m.defaultBase = '';
    m.bootVersion = '';
    m.bootArtifact = t('merge.missingBoot');
    m.appArtifact = t('merge.missingApp');
    m.output = t('merge.outputPending');
    var product = productById(m.productId);
    m.appText = productDisplayName(product) + ' / ' + m.preset;
    m.bootProducts = bootCandidates(m.productId, currentAppVariant());
    /* 默认 boot 产品：优先能配对 app 变体的 boot 产品，否则第一个 */
    var appVariant = currentAppVariant();
    var chosen = null;
    (m.bootProducts || []).forEach(function (item) {
      if (!chosen && bootPresetFor(appVariant, item.presets || [])) {
        chosen = item;
      }
    });
    if (!chosen) {
      chosen = m.bootProducts[0] || null;
    }
    m.bootProductId = chosen ? chosen.id : '';
    var saved = savedMergeState(m.productId);
    var presets = chosen ? chosen.presets || [] : [];
    var defaultPreset = null;
    if (saved && saved.bootPreset && presets.indexOf(saved.bootPreset) >= 0) {
      defaultPreset = saved.bootPreset;
    } else {
      defaultPreset = bootPresetFor(appVariant, presets);
    }
    m.bootPreset = defaultPreset || presets[0] || '';
    refreshBootOptions();
    UI.openDialog('ui-dlg-merge');
    render();
    requestPlan({ debounce: false });
  }

  /* ======================================================================
     合并 / 烧录
     ====================================================================== */
  function runMerge() {
    var m = mg();
    if (isMock()) {
      placeholder();
      return;
    }
    if (m.busy || m.flashBusy || m.planLoading) {
      return;
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    if (!m.bootPreset) {
      m.status = t('merge.needBoot');
      m.statusError = true;
      UI.toast('info', m.status);
      render();
      return;
    }
    m.busy = true;
    m.status = t('merge.merging');
    m.statusError = false;
    render();
    var payload = planPayload();
    payload.confirm = true;
    api().call('merge.merge', payload).then(function (res) {
      m.busy = false;
      m.plan = res && res.plan && typeof res.plan === 'object' ? res.plan : m.plan;
      if (m.plan) {
        applyPlan(m.plan, res);
      }
      var mergedPath = res && res.merged_path ? String(res.merged_path) : m.output;
      var size = Number(res && res.size);
      m.result = tf('merge.resultDone', {
        path: mergedPath,
        size: isFinite(size) ? humanSize(size) : '?'
      });
      m.resultOk = true;
      m.resultPanel = true;
      m.retryable = false;
      m.warnings = [];
      m.status = m.result;
      m.statusError = false;
      UI.toast('success', tf('merge.merged', { path: mergedPath }));
      render();
    }, function (err) {
      m.busy = false;
      var details = err && err.details && typeof err.details === 'object' ? err.details : {};
      var errors = Array.isArray(details.errors) ? details.errors : [];
      if (errors.length) {
        m.warnings = errors.slice();
      }
      m.status = err && err.message ? err.message : t('merge.mergeFailed');
      m.statusError = true;
      render();
      showError(err, 'merge.mergeFailed');
    });
  }

  function flashConfirmMessage(plan) {
    var m = mg();
    var p = plan || m.plan || {};
    var size = Number(p.app_bin_size) && Number(p.boot_bin_size)
      ? Number(p.app_bin_size) + Number(p.boot_bin_size) : 0;
    /* 合并后大小 = app 基址 - boot 基址 + app 大小（与 merge.merge_images 一致） */
    if (p.app_base_int && p.app_bin_size) {
      var baseInt = Number(p.app_base_int);
      var bootBase = 0x08000000;
      if (isFinite(baseInt) && baseInt > bootBase) {
        size = (baseInt - bootBase) + Number(p.app_bin_size);
      }
    }
    return tf('merge.flashConfirm', {
      size: size > 0 ? humanSize(size) : '?',
      bootPreset: p.boot_preset || m.bootPreset || '?',
      appName: p.app_bin ? String(p.app_bin).split(/[\\/]/).pop() : '?',
      mergedPath: p.merged_path || m.output || '?'
    });
  }

  function startFlash(skipConfirm) {
    var m = mg();
    if (isMock()) {
      placeholder();
      return;
    }
    if (m.busy || m.flashBusy || m.planLoading) {
      return;
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    if (!m.bootPreset) {
      m.status = t('merge.needBoot');
      m.statusError = true;
      UI.toast('info', m.status);
      render();
      return;
    }
    var proceed = function () {
      var payload = planPayload();
      payload.confirm = true;
      m.flashBusy = true;
      m.retryable = false;
      m.result = t('merge.flashing');
      m.resultOk = null;
      m.resultPanel = true;
      m.status = t('merge.flashing');
      m.statusError = false;
      render();
      api().call('merge.flash', payload).then(function (res) {
        m.flashJobId = res && res.job_id ? res.job_id : '';
        m.flashSize = res && res.size ? res.size : 0;
        m.status = t('merge.flashing');
        render();
      }, function (err) {
        m.flashBusy = false;
        if (err && err.code === 'busy') {
          m.status = t('git.busy');
          m.result = m.status;
          m.statusError = true;
          UI.toast('warn', m.status);
          render();
          return;
        }
        var details = err && err.details && typeof err.details === 'object' ? err.details : {};
        if (Array.isArray(details.errors) && details.errors.length) {
          m.warnings = details.errors.slice();
        }
        m.result = err && err.message ? err.message : t('merge.flashFailed');
        m.resultOk = false;
        m.status = m.result;
        m.statusError = true;
        render();
        showError(err, 'merge.flashFailed');
      });
    };
    if (skipConfirm) {
      proceed();
      return;
    }
    var ensurePlan = m.plan ? Promise.resolve(m.plan) : requestPlan().then(function (res) {
      return res && res.plan ? res.plan : m.plan;
    });
    ensurePlan.then(function (plan) {
      return app().confirm(t('merge.flashTitle'), flashConfirmMessage(plan)).then(function (ok) {
        if (ok) {
          proceed();
        }
      });
    });
  }

  function flash() {
    startFlash(false);
  }

  function retryFlash() {
    var m = mg();
    if (isMock()) {
      placeholder();
      return;
    }
    if (!m.retryable) {
      return;
    }
    if (typeof app().confirm === 'function') {
      app().confirm(t('merge.retryTitle'), t('merge.retryConfirm')).then(function (ok) {
        if (ok) {
          startFlash(true);
        }
      });
    } else {
      startFlash(true);
    }
  }

  /* ======================================================================
     事件回调（由 app.js 转发）
     ====================================================================== */
  function onFlashDone(payload) {
    var m = mg();
    var data = payload || {};
    var ok = !!data.ok;
    var message = data.message ? String(data.message) : (ok ? t('merge.flashOk') : t('merge.flashFailed'));
    m.flashBusy = false;
    m.result = message;
    m.resultOk = ok;
    m.resultPanel = true;
    m.retryable = !ok;
    m.status = message;
    m.statusError = !ok;
    m.dump = data.dump ? String(data.dump) : '';
    if (app().localLog) {
      app().localLog(message, ok ? 'ok' : 'warn');
    }
    render();
    if (ok) {
      UI.toast('success', message);
      return;
    }
    UI.toast('warn', message);
    if (typeof app().confirm === 'function') {
      app().confirm(t('merge.retryTitle'), message + '\n\n' + t('merge.retryQuestion')).then(function (again) {
        if (again) {
          startFlash(true);
        }
      });
    }
  }

  function onJobDone(payload) {
    if (!payload || payload.kind !== 'merge_flash') {
      return;
    }
    var m = mg();
    m.flashBusy = false;
    var extra = payload.extra && typeof payload.extra === 'object' ? payload.extra : {};
    if (extra.merge_flash && typeof extra.merge_flash === 'object' && !m.result) {
      var info = extra.merge_flash;
      m.result = info.message ? String(info.message) : m.result;
      m.resultOk = !!info.ok;
      m.resultPanel = true;
      m.retryable = !info.ok;
    }
    render();
  }

  /* ======================================================================
     交互回调
     ====================================================================== */
  function onBootProductChange() {
    var m = mg();
    if (isMock()) {
      placeholder();
      return;
    }
    var select = el('ui-merge-boot-product-select');
    var value = select ? String(select.value || '') : '';
    if (!value || value === m.bootProductId) {
      return;
    }
    m.bootProductId = value;
    var chosen = null;
    (m.bootProducts || []).forEach(function (item) {
      if (item.id === value) {
        chosen = item;
      }
    });
    var presets = chosen ? chosen.presets || [] : [];
    var appVariant = currentAppVariant();
    m.bootPreset = bootPresetFor(appVariant, presets) || presets[0] || '';
    refreshBootOptions();
    m.status = '';
    render();
    requestPlan({ debounce: true });
  }

  function onBootPresetChange() {
    var m = mg();
    if (isMock()) {
      placeholder();
      return;
    }
    var select = el('ui-merge-boot-select');
    var value = select ? String(select.value || '') : '';
    m.bootPreset = value;
    render();
    requestPlan({ debounce: true });
  }

  function onBaseChange() {
    var m = mg();
    if (isMock()) {
      m.appBase = String((el('ui-merge-app-base') || {}).value || '');
      render();
      return;
    }
    var input = el('ui-merge-app-base');
    m.appBaseInput = input ? String(input.value || '').trim() : '';
    requestPlan({ debounce: true });
  }

  function resetBase() {
    var m = mg();
    if (isMock()) {
      m.appBase = m.defaultBase || m.appBase || '';
      render();
      UI.toast('info', t('common.phase1.placeholder'));
      return;
    }
    var base = m.linkerBase || (m.plan && m.plan.linker_base) || m.defaultBase || '';
    if (!base) {
      m.status = t('merge.noLinkerBase');
      m.statusError = true;
      render();
      return;
    }
    m.appBaseInput = String(base);
    render();
    requestPlan({ debounce: false });
  }

  /* ======================================================================
     渲染
     ====================================================================== */
  function render() {
    var m = mg();
    var st = stateApi.get();
    setText(el('ui-merge-app'), m.appText || m.app || '—');
    var bootProductRow = el('ui-merge-boot-product-row');
    var bootProductSelect = el('ui-merge-boot-product-select');
    if (bootProductSelect) {
      bootProductSelect.textContent = '';
      (m.bootProducts || []).forEach(function (item) {
        var option = document.createElement('option');
        option.value = item.id;
        option.textContent = item.name || item.id;
        bootProductSelect.appendChild(option);
      });
      if (m.bootProductId) {
        bootProductSelect.value = m.bootProductId;
      }
      var hasBootProducts = !isMock() && (m.bootProducts || []).length > 0;
      if (bootProductRow) {
        bootProductRow.hidden = !hasBootProducts;
      }
      bootProductSelect.disabled = !!m.busy || !!m.flashBusy || !!m.planLoading;
    }
    var bootSelect = el('ui-merge-boot-select');
    if (bootSelect) {
      bootSelect.textContent = '';
      (m.bootOptions || []).forEach(function (item) {
        var option = document.createElement('option');
        option.value = item.value;
        option.textContent = item.label;
        bootSelect.appendChild(option);
      });
      var wanted = isMock() ? (m.bootPreset || '') : (m.bootPreset || '');
      if (wanted) {
        bootSelect.value = wanted;
      }
      bootSelect.disabled = !!m.busy || !!m.flashBusy || !!m.planLoading;
    }
    var baseInput = el('ui-merge-app-base');
    if (baseInput && document.activeElement !== baseInput) {
      baseInput.value = isMock() ? String(m.appBase || '') : String(m.appBaseInput || '');
    }
    if (baseInput) {
      baseInput.disabled = !!m.busy || !!m.flashBusy || !!m.planLoading;
    }
    setText(el('ui-merge-boot-artifact'), m.bootArtifact || t('merge.missingBoot'));
    setText(el('ui-merge-app-artifact'), m.appArtifact || t('merge.missingApp'));
    setText(el('ui-merge-output'), m.output || t('merge.outputPending'));
    var versionNode = el('ui-merge-boot-version');
    if (versionNode) {
      setText(versionNode, isMock()
        ? (m.bootVersion ? t('merge.bootVersion') : '')
        : (m.bootVersion ? tf('merge.bootVersionFormat', { version: m.bootVersion }) : ''));
    }
    var warningNode = el('ui-merge-warnings');
    if (warningNode) {
      var warnings = Array.isArray(m.warnings) ? m.warnings.slice() : [];
      var showWarning = isMock() ? !!m.warning : warnings.length > 0;
      warningNode.hidden = !showWarning;
      if (showWarning) {
        warningNode.textContent = isMock() ? t('merge.warning.example') : warnings.join(t('common.listSep'));
      }
    }
    var resultPanel = el('ui-merge-result-panel');
    if (resultPanel) {
      var hasResult = isMock() ? !!m.result : (m.resultPanel || !!m.result);
      resultPanel.hidden = !hasResult;
    }
    setText(el('ui-merge-result'), (isMock() ? m.result : (m.result || '')) || t('merge.result.placeholder'));
    var retryBtn = el('ui-merge-retry');
    if (retryBtn) {
      retryBtn.hidden = isMock() ? !m.result : !m.retryable;
      retryBtn.disabled = !!m.busy || !!m.flashBusy || !!m.planLoading;
    }
    var status = el('ui-merge-status');
    if (status) {
      status.textContent = m.status || '';
      status.classList.toggle('is-error', !!m.statusError);
    }
    var progress = el('ui-merge-progress');
    if (progress) {
      progress.hidden = !(m.flashBusy || m.busy);
      if (m.flashBusy || m.busy) {
        UI.setProgress(progress, 0, true);
      } else {
        UI.setProgress(progress, 0, false);
      }
    }
    var blocked = !!st.sessionLost || !!st.tokenMissing || !!m.busy || !!m.flashBusy ||
      !!m.planLoading || (!isMock() && (!m.productId || !m.preset));
    qsa('[data-action="merge.run"], [data-action="merge.flash"]').forEach(function (btn) {
      btn.disabled = blocked;
    });
    var resetBtn = el('ui-merge-reset-base');
    if (resetBtn) {
      resetBtn.disabled = blocked;
    }
  }

  function onProductsChanged() {
    if (isMock()) {
      return;
    }
    var dlg = el('ui-dlg-merge');
    if (!dlg || !dlg.open) {
      return;
    }
    if (productsTimer) {
      global.clearTimeout(productsTimer);
    }
    productsTimer = global.setTimeout(function () {
      productsTimer = null;
      var m = mg();
      if (m.busy || m.flashBusy) {
        return;
      }
      m.bootProducts = bootCandidates(m.productId, currentAppVariant());
      render();
      requestPlan({ debounce: false, silent: true });
    }, 220);
  }

  global.BotyardViews = global.BotyardViews || {};
  global.BotyardViews.merge = {
    render: render,
    open: open,
    requestPlan: requestPlan,
    runMerge: runMerge,
    flash: flash,
    retryFlash: retryFlash,
    onFlashDone: onFlashDone,
    onJobDone: onJobDone,
    onBootProductChange: onBootProductChange,
    onBootPresetChange: onBootPresetChange,
    onBaseChange: onBaseChange,
    resetBase: resetBase,
    onProductsChanged: onProductsChanged
  };
}(window));
