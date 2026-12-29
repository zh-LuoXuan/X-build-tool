/* ==========================================================================
   build-gui VS Code 页视图（webui/js/views/vscode.js）
   --------------------------------------------------------------------------
   职责（契约 3.9；对应旧 Tk ui.py:456-746）：
     - 产品下拉/刷新：GET /api/vscode/context?product=…；
     - 变体表格（档位/优化等级/自定义/还原/LTO/printf 浮点/attach/说明）：
       选项变更自动预览（POST /api/vscode/plan，同时保存 vscode_options）；
     - 预览三文件（CMakePresets.json / tasks.json / launch.json）来自 plan.files；
     - 生成到工程（确认后 POST /api/vscode/apply）、恢复备份（restore）、
       清理本工具生成项（cleanup）、复制 launch.json（launch-text）；
     - 构建页「删除变体」按钮（POST /api/vscode/delete-variant，带确认）；
     - preview.html：使用 mock 场景数据，只做本地交互 + 占位提示。
   文案一律来自 labels 键；错误统一走 app.showError。
   ========================================================================== */
(function (global) {
  'use strict';

  var UI = global.BotyardUI;
  var stateApi = global.BotyardState;

  var DEFAULT_LEVELS = ['-O0', '-O1', '-O2', '-O3', '-Og', '-Os', '-Ofast'];
  var DEFAULT_PROFILES = ['Debug', 'Release'];
  var previewTimer = null;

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

  function vs() {
    var st = stateApi.get();
    if (!st.vscode || typeof st.vscode !== 'object') {
      st.vscode = {};
    }
    var v = st.vscode;
    if (!Array.isArray(v.products)) {
      v.products = [];
    }
    if (!Array.isArray(v.variants)) {
      v.variants = [];
    }
    if (!v.preview || typeof v.preview !== 'object') {
      v.preview = { presets: '', tasks: '', launch: '' };
    }
    if (!v.counts || typeof v.counts !== 'object') {
      v.counts = { presets: 0, tasks: 0, launches: 0 };
    }
    if (!Array.isArray(v.validLevels) || !v.validLevels.length) {
      v.validLevels = DEFAULT_LEVELS.slice();
    }
    if (!Array.isArray(v.validProfiles) || !v.validProfiles.length) {
      v.validProfiles = DEFAULT_PROFILES.slice();
    }
    if (typeof v.defaultLevel !== 'string' || !v.defaultLevel) {
      v.defaultLevel = '-Og';
    }
    return v;
  }

  function productName(product) {
    return product.display_name || product.name || product.id || '';
  }

  function syncProducts() {
    var st = stateApi.get();
    var v = vs();
    if (isMock()) {
      return;
    }
    var list = (st.products || []).map(function (item) {
      return { id: item.id, name: productName(item) };
    });
    v.products = list;
    var ids = list.map(function (item) { return item.id; });
    if (!v.productId || ids.indexOf(v.productId) < 0) {
      if (st.selectedProductId && ids.indexOf(st.selectedProductId) >= 0) {
        v.productId = st.selectedProductId;
      } else {
        v.productId = ids[0] || '';
      }
    }
  }

  /* ---------------- 变体行规范化（兼容 mock 字段） ---------------- */
  function normalizeVariant(raw) {
    var item = raw || {};
    var variant = String(item.variant || '');
    var saved = item;
    if (item.saved && typeof item.saved === 'object') {
      saved = item.saved;
    }
    var profile = saved.profile || 'Debug';
    var level = saved.level || '-Og';
    var lto = saved.lto !== undefined ? !!saved.lto : false;
    var printf = saved.printf !== undefined ? !!saved.printf :
      (item.printfFloat !== undefined ? !!item.printfFloat : (item.printf_float !== undefined ? !!item.printf_float : true));
    var attach = saved.attach !== undefined ? !!saved.attach : (item.attach !== undefined ? !!item.attach : true);
    var note = item.note || '';
    if (!note && item.noteKey) {
      note = t(item.noteKey);
    }
    var warning = !!item.warning || note.indexOf('-O2') >= 0 ||
      note.indexOf('没有优化变量') >= 0 || note.indexOf('缺少') >= 0;
    return {
      variant: variant,
      basePreset: item.base_preset || item.basePreset || '',
      artifact: item.artifact || '',
      profile: String(profile),
      level: String(level),
      lto: lto,
      printf: printf,
      attach: attach,
      note: note,
      warning: warning
    };
  }

  function mapContextVariant(item, savedOptions, defaultLevel) {
    var saved = (savedOptions && savedOptions[item.variant]) || {};
    return normalizeVariant({
      variant: item.variant,
      base_preset: item.base_preset || '',
      artifact: item.artifact || '',
      note: item.note || '',
      profile: saved.profile || 'Debug',
      level: saved.level || defaultLevel || '-Og',
      lto: saved.lto === undefined ? false : saved.lto,
      printf: saved.printf === undefined ? true : saved.printf,
      attach: saved.attach === undefined ? true : saved.attach
    });
  }

  /* ---------------- 渲染 ---------------- */
  function makeCell(col, text) {
    var td = document.createElement('td');
    td.setAttribute('data-column', col);
    td.textContent = text == null || text === '' ? '—' : String(text);
    /* 列被拖窄时文本由 table 的 ellipsis 省略，title 保留完整内容供悬停查看 */
    td.title = td.textContent;
    return td;
  }

  function renderSelect(options, value, attrs) {
    var select = document.createElement('select');
    select.className = 'cell-input';
    (options || []).forEach(function (name) {
      var option = document.createElement('option');
      option.value = name;
      option.textContent = name;
      select.appendChild(option);
    });
    if ((options || []).indexOf(value) < 0 && value) {
      var extra = document.createElement('option');
      extra.value = value;
      extra.textContent = value;
      select.appendChild(extra);
    }
    select.value = value || '';
    Object.keys(attrs || {}).forEach(function (key) {
      select.setAttribute('data-' + key, String(attrs[key]));
    });
    return select;
  }

  /* ---------------- 变体表格列宽拖拽 ----------------
     第 3 批设计反馈：变体表（优化设置）列宽要能鼠标拖动调整，且默认收窄 printf 浮点列。
     实现要点：
       1) 用 <colgroup> 显式列宽 + CSS table-layout: fixed，最后一列「说明」不写死宽度
          （width:auto），自动吃掉容器剩余宽度（宽屏填满，窄屏配合 table min-width 横向滚动）；
       2) 每个表头（除最后一列）右侧放一个 7px 拖拽热区，pointerdown 后监听 document 的
          pointermove / pointerup / pointercancel：
            - 落在两个显式列之间的边界：本列增宽多少、下一列就减宽多少（显式列总宽不变）；
            - 落在「生成 attach」与「说明」之间：只改 attach 宽度，说明列自动吸收；
            - 每列有最小宽度，说明列最小 140px；table 的 min-width 随显式列宽实时更新，
              说明列始终不会被压到 140px 以下；
       3) 列宽保存在模块内 variantColState.widths（按列 key），renderVariants 每次只重绘
          tbody，列宽不会丢；即使整表重渲染，ensureVariantColumnResize 也会重新套用已保存宽度；
       4) 默认宽度优先读取 ui.config.json 的 tables.vscode_variants.columns（唯一来源），
          读取失败/非法时用内置兜底值；printf 浮点默认 96px（旧自动布局下被撑到 520px+）。 */
  var VARIANT_COLUMNS = ['variant', 'profile', 'level', 'custom', 'restore', 'lto', 'printf_float', 'attach', 'note'];
  var VARIANT_FALLBACK_WIDTHS = {
    variant: 150,
    profile: 92,
    level: 96,
    custom: 84,
    restore: 76,
    lto: 60,
    printf_float: 96,
    attach: 100,
    note: 220
  };
  var VARIANT_MIN_WIDTHS = {
    variant: 110,
    profile: 78,
    level: 80,
    custom: 82,
    restore: 72,
    lto: 56,
    printf_float: 92,
    attach: 96,
    note: 140
  };
  var variantColState = {
    table: null,
    colEls: {},
    widths: null,
    initialized: false
  };

  function clampNumber(value, min, max) {
    return Math.max(min, Math.min(max, value));
  }

  function variantColumnDefaults() {
    var out = {};
    VARIANT_COLUMNS.forEach(function (col) {
      out[col] = VARIANT_FALLBACK_WIDTHS[col];
    });
    var st = stateApi.get();
    var cfg = st && st.config && st.config.tables && st.config.tables.vscode_variants;
    var columns = cfg && Array.isArray(cfg.columns) ? cfg.columns : [];
    columns.forEach(function (item) {
      if (!item || VARIANT_COLUMNS.indexOf(item.key) < 0) {
        return;
      }
      var width = Number(item.width);
      if (isFinite(width) && width > 0) {
        /* 配置宽度同样受最小宽度约束，避免误配置出不可用列宽 */
        out[item.key] = Math.max(VARIANT_MIN_WIDTHS[item.key] || 40, Math.round(width));
      }
    });
    return out;
  }

  function applyVariantColumnWidths() {
    var state = variantColState;
    if (!state.table || !state.widths) {
      return;
    }
    var totalExplicit = 0;
    VARIANT_COLUMNS.forEach(function (col) {
      var colEl = state.colEls[col];
      if (!colEl) {
        return;
      }
      if (col === 'note') {
        /* 说明列不写死宽度：由 table width:100% 与 min-width 共同决定（吃掉剩余宽度） */
        colEl.style.width = '';
        return;
      }
      var width = state.widths[col];
      colEl.style.width = width + 'px';
      totalExplicit += width;
    });
    /* 最小宽度 = 显式列当前宽度之和 + 说明列最小宽度，保证说明列不会被压到不可用 */
    state.table.style.minWidth = (totalExplicit + (VARIANT_MIN_WIDTHS.note || 140)) + 'px';
  }

  function startVariantColumnDrag(event, col) {
    var state = variantColState;
    var table = state.table;
    if (!table || !state.widths) {
      return;
    }
    if (event.button !== undefined && event.button !== 0) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    var index = VARIANT_COLUMNS.indexOf(col);
    var nextCol = index >= 0 ? VARIANT_COLUMNS[index + 1] : '';
    if (!nextCol) {
      return;
    }
    var handle = event.currentTarget;
    if (handle && handle.classList) {
      handle.classList.add('is-active');
    }
    document.body.classList.add('is-col-resizing');
    var startX = Number(event.clientX) || 0;
    var startWidth = state.widths[col] || VARIANT_FALLBACK_WIDTHS[col] || 120;
    var nextIsAuto = nextCol === 'note';
    var startNextWidth = nextIsAuto ? 0 : (state.widths[nextCol] || VARIANT_FALLBACK_WIDTHS[nextCol] || 120);
    var minWidth = VARIANT_MIN_WIDTHS[col] || 48;
    var minNext = VARIANT_MIN_WIDTHS[nextCol] || 48;

    function onMove(moveEvent) {
      var delta = (Number(moveEvent.clientX) || 0) - startX;
      if (nextIsAuto) {
        /* 说明列自动吸收：只约束本列最小/最大宽度，min-width 更新后说明列不小于 minNext */
        state.widths[col] = clampNumber(startWidth + delta, minWidth, 600);
      } else {
        var total = startWidth + startNextWidth;
        var nextWidth = clampNumber(startWidth + delta, minWidth, total - minNext);
        state.widths[col] = nextWidth;
        state.widths[nextCol] = total - nextWidth;
      }
      applyVariantColumnWidths();
    }

    function onUp() {
      document.removeEventListener('pointermove', onMove, false);
      document.removeEventListener('pointerup', onUp, false);
      document.removeEventListener('pointercancel', onUp, false);
      document.body.classList.remove('is-col-resizing');
      if (handle && handle.classList) {
        handle.classList.remove('is-active');
      }
    }

    document.addEventListener('pointermove', onMove, false);
    document.addEventListener('pointerup', onUp, false);
    document.addEventListener('pointercancel', onUp, false);
  }

  function ensureVariantColumnResize() {
    var table = el('ui-vscode-variants-table');
    if (!table) {
      return;
    }
    var state = variantColState;
    if (state.table !== table) {
      /* 页面片段重新注入时重置 DOM 引用（列宽状态仍保留在内存中，会话内不丢） */
      state.table = table;
      state.colEls = {};
      state.initialized = false;
    }
    if (!state.widths) {
      var defaults = variantColumnDefaults();
      state.widths = {};
      VARIANT_COLUMNS.forEach(function (col) {
        if (col !== 'note') {
          state.widths[col] = defaults[col] || VARIANT_FALLBACK_WIDTHS[col];
        }
      });
    }
    if (!state.initialized) {
      var colgroup = table.querySelector('colgroup[data-role="vscode-variants-cols"]');
      if (!colgroup) {
        colgroup = document.createElement('colgroup');
        colgroup.setAttribute('data-role', 'vscode-variants-cols');
        VARIANT_COLUMNS.forEach(function (col) {
          var colEl = document.createElement('col');
          colEl.setAttribute('data-column', col);
          colgroup.appendChild(colEl);
          state.colEls[col] = colEl;
        });
        table.insertBefore(colgroup, table.firstChild);
      } else {
        qsa('col', colgroup).forEach(function (colEl) {
          state.colEls[colEl.getAttribute('data-column') || ''] = colEl;
        });
      }
      /* 为除最后一列（说明）外的表头加拖拽热区；最后一列右侧是表格边缘，不需要拖拽 */
      qsa('thead th', table).forEach(function (th) {
        var col = th.getAttribute('data-column') || '';
        if (VARIANT_COLUMNS.indexOf(col) < 0 || col === 'note') {
          return;
        }
        th.classList.add('has-col-resize');
        /* 列拖窄后表头可能 ellipsis，title 保留完整列名 */
        th.title = th.textContent.trim();
        if (th.querySelector('.ui-col-resize')) {
          return;
        }
        var handle = document.createElement('span');
        handle.className = 'ui-col-resize';
        handle.setAttribute('data-col', col);
        handle.setAttribute('aria-hidden', 'true');
        handle.title = t('table.vscode_variants.' + col);
        handle.addEventListener('pointerdown', function (event) {
          startVariantColumnDrag(event, col);
        }, false);
        th.appendChild(handle);
      });
      state.initialized = true;
    }
    applyVariantColumnWidths();
  }

  function renderVariants(v, st) {
    var body = el('ui-vscode-variants-body');
    var variants = v.variants || [];
    var blocked = !!st.sessionLost || !!st.tokenMissing || !!v.loading || !v.supported;
    if (body) {
      body.textContent = '';
      variants.forEach(function (raw) {
        var variant = normalizeVariant(raw);
        /* 写回规范化字段，后续编辑直接改同一对象 */
        Object.keys(variant).forEach(function (key) {
          raw[key] = variant[key];
        });
        var tr = document.createElement('tr');
        tr.setAttribute('data-variant', variant.variant);
        tr.appendChild(makeCell('variant', variant.variant));

        var tdProfile = document.createElement('td');
        tdProfile.setAttribute('data-column', 'profile');
        var profileSelect = renderSelect(v.validProfiles, variant.profile, {
          bind: 'vscode.variant',
          variant: variant.variant,
          field: 'profile'
        });
        profileSelect.setAttribute('aria-label', t('table.vscode_variants.profile'));
        profileSelect.disabled = blocked;
        tdProfile.appendChild(profileSelect);
        tr.appendChild(tdProfile);

        var tdLevel = document.createElement('td');
        tdLevel.setAttribute('data-column', 'level');
        var levelSelect = renderSelect(v.validLevels, variant.level, {
          bind: 'vscode.variant',
          variant: variant.variant,
          field: 'level'
        });
        levelSelect.setAttribute('aria-label', t('table.vscode_variants.level'));
        levelSelect.disabled = blocked;
        tdLevel.appendChild(levelSelect);
        tr.appendChild(tdLevel);

        var tdCustom = document.createElement('td');
        tdCustom.setAttribute('data-column', 'custom');
        var customBtn = document.createElement('button');
        customBtn.type = 'button';
        customBtn.className = 'ui-btn ui-btn--sm';
        customBtn.setAttribute('data-action', 'vscode.variant.custom');
        customBtn.setAttribute('data-variant', variant.variant);
        customBtn.textContent = t('vscode.custom');
        customBtn.title = t('vscode.customTitle');
        customBtn.disabled = blocked;
        tdCustom.appendChild(customBtn);
        tr.appendChild(tdCustom);

        var tdRestore = document.createElement('td');
        tdRestore.setAttribute('data-column', 'restore');
        var restoreBtn = document.createElement('button');
        restoreBtn.type = 'button';
        restoreBtn.className = 'ui-btn ui-btn--sm';
        restoreBtn.setAttribute('data-action', 'vscode.variant.restore');
        restoreBtn.setAttribute('data-variant', variant.variant);
        restoreBtn.textContent = t('vscode.restoreDefault');
        restoreBtn.title = t('vscode.restoreTitle');
        restoreBtn.disabled = blocked;
        tdRestore.appendChild(restoreBtn);
        tr.appendChild(tdRestore);

        [['lto', 'lto', 'lto'], ['printf_float', 'printf', 'printf_float'], ['attach', 'attach', 'attach']].forEach(function (spec) {
          var td = document.createElement('td');
          td.setAttribute('data-column', spec[2]);
          td.className = 'cell-check';
          var label = document.createElement('label');
          label.className = 'ui-check';
          var input = document.createElement('input');
          input.type = 'checkbox';
          input.className = 'ui-checkbox';
          input.checked = !!variant[spec[1]];
          input.setAttribute('data-bind', 'vscode.variant');
          input.setAttribute('data-variant', variant.variant);
          input.setAttribute('data-field', spec[1]);
          input.setAttribute('data-role', 'vscode-' + spec[2]);
          input.setAttribute('aria-label', variant.variant + ' ' + t('table.vscode_variants.' + spec[2]));
          input.disabled = blocked;
          label.appendChild(input);
          td.appendChild(label);
          tr.appendChild(td);
        });

        var tdNote = document.createElement('td');
        tdNote.setAttribute('data-column', 'note');
        tdNote.className = variant.warning ? 'variant-note variant-note--warn' : 'ui-muted';
        tdNote.textContent = variant.note || '';
        /* 说明列内容较长时由表格 ellipsis 省略，title 提供悬停完整文本 */
        tdNote.title = variant.note || '';
        tr.appendChild(tdNote);

        body.appendChild(tr);
      });
    }
    var emptyBox = el('ui-vscode-variants-empty');
    if (emptyBox) {
      emptyBox.hidden = variants.length > 0 || !!v.loading;
    }
  }

  function render() {
    var st = stateApi.get();
    var v = vs();
    syncProducts();
    var select = el('ui-vscode-product-select');
    if (select) {
      select.textContent = '';
      (v.products || []).forEach(function (product) {
        var option = document.createElement('option');
        option.value = product.id;
        option.textContent = product.name || product.id;
        select.appendChild(option);
      });
      if (v.productId) {
        select.value = v.productId;
      }
      select.disabled = !!v.loading || !!v.busy || !!st.sessionLost || !!st.tokenMissing;
    }
    renderVariants(v, st);
    /* 每次渲染都确保列宽（colgroup / 拖拽热区）已初始化并套用当前列宽，
       保证切换场景、产品或其它重渲染不会丢失用户拖过的列宽 */
    ensureVariantColumnResize();
    var hintNode = el('ui-vscode-hint');
    if (hintNode && v.hint) {
      hintNode.textContent = v.hint;
    }
    var countNode = el('ui-vscode-counts');
    if (countNode) {
      if (v.loading) {
        setText(countNode, t('vscode.loading'));
      } else if (v.planLoading) {
        setText(countNode, t('vscode.planning'));
      } else {
        setText(countNode, tf('vscode.counts', {
          presets: v.counts.presets || 0,
          tasks: v.counts.tasks || 0,
          launches: v.counts.launches || 0
        }));
      }
    }
    var preview = v.preview || {};
    setText(el('ui-vscode-preview-presets'), preview.presets || t('vscode.preview.empty'));
    setText(el('ui-vscode-preview-tasks'), preview.tasks || t('vscode.preview.empty'));
    setText(el('ui-vscode-preview-launch'), preview.launch || t('vscode.preview.empty'));

    var warningNode = el('ui-vscode-warnings');
    if (warningNode) {
      var warnings = Array.isArray(v.warnings) ? v.warnings.slice() : [];
      var risk = (v.variants || []).some(function (item) {
        return item.warning && String(item.note || '').indexOf('-O2') >= 0;
      });
      var warningText = warnings.join(t('common.listSep'));
      if (!warningText && risk) {
        warningText = t('vscode.warning.o2');
      }
      warningNode.hidden = !warningText;
      if (warningText) {
        warningNode.textContent = warningText;
      }
    }
    var statusNode = el('ui-vscode-status');
    if (statusNode) {
      setText(statusNode, v.status || '');
    }
    var blocked = !!st.sessionLost || !!st.tokenMissing || !v.productId ||
      !!v.loading || !!v.planLoading || !!v.busy;
    ['vscode.preview', 'vscode.generate', 'vscode.restore', 'vscode.cleanup', 'vscode.copy-launch'].forEach(function (action) {
      qsa('[data-action="' + action + '"]').forEach(function (btn) {
        btn.disabled = blocked;
      });
    });
  }

  /* ---------------- 上下文加载 ---------------- */
  function loadContext(productId) {
    var st = stateApi.get();
    var v = vs();
    if (isMock()) {
      if (productId) {
        v.productId = productId;
      }
      render();
      return;
    }
    if (!productId) {
      v.variants = [];
      v.contextLoaded = false;
      v.contextProduct = '';
      v.preview = { presets: '', tasks: '', launch: '' };
      v.plan = null;
      v.counts = { presets: 0, tasks: 0, launches: 0 };
      v.warnings = [];
      v.status = '';
      render();
      return;
    }
    v.productId = productId;
    v.loading = true;
    v.contextLoaded = false;
    v.error = '';
    v.status = '';
    render();
    api().call('vscode.context', { product: productId }).then(function (res) {
      if (vs().productId !== productId) {
        return; /* 过期响应：用户已切换产品 */
      }
      v.loading = false;
      v.contextLoaded = true;
      v.contextProduct = productId;
      v.supported = res.supported !== false;
      v.project = res.project || '';
      v.variantVariable = res.variant_variable || '';
      v.optVariable = res.opt_variable || '';
      v.defaultLevel = res.default_level || '-Og';
      v.validLevels = Array.isArray(res.valid_levels) && res.valid_levels.length
        ? res.valid_levels.slice() : DEFAULT_LEVELS.slice();
      v.validProfiles = Array.isArray(res.valid_profiles) && res.valid_profiles.length
        ? res.valid_profiles.slice() : DEFAULT_PROFILES.slice();
      v.hint = res.hint || t('vscode.hint');
      v.savedOptions = res.saved_options && typeof res.saved_options === 'object' ? res.saved_options : {};
      v.variants = (Array.isArray(res.variants) ? res.variants : []).map(function (item) {
        return mapContextVariant(item, v.savedOptions, v.defaultLevel);
      });
      v.preview = { presets: '', tasks: '', launch: '' };
      v.plan = null;
      v.counts = { presets: 0, tasks: 0, launches: 0 };
      v.warnings = [];
      render();
      if (v.variants.length) {
        schedulePreview(0);
      }
    }, function (err) {
      if (vs().productId !== productId) {
        return;
      }
      v.loading = false;
      v.contextLoaded = false;
      v.error = err && err.message ? err.message : '';
      v.variants = [];
      v.preview = { presets: '', tasks: '', launch: '' };
      v.plan = null;
      v.counts = { presets: 0, tasks: 0, launches: 0 };
      v.warnings = [];
      v.status = v.error;
      showError(err, 'vscode.contextError');
      render();
    });
  }

  function ensureLoaded() {
    var v = vs();
    if (isMock()) {
      render();
      return;
    }
    syncProducts();
    if (!v.productId) {
      render();
      return;
    }
    if (!v.contextLoaded || v.contextProduct !== v.productId) {
      loadContext(v.productId);
    } else {
      render();
    }
  }

  function collectOptions() {
    var v = vs();
    return (v.variants || []).map(function (item) {
      var variant = normalizeVariant(item);
      return {
        variant: variant.variant,
        profile: String(variant.profile || 'Debug').trim() || 'Debug',
        level: String(variant.level || '').trim(),
        lto: !!variant.lto,
        printf_float: !!variant.printf,
        attach: !!variant.attach
      };
    });
  }

  /* 选项改动后自动预览（同时由 /api/vscode/plan 保存 vscode_options） */
  function schedulePreview(delay) {
    if (isMock()) {
      return;
    }
    if (previewTimer) {
      global.clearTimeout(previewTimer);
      previewTimer = null;
    }
    var wait = typeof delay === 'number' && delay >= 0 ? delay : 350;
    previewTimer = global.setTimeout(function () {
      previewTimer = null;
      preview();
    }, wait);
  }

  function preview(opts) {
    var options = opts || {};
    var st = stateApi.get();
    var v = vs();
    if (isMock()) {
      if (!options.silent) {
        placeholder();
      }
      render();
      return Promise.resolve(null);
    }
    if (st.sessionLost || st.tokenMissing) {
      return Promise.resolve(null);
    }
    if (!v.productId) {
      if (!options.silent) {
        UI.toast('info', t('vscode.noProduct'));
      }
      return Promise.resolve(null);
    }
    if (v.planLoading) {
      return v.planPromise || Promise.resolve(null);
    }
    v.planLoading = true;
    render();
    var promise = api().call('vscode.plan', {
      product: v.productId,
      options: collectOptions()
    }).then(function (res) {
      v.planLoading = false;
      v.planPromise = null;
      var plan = res && res.plan && typeof res.plan === 'object' ? res.plan : {};
      applyPlan(plan, res);
      render();
      return res;
    }, function (err) {
      v.planLoading = false;
      v.planPromise = null;
      if (err && err.code === 'plan_empty') {
        v.warnings = [err.message || t('vscode.planEmpty')];
        render();
      }
      if (!options.silent) {
        showError(err, 'vscode.planError');
      } else if (err && err.message) {
        v.status = err.message;
        render();
      }
      return null;
    });
    v.planPromise = promise;
    return promise;
  }

  function planFileContent(plan, suffix) {
    var files = Array.isArray(plan.files) ? plan.files : [];
    for (var i = 0; i < files.length; i += 1) {
      var rel = String(files[i].relative || files[i].path || '').replace(/\\/g, '/');
      if (rel === suffix || rel.indexOf(suffix) >= 0) {
        return files[i].content != null ? String(files[i].content) : '';
      }
    }
    return null;
  }

  function applyPlan(plan, res) {
    var v = vs();
    var presets = planFileContent(plan, 'CMakePresets.json');
    var tasks = planFileContent(plan, '.vscode/tasks.json');
    var launch = planFileContent(plan, '.vscode/launch.json');
    v.preview = {
      presets: presets === null ? tf('vscode.preview.unchanged', { file: 'CMakePresets.json' }) : presets,
      tasks: tasks === null ? tf('vscode.preview.unchanged', { file: '.vscode/tasks.json' }) : tasks,
      launch: launch === null ? tf('vscode.preview.unchanged', { file: '.vscode/launch.json' }) : launch
    };
    v.plan = plan;
    v.counts = {
      presets: Array.isArray(plan.presets) ? plan.presets.length : 0,
      tasks: Array.isArray(plan.tasks) ? plan.tasks.length : 0,
      launches: Array.isArray(plan.launches) ? plan.launches.length : 0
    };
    v.warnings = Array.isArray(plan.warnings) ? plan.warnings.slice() : [];
    if (res && res.options_saved) {
      v.savedOptions = v.savedOptions || {};
    }
    var cfg = Array.isArray(plan.cfg_files) ? plan.cfg_files.length : 0;
    v.cfgCount = cfg;
    v.status = tf('vscode.planStatus', {
      presets: v.counts.presets,
      tasks: v.counts.tasks,
      launches: v.counts.launches
    });
  }

  /* ---------------- 变体编辑 ---------------- */
  function findVariant(name) {
    var variants = vs().variants || [];
    for (var i = 0; i < variants.length; i += 1) {
      if (variants[i].variant === name) {
        return variants[i];
      }
    }
    return null;
  }

  function onVariantChange(target) {
    if (!target) {
      return;
    }
    var v = vs();
    var name = target.getAttribute('data-variant') || '';
    var field = target.getAttribute('data-field') || '';
    var variant = findVariant(name);
    if (!variant) {
      return;
    }
    if (field === 'profile' || field === 'level') {
      variant[field] = String(target.value || '');
    } else if (field === 'lto' || field === 'printf' || field === 'attach') {
      variant[field] = !!target.checked;
    }
    render();
    schedulePreview(250);
  }

  function customVariant(name) {
    var v = vs();
    if (isMock()) {
      placeholder();
      return;
    }
    var variant = findVariant(name);
    if (!variant) {
      return;
    }
    if (!v.supported) {
      UI.toast('info', t('vscode.unsupported'));
      return;
    }
    var prompt = app().prompt;
    if (typeof prompt !== 'function') {
      return;
    }
    prompt(t('vscode.customTitle'), t('vscode.customLevelPrompt'), variant.level || v.defaultLevel)
      .then(function (value) {
        if (value === null || value === undefined) {
          return;
        }
        var text = String(value).trim();
        if (!text) {
          return;
        }
        var allowed = v.validLevels || DEFAULT_LEVELS;
        if (allowed.indexOf(text) < 0) {
          UI.toast('warn', tf('vscode.customInvalid', { allowed: allowed.join(' / ') }));
          return;
        }
        variant.level = text;
        v.status = tf('vscode.variantChanged', { variant: name, level: text });
        render();
        schedulePreview(50);
      });
  }

  function restoreVariant(name) {
    var v = vs();
    if (isMock()) {
      placeholder();
      return;
    }
    var variant = findVariant(name);
    if (!variant) {
      return;
    }
    if (!v.supported) {
      UI.toast('info', t('vscode.unsupported'));
      return;
    }
    variant.profile = 'Debug';
    variant.level = v.defaultLevel || '-Og';
    variant.lto = false;
    variant.printf = true;
    variant.attach = true;
    v.status = tf('vscode.variantRestored', { variant: name });
    render();
    schedulePreview(50);
  }

  /* ---------------- 操作按钮 ---------------- */
  function apply() {
    var st = stateApi.get();
    var v = vs();
    if (isMock()) {
      placeholder();
      return;
    }
    if (st.sessionLost || st.tokenMissing || v.busy || v.planLoading) {
      return;
    }
    if (!v.productId) {
      UI.toast('info', t('vscode.noProduct'));
      return;
    }
    v.busy = true;
    render();
    if (previewTimer) {
      global.clearTimeout(previewTimer);
      previewTimer = null;
    }
    /* 先取最新计划（同时保存 vscode_options），确认清单与服务端一致 */
    api().call('vscode.plan', { product: v.productId, options: collectOptions() }).then(function (res) {
      var plan = res && res.plan && typeof res.plan === 'object' ? res.plan : {};
      applyPlan(plan, res);
      render();
      if (plan.empty) {
        v.busy = false;
        render();
        UI.toast('info', t('vscode.planEmpty'));
        return null;
      }
      var files = (Array.isArray(plan.files) ? plan.files : []).map(function (item) {
        return item.relative || item.path || '';
      }).filter(function (item) { return !!item; });
      if (!files.length) {
        files = ['CMakePresets.json', '.vscode/tasks.json', '.vscode/launch.json'];
      }
      return app().confirm(t('vscode.applyTitle'), tf('vscode.applyConfirm', {
        files: files.join('\n')
      })).then(function (ok) {
        if (!ok) {
          v.busy = false;
          render();
          return null;
        }
        return api().call('vscode.apply', {
          product: v.productId,
          options: collectOptions(),
          confirm: true
        }).then(function (applied) {
          v.busy = false;
          var written = Array.isArray(applied.written) ? applied.written.length : 0;
          var backupCount = applied.backups && typeof applied.backups === 'object'
            ? Object.keys(applied.backups).length : 0;
          v.status = tf('vscode.applied', { written: written, backups: backupCount });
          UI.toast('success', v.status);
          render();
          if (app().refreshBootstrap) {
            app().refreshBootstrap({ preserveSelection: true, reason: 'vscode' }).catch(function () {});
          }
          return applied;
        });
      });
    }).catch(function (err) {
      v.busy = false;
      render();
      if (err) {
        showError(err, 'vscode.applyError');
      }
    });
  }

  function restore() {
    var st = stateApi.get();
    var v = vs();
    if (isMock()) {
      placeholder();
      return;
    }
    if (st.sessionLost || st.tokenMissing || v.busy || v.loading) {
      return;
    }
    if (!v.productId) {
      UI.toast('info', t('vscode.noProduct'));
      return;
    }
    app().confirm(t('vscode.restoreTitle'), t('vscode.restoreConfirm')).then(function (ok) {
      if (!ok) {
        return;
      }
      v.busy = true;
      render();
      api().call('vscode.restore', { product: v.productId }).then(function (res) {
        v.busy = false;
        v.status = res && res.message ? String(res.message) :
          tf('vscode.restored', { count: Number(res && res.restored) || 0 });
        UI.toast('success', v.status);
        render();
        if (app().refreshBootstrap) {
          app().refreshBootstrap({ preserveSelection: true, reason: 'vscode' }).catch(function () {});
        }
        loadContext(v.productId);
      }, function (err) {
        v.busy = false;
        render();
        showError(err, 'vscode.restoreError');
      });
    });
  }

  function cleanup() {
    var st = stateApi.get();
    var v = vs();
    if (isMock()) {
      placeholder();
      return;
    }
    if (st.sessionLost || st.tokenMissing || v.busy || v.loading) {
      return;
    }
    if (!v.productId) {
      UI.toast('info', t('vscode.noProduct'));
      return;
    }
    app().confirm(t('vscode.cleanupTitle'), t('vscode.cleanupConfirm')).then(function (ok) {
      if (!ok) {
        return;
      }
      v.busy = true;
      render();
      api().call('vscode.cleanup', { product: v.productId }).then(function (res) {
        v.busy = false;
        v.status = res && res.message ? String(res.message) : t('vscode.cleaned');
        UI.toast('success', v.status);
        render();
        if (app().refreshBootstrap) {
          app().refreshBootstrap({ preserveSelection: true, reason: 'vscode' }).catch(function () {});
        }
        loadContext(v.productId);
      }, function (err) {
        v.busy = false;
        render();
        showError(err, 'vscode.cleanupError');
      });
    });
  }

  function copyLaunch() {
    var st = stateApi.get();
    var v = vs();
    if (isMock()) {
      var text = (v.preview && v.preview.launch) || '';
      if (!text) {
        UI.toast('info', t('vscode.noLaunch'));
        return;
      }
      UI.copyText(text).then(function (ok) {
        UI.toast(ok ? 'success' : 'error', t(ok ? 'vscode.launchCopied' : 'common.copyFailed'));
      });
      return;
    }
    if (st.sessionLost || st.tokenMissing || v.busy || v.loading) {
      return;
    }
    if (!v.productId) {
      UI.toast('info', t('vscode.noProduct'));
      return;
    }
    api().call('vscode.launchText', { product: v.productId }).then(function (res) {
      var text = res && res.text != null ? String(res.text) : '';
      if (!res || res.exists === false || !text) {
        UI.toast('info', t('vscode.noLaunch'));
        return;
      }
      v.status = t('vscode.launchCopied');
      render();
      UI.copyText(text).then(function (ok) {
        if (ok) {
          UI.toast('success', v.status);
        } else {
          UI.toast('error', t('common.copyFailed'));
        }
      });
    }, function (err) {
      if (err && (err.code === 'no_launch_json' || err.status === 404)) {
        UI.toast('info', t('vscode.noLaunch'));
        v.status = t('vscode.noLaunch');
        render();
        return;
      }
      showError(err, 'vscode.copyError');
    });
  }

  function refresh() {
    var v = vs();
    if (isMock()) {
      placeholder();
      return;
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing || v.loading) {
      return;
    }
    v.loading = true;
    render();
    api().call('products.reload', {}).then(function (res) {
      if (app().applyReloadResult) {
        app().applyReloadResult(res);
      }
      if (app().renderAll) {
        app().renderAll();
      }
      v.loading = false;
      var st2 = stateApi.get();
      syncProducts();
      if (!v.productId && st2.selectedProductId) {
        v.productId = st2.selectedProductId;
      }
      loadContext(v.productId);
    }, function (err) {
      v.loading = false;
      render();
      showError(err, 'vscode.refreshError');
    });
  }

  function onProductSelect(value) {
    var v = vs();
    if (!value || value === v.productId) {
      render();
      return;
    }
    v.productId = value;
    loadContext(value);
  }

  /* 构建页「删除变体」 */
  function deleteVariant() {
    var st = stateApi.get();
    if (isMock()) {
      placeholder();
      return;
    }
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    var product = st.selectedProductId || '';
    var presets = (st.selectedPresets && st.selectedPresets.length)
      ? st.selectedPresets.slice() : (st.selectedPreset ? [st.selectedPreset] : []);
    var generated = st.generatedPresets || [];
    if (!product || !presets.length) {
      UI.toast('info', t('build.jobs.noTarget'));
      return;
    }
    var deletable = presets.every(function (preset) { return generated.indexOf(preset) >= 0; });
    if (!deletable) {
      UI.toast('info', t('vscode.deleteVariant.notGenerated'));
      return;
    }
    app().confirm(t('vscode.deleteVariant.title'), tf('vscode.deleteVariant.confirm', {
      presets: presets.join('\n')
    })).then(function (ok) {
      if (!ok) {
        return;
      }
      api().call('vscode.deleteVariant', { product: product, presets: presets }).then(function (res) {
        var message = res && res.message ? String(res.message) :
          tf('vscode.deleteVariant.done', { count: presets.length });
        UI.toast('success', message);
        if (app().localLog) {
          app().localLog(message, 'ok');
        }
        if (app().refreshBootstrap) {
          app().refreshBootstrap({ preserveSelection: true, reason: 'vscode' }).catch(function () {});
        }
      }, function (err) {
        showError(err, 'vscode.deleteVariant.failed');
      });
    });
  }

  /* products_changed 后刷新（保留当前产品上下文，产品列表变更时重选） */
  function onProductsChanged() {
    if (isMock()) {
      return;
    }
    var st = stateApi.get();
    var v = vs();
    syncProducts();
    var active = st.activeView === 'vscode';
    if (v.productId && (!v.contextLoaded || v.contextProduct !== v.productId)) {
      if (active || v.contextLoaded) {
        loadContext(v.productId);
        return;
      }
    }
    render();
  }

  global.BotyardViews = global.BotyardViews || {};
  global.BotyardViews.vscode = {
    render: render,
    ensureLoaded: ensureLoaded,
    loadContext: loadContext,
    preview: preview,
    apply: apply,
    restore: restore,
    cleanup: cleanup,
    copyLaunch: copyLaunch,
    refresh: refresh,
    deleteVariant: deleteVariant,
    onVariantChange: onVariantChange,
    onProductSelect: onProductSelect,
    customVariant: customVariant,
    restoreVariant: restoreVariant,
    onProductsChanged: onProductsChanged
  };
}(window));
