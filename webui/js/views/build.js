/* ==========================================================================
   build-gui 构建页视图（webui/js/views/build.js）
   --------------------------------------------------------------------------
   职责（Phase 2a 构建页真实交互）：
     - 产品列表（分支 @ commit、warnings 标记、右键菜单由 app.js 绑定）；
     - 构建目标表：变体/档位/preset/最近产物，Ctrl/Shift 多选；
       主目标（selectedPreset）用于操作按钮，多选用于删除变体可用性判断；
     - ELF 产物下拉/刷新（展示 名称 (时间, 大小)）；
     - 产物投递开关/根目录/默认（POST /api/settings firmware_packet 原始键格式）；
     - 探针/目标设置：按 product:preset 持久化（POST /api/selection debug，
       字段名 speedKHz 与旧 Tk `_save_debug_state` 一致）；
     - 操作按钮：configure/compile/flash/debug/compile_flash/debug_all/test/
       clean/stop（POST /api/jobs、/api/jobs/cancel + /api/toolchain/cancel）；
     - 与预览 mock 兼容：preview.html 下只做本地数据切换，不访问网络。
   文案一律从 labels 读取；本文件不直接写死中文界面文案。
   ========================================================================== */
(function (global) {
  'use strict';

  var UI = global.BotyardUI;
  var stateApi = global.BotyardState;

  var selectionSeq = 0;
  var probeSeq = 0;
  var jobRequestSeq = 0;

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

  function humanSize(size) {
    var value = Number(size);
    if (!isFinite(value) || value < 0) {
      return '0 B';
    }
    var units = ['B', 'KB', 'MB'];
    var index = 0;
    while (value >= 1024 && index < units.length - 1) {
      value = value / 1024;
      index += 1;
    }
    return index === 0 ? Math.round(value) + ' B' : value.toFixed(1) + ' ' + units[index];
  }

  function setText(node, text) {
    if (node) {
      node.textContent = text == null ? '' : String(text);
    }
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

  function currentProduct() {
    var st = stateApi.get();
    var products = st.products || [];
    for (var i = 0; i < products.length; i += 1) {
      if (products[i].id === st.selectedProductId) {
        return products[i];
      }
    }
    return null;
  }

  function currentEntry() {
    var st = stateApi.get();
    var entries = st.entries || [];
    var i;
    if (st.selectedPreset) {
      for (i = 0; i < entries.length; i += 1) {
        if (entries[i].preset === st.selectedPreset) {
          return entries[i];
        }
      }
    }
    var selected = st.selectedPresets || [];
    for (i = 0; i < selected.length; i += 1) {
      for (var j = 0; j < entries.length; j += 1) {
        if (entries[j].preset === selected[i]) {
          return entries[j];
        }
      }
    }
    return entries[0] || null;
  }

  function entryFor(product, preset) {
    var entries = (product && product.entries) || [];
    for (var i = 0; i < entries.length; i += 1) {
      if (entries[i].preset === preset) {
        return entries[i];
      }
    }
    return null;
  }

  function elfPath(item) {
    if (!item) {
      return '';
    }
    if (typeof item === 'string') {
      return item;
    }
    return item.path || item.name || '';
  }

  function elfOptionLabel(item) {
    if (!item) {
      return '';
    }
    if (typeof item === 'string') {
      return item;
    }
    if (item.path && item.mtime !== undefined) {
      return item.name + '  (' + shortTime(item.mtime) + ', ' + humanSize(item.size) + ')';
    }
    return item.name || item.path || '';
  }

  function pickElf(preferred, elfs, fallback) {
    var paths = (elfs || []).map(elfPath).filter(function (p) { return !!p; });
    if (preferred && paths.indexOf(preferred) >= 0) {
      return preferred;
    }
    if (fallback && paths.indexOf(fallback) >= 0) {
      return fallback;
    }
    return paths[0] || '';
  }

  function probeFromDebugObject(debug) {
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

  /* 未拿到 selection 响应时的兜底：state.debug["<pid>:<preset>"] 覆盖 product.debug */
  function probeFallback(product, preset) {
    var st = stateApi.get();
    var base = (product && product.debug) || {};
    var savedAll = (st.serverState && st.serverState.debug) || {};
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

  function mockProbe(product) {
    var probe = (product && product.probe) || {};
    return {
      interface: probe.interface || '',
      transport: probe.transport || 'swd',
      target: probe.target || '',
      speed: Number(probe.speed) || 1000,
      verify: probe.verify === undefined ? false : !!probe.verify,
      erase: !!probe.erase
    };
  }

  function productBranchText(product) {
    if (!product) {
      return '';
    }
    if (typeof product.branch === 'string' && product.branch) {
      return product.branch;
    }
    return tf('build.products.branchFormat', {
      branch: product.git_branch || '-',
      commit: product.git_commit || '-'
    });
  }

  function productDisplayName(product) {
    return product.display_name || product.name || product.id || '';
  }

  /* ---------------- 渲染 ---------------- */
  function renderProducts() {
    var st = stateApi.get();
    var products = st.products || [];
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
        var warnings = Array.isArray(product.warnings) ? product.warnings : [];
        var name = document.createElement('span');
        name.className = 'product-item__name';
        name.textContent = productDisplayName(product) + (warnings.length ? '  ⚠' : '');
        if (warnings.length) {
          btn.title = warnings.join(t('common.listSep'));
        }
        var meta = document.createElement('span');
        meta.className = 'product-item__meta';
        meta.textContent = productBranchText(product);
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

  function makeCell(col, text) {
    var td = document.createElement('td');
    td.setAttribute('data-column', col);
    td.textContent = text == null || text === '' ? '—' : String(text);
    return td;
  }

  function entryRecentText(entry) {
    if (!entry) {
      return t('build.entries.notCompiled');
    }
    if (Array.isArray(entry.elfs) && entry.elfs.length) {
      return shortTime(entry.elfs[0].mtime);
    }
    if (typeof entry.recent_artifact === 'string' && entry.recent_artifact) {
      return entry.recent_artifact;
    }
    if (typeof entry.recent_artifact === 'number') {
      return shortTime(entry.recent_artifact);
    }
    return t('build.entries.notCompiled');
  }

  function renderEntries() {
    var st = stateApi.get();
    var entries = st.entries || [];
    var selected = st.selectedPresets && st.selectedPresets.length
      ? st.selectedPresets : (st.selectedPreset ? [st.selectedPreset] : []);
    var body = el('ui-build-entries-body');
    if (body) {
      body.textContent = '';
      entries.forEach(function (entry) {
        var tr = document.createElement('tr');
        if (selected.indexOf(entry.preset) >= 0 || entry.preset === st.selectedPreset) {
          tr.className = 'is-selected';
          tr.setAttribute('aria-selected', 'true');
        } else {
          tr.setAttribute('aria-selected', 'false');
        }
        tr.setAttribute('data-action', 'build.entry.select');
        tr.setAttribute('data-preset', entry.preset);
        tr.appendChild(makeCell('variant', entry.variant));
        tr.appendChild(makeCell('profile', entry.profile));
        tr.appendChild(makeCell('preset', entry.preset));
        tr.appendChild(makeCell('recent_artifact', entryRecentText(entry)));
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

  function renderEntryNote() {
    var node = el('ui-build-entry-note');
    if (!node) {
      return;
    }
    var product = currentProduct();
    var notes = [];
    if (product) {
      if (Array.isArray(product.warnings)) {
        product.warnings.forEach(function (item) {
          if (item) {
            notes.push(String(item));
          }
        });
      }
      if (product.kind === 'presets-only') {
        notes.push(t('build.entries.notePresetsOnly'));
      } else if (product.kind === 'git-only') {
        notes.push(t('build.entries.noteGitOnly'));
      }
    }
    var text = notes.join(t('common.listSep'));
    node.hidden = !text;
    node.textContent = text;
  }

  function renderElfSelect() {
    var st = stateApi.get();
    var select = el('ui-build-elf-select');
    if (!select) {
      return;
    }
    var entry = currentEntry();
    var elfs = st.elfs && st.elfs.length ? st.elfs : (entry && entry.elfs) || [];
    select.textContent = '';
    elfs.forEach(function (item) {
      var option = document.createElement('option');
      option.value = elfPath(item);
      option.textContent = elfOptionLabel(item);
      select.appendChild(option);
    });
    st.elfs = elfs;
    var chosen = pickElf(st.selectedElf, elfs, '');
    st.selectedElf = chosen;
    select.value = chosen;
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
    if (speed) speed.value = String(Number(probe.speed) || 1000);
    if (verify) verify.checked = !!probe.verify;
    if (erase) erase.checked = !!probe.erase;
  }

  function renderPacket(force) {
    var packet = stateApi.get().packet || {};
    var enabled = el('ui-build-packet-enabled');
    var root = el('ui-build-packet-root');
    if (enabled) enabled.checked = !!packet.enabled;
    if (root && (force || document.activeElement !== root)) {
      root.value = packet.root || '';
    }
  }

  function updateDeleteVariantButton() {
    var btn = el('ui-build-entries-delete-variant');
    if (!btn) {
      return;
    }
    if (isMock()) {
      btn.disabled = false;
      return;
    }
    var st = stateApi.get();
    var selected = st.selectedPresets || [];
    var generated = st.generatedPresets || [];
    var enabled = selected.length > 0 && selected.every(function (preset) {
      return generated.indexOf(preset) >= 0;
    });
    btn.disabled = !enabled;
  }

  /* ---------------- 构建页三栏宽度拖动（两侧可拖 + 自动拉伸填充） ----------------
     第 8 批设计反馈：中间「构建目标」面板两侧（左：产品；右：探针/操作）要能拖动调整宽度，
     拖动时三栏自动拉伸铺满整行（中间列吃掉剩余宽度，不留空档）。实现要点：
       1) pages/build.html 在三个面板之间插入两条 .build-splitter（独立栅格列），
          网格列 = 左宽 + 拖动条 + 中间 minmax(360px,1fr) + 拖动条 + 右宽；
          左右宽度写入 CSS 变量 --build-left-width / --build-right-width（px），
          所以拖动任一手柄时中间列与另一侧会自动伸缩填满，三条面板高度仍由 stretch 拉平；
       2) 拖动中实时夹紧：左右最小 220/240px、中间至少 360px，窄桌面窗口（1101–1195px）
          也不会出现横向溢出；≤1100px 的 CSS 单栏媒体查询会隐藏手柄并恢复面板间距；
       3) 首屏宽度读 config/ui.config.json 的 panels.build.products/probe.width（与旧列宽一致），
          正式模式用 web_ui.buildPanelWidths 记住上次拖动结果（拖动结束才写盘，避免频繁请求）；
       4) 支持键盘（聚焦手柄后左右键 ±16px、Shift ±40px）与双击手柄恢复该侧默认宽度；
          render() 可重复调用（片段重注入时自动重新绑定），已绑定的手柄用 data 属性防重复监听。 */
  var BUILD_LAYOUT_MIN_LEFT = 220;
  var BUILD_LAYOUT_MIN_RIGHT = 240;
  var BUILD_LAYOUT_MIN_MIDDLE = 360;
  var BUILD_LAYOUT_FALLBACK_LEFT = 380;
  var BUILD_LAYOUT_FALLBACK_RIGHT = 360;
  var BUILD_LAYOUT_SPLITTER_FALLBACK = 12;

  var layoutState = {
    widths: null,
    userAdjusted: false,
    observing: false,
    observer: null
  };

  function clampLayoutNumber(value, min, max) {
    return Math.max(min, Math.min(max, value));
  }

  function defaultLayoutWidths() {
    var st = stateApi.get();
    var panels = (st.config && st.config.panels) || {};
    var leftCfg = panels['build.products'] && Number(panels['build.products'].width);
    var rightCfg = panels['build.probe'] && Number(panels['build.probe'].width);
    return {
      left: isFinite(leftCfg) && leftCfg > 0
        ? Math.max(BUILD_LAYOUT_MIN_LEFT, Math.round(leftCfg))
        : BUILD_LAYOUT_FALLBACK_LEFT,
      right: isFinite(rightCfg) && rightCfg > 0
        ? Math.max(BUILD_LAYOUT_MIN_RIGHT, Math.round(rightCfg))
        : BUILD_LAYOUT_FALLBACK_RIGHT
    };
  }

  function savedLayoutWidths() {
    var st = stateApi.get();
    var saved = st.webUi && st.webUi.buildPanelWidths;
    if (!saved || typeof saved !== 'object') {
      return null;
    }
    var left = Number(saved.left);
    var right = Number(saved.right);
    if (!isFinite(left) || !isFinite(right) || left <= 0 || right <= 0) {
      return null;
    }
    return {
      left: Math.max(BUILD_LAYOUT_MIN_LEFT, Math.round(left)),
      right: Math.max(BUILD_LAYOUT_MIN_RIGHT, Math.round(right))
    };
  }

  function splitterColumnTotal() {
    /* 拖动条真实宽度从 DOM 量（桌面端为 --space-3=12px，≤1100px display:none 时为 0）；
       未渲染/拿不到宽度时退回 12px×2，保证中间列最小宽度的计算稳定 */
    var total = 0;
    ['ui-build-splitter-left', 'ui-build-splitter-right'].forEach(function (id) {
      var node = el(id);
      var width = node ? node.getBoundingClientRect().width : 0;
      total += width > 0 ? width : BUILD_LAYOUT_SPLITTER_FALLBACK;
    });
    return total;
  }

  function fitLayoutWidths(left, right, available, splitters) {
    /* 把左右宽度夹到可用范围内：两侧各不低于最小宽度、中间列至少保留 MIN_MIDDLE，
       空间不足时按比例收缩两侧（例如 1101–1195px 桌面窄窗口），绝不产生横向溢出；
       available<=0（页签隐藏/尚未布局）时先原样保留，等 ResizeObserver 可见后再夹紧 */
    var l = Math.round(Math.max(BUILD_LAYOUT_MIN_LEFT, Number(left) || 0));
    var r = Math.round(Math.max(BUILD_LAYOUT_MIN_RIGHT, Number(right) || 0));
    var maxSides = available - splitters - BUILD_LAYOUT_MIN_MIDDLE;
    if (!available || !isFinite(maxSides) || maxSides <= 0) {
      return { left: l, right: r };
    }
    if (l + r <= maxSides) {
      return { left: l, right: r };
    }
    var minTotal = BUILD_LAYOUT_MIN_LEFT + BUILD_LAYOUT_MIN_RIGHT;
    if (maxSides <= minTotal) {
      return { left: BUILD_LAYOUT_MIN_LEFT, right: BUILD_LAYOUT_MIN_RIGHT };
    }
    var ratio = maxSides / (l + r);
    l = Math.max(BUILD_LAYOUT_MIN_LEFT, Math.floor(l * ratio));
    r = Math.max(BUILD_LAYOUT_MIN_RIGHT, Math.floor(r * ratio));
    var guard = 0;
    while (l + r > maxSides && guard < 1000) {
      guard += 1;
      if (l > BUILD_LAYOUT_MIN_LEFT && l >= r) {
        l -= 1;
      } else if (r > BUILD_LAYOUT_MIN_RIGHT) {
        r -= 1;
      } else if (l > BUILD_LAYOUT_MIN_LEFT) {
        l -= 1;
      } else {
        break;
      }
    }
    return { left: l, right: r };
  }

  function applyLayoutWidths(widths, persist) {
    var layout = el('ui-build-page');
    if (!layout || !widths) {
      return;
    }
    var available = layout.clientWidth || 0;
    var fit = fitLayoutWidths(widths.left, widths.right, available, splitterColumnTotal());
    layoutState.widths = { left: fit.left, right: fit.right };
    var leftText = fit.left + 'px';
    var rightText = fit.right + 'px';
    /* 只在值变化时写 CSS 变量，避免 ResizeObserver 回调里无意义地反复触发布局 */
    if (layout.style.getPropertyValue('--build-left-width') !== leftText) {
      layout.style.setProperty('--build-left-width', leftText);
    }
    if (layout.style.getPropertyValue('--build-right-width') !== rightText) {
      layout.style.setProperty('--build-right-width', rightText);
    }
    if (persist && app().persistWebUi) {
      app().persistWebUi('buildPanelWidths', { left: fit.left, right: fit.right });
    }
  }

  function startLayoutDrag(event, side) {
    /* 拖动一条分栏手柄：left 手柄向右拖 = 左面板加宽；right 手柄向右拖 = 右面板收窄
       （手柄位于中间列与右面板之间，向右移动意味着右面板变窄）；
       拖动中实时夹紧，保证中间列≥360px、另一侧≥其最小宽度，实现自动拉伸填充 */
    if (event.button !== undefined && event.button !== 0) {
      return;
    }
    var layout = el('ui-build-page');
    if (!layout || !layoutState.widths) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    var splitter = event.currentTarget;
    var startX = Number(event.clientX) || 0;
    var startLeft = layoutState.widths.left;
    var startRight = layoutState.widths.right;
    var maxSides = (layout.clientWidth || 0) - splitterColumnTotal() - BUILD_LAYOUT_MIN_MIDDLE;
    if (splitter && splitter.classList) {
      splitter.classList.add('is-active');
    }
    document.body.classList.add('is-layout-resizing');
    layoutState.userAdjusted = true;

    function onMove(moveEvent) {
      var delta = (Number(moveEvent.clientX) || 0) - startX;
      var nextLeft = startLeft;
      var nextRight = startRight;
      if (side === 'left') {
        var maxLeft = Math.max(BUILD_LAYOUT_MIN_LEFT, maxSides - startRight);
        nextLeft = clampLayoutNumber(startLeft + delta, BUILD_LAYOUT_MIN_LEFT, maxLeft);
      } else {
        var maxRight = Math.max(BUILD_LAYOUT_MIN_RIGHT, maxSides - startLeft);
        nextRight = clampLayoutNumber(startRight - delta, BUILD_LAYOUT_MIN_RIGHT, maxRight);
      }
      applyLayoutWidths({ left: nextLeft, right: nextRight }, false);
    }

    function onUp() {
      document.removeEventListener('pointermove', onMove, false);
      document.removeEventListener('pointerup', onUp, false);
      document.removeEventListener('pointercancel', onUp, false);
      document.body.classList.remove('is-layout-resizing');
      if (splitter && splitter.classList) {
        splitter.classList.remove('is-active');
      }
      /* 拖动结束才写盘（web_ui.buildPanelWidths），避免 pointermove 期间频繁请求设置接口 */
      if (layoutState.widths && app().persistWebUi) {
        app().persistWebUi('buildPanelWidths', {
          left: layoutState.widths.left,
          right: layoutState.widths.right
        });
      }
    }

    document.addEventListener('pointermove', onMove, false);
    document.addEventListener('pointerup', onUp, false);
    document.addEventListener('pointercancel', onUp, false);
  }

  function resetLayoutSide(side) {
    /* 双击手柄：只把该侧恢复默认宽度（config panels 宽度 / 380、360），另一侧保持不变 */
    var defaults = defaultLayoutWidths();
    var current = layoutState.widths || defaults;
    layoutState.userAdjusted = true;
    if (side === 'left') {
      applyLayoutWidths({ left: defaults.left, right: current.right }, true);
    } else {
      applyLayoutWidths({ left: current.left, right: defaults.right }, true);
    }
  }

  function wireLayoutSplitter(splitter, side) {
    if (!splitter || splitter.getAttribute('data-layout-resize-wired') === '1') {
      return;
    }
    splitter.setAttribute('data-layout-resize-wired', '1');
    splitter.addEventListener('pointerdown', function (event) {
      startLayoutDrag(event, side);
    }, false);
    splitter.addEventListener('dblclick', function () {
      resetLayoutSide(side);
    }, false);
    splitter.addEventListener('keydown', function (event) {
      /* 键盘可访问性：左右方向键每次 16px，Shift+方向键 40px，夹紧逻辑与鼠标拖动一致 */
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') {
        return;
      }
      event.preventDefault();
      var step = event.shiftKey ? 40 : 16;
      var delta = event.key === 'ArrowLeft' ? -step : step;
      var widths = layoutState.widths || defaultLayoutWidths();
      layoutState.userAdjusted = true;
      if (side === 'left') {
        applyLayoutWidths({ left: widths.left + delta, right: widths.right }, true);
      } else {
        applyLayoutWidths({ left: widths.left, right: widths.right - delta }, true);
      }
    }, false);
  }

  function ensureLayoutResize() {
    /* render() 每次都会调用：首次绑定手柄/挂 ResizeObserver；后续重新应用宽度
       （页面片段重注入时也能自动恢复会话内宽度） */
    var layout = el('ui-build-page');
    var leftSplitter = el('ui-build-splitter-left');
    var rightSplitter = el('ui-build-splitter-right');
    if (!layout || !leftSplitter || !rightSplitter) {
      return;
    }
    if (!layoutState.widths) {
      layoutState.widths = defaultLayoutWidths();
    }
    /* 正式模式重新加载后 web_ui.buildPanelWidths 可能晚于首次渲染到达：
       用户还没手动拖过时，用服务端保存的宽度覆盖默认值 */
    if (!layoutState.userAdjusted) {
      var saved = savedLayoutWidths();
      if (saved) {
        layoutState.widths = saved;
      }
    }
    wireLayoutSplitter(leftSplitter, 'left');
    wireLayoutSplitter(rightSplitter, 'right');
    ensureSideResize();
    ensureProductResize();
    if (!layoutState.observing) {
      layoutState.observing = true;
      if (typeof global.ResizeObserver !== 'undefined') {
        /* 容器尺寸变化（窗口缩放、页签从隐藏变可见、日志栏折叠等）时重新夹紧宽度与面板高度，
           让中间列/操作面板/按钮区自动拉伸填充剩余空间，两侧不超界 */
        layoutState.observer = new global.ResizeObserver(function () {
          reapplyBuildSizes();
        });
        layoutState.observer.observe(layout);
      }
      global.addEventListener('resize', function () {
        reapplyBuildSizes();
      }, false);
    }
    reapplyBuildSizes();
  }

  /* ---------------- 第 9 批设计反馈：页面内纵向拖动调整 ----------------
     三个可拖动上/下沿（都只改高度，相邻区域自动拉伸填充剩余空间）：
       1) 日志栏上沿（.app-log-resizer）：拖动改 --app-log-height，body 纵向 flex 下
          上方 app-main（flex:1）自动伸缩填充剩余高度；
       2) 探针面板下沿（#ui-build-splitter-side）：拖动固定探针高度，
          下方操作面板 flex:1 1 0 吃掉右侧列剩余高度并自动拉伸；
       3) 产品列表下沿（#ui-build-splitter-products）：拖动固定列表高度，
          下方按钮区 flex:1 1 0 吃掉左侧面板剩余高度并自动拉伸。
     实现约定：
       - 高度夹紧到最小值，窗口缩放/切页签回来由 ResizeObserver + resize 监听重算；
       - 正式模式拖动结束写 web_ui.appLogHeight / buildProbeHeight / buildProductListHeight
         （只拖完才写盘，避免 pointermove 高频请求）；预览模式只留内存；
       - 支持键盘（聚焦手柄 ↑/↓ 微调）与日志手柄双击恢复默认高度；
       - ≤1100px 单栏媒体查询里两个构建面板拖动条隐藏、高度变量被 CSS 覆盖，
         日志手柄保留（日志区仍可调高矮）。 */
  var BUILD_PROBE_MIN = 120;
  var BUILD_ACTIONS_MIN = 110;
  var BUILD_LIST_MIN = 70;
  var BUILD_BUTTONS_MIN = 64;
  var LOG_HEIGHT_MIN = 100;
  var LOG_MAIN_MIN = 200;
  var LOG_HEIGHT_FALLBACK = 260;

  var sideLayoutState = { probeHeight: null, userAdjusted: false };
  var productLayoutState = { listHeight: null, userAdjusted: false };
  var logLayoutState = { height: null, userAdjusted: false, observing: false, observer: null };

  function savedWebUiNumber(key) {
    var st = stateApi.get();
    var value = st.webUi && st.webUi[key];
    var num = Number(value);
    return isFinite(num) && num > 0 ? Math.round(num) : null;
  }

  function reapplyBuildSizes() {
    if (layoutState.widths) {
      applyLayoutWidths(layoutState.widths, false);
    }
    applyProbeHeight(sideLayoutState.probeHeight, false);
    applyProductListHeight(productLayoutState.listHeight, false);
  }

  /* ---- 1) 日志栏上沿拖动 ---- */
  function defaultLogHeight() {
    var st = stateApi.get();
    var panels = (st.config && st.config.panels) || {};
    var cfg = panels['build.log'] && Number(panels['build.log'].height);
    return isFinite(cfg) && cfg > 0
      ? Math.max(LOG_HEIGHT_MIN, Math.round(cfg))
      : LOG_HEIGHT_FALLBACK;
  }

  function maxLogHeight(shell, logEl) {
    /* 日志变高时压缩上方 app-main；预留 LOG_MAIN_MIN 给主区，避免把构建页/状态栏挤没。
       header / tabs / statusbar 是 body 纵向 flex 里的固定项，需要用当前高度扣掉。 */
    var body = document.body;
    var bodyHeight = body ? body.clientHeight : 0;
    if (!bodyHeight) {
      return 0;
    }
    var fixed = 0;
    ['.ui-header', '.app-tabs', '.app-statusbar'].forEach(function (selector) {
      var node = document.querySelector(selector);
      if (node && !node.hidden && node.offsetParent !== null) {
        fixed += node.getBoundingClientRect().height;
      }
    });
    var overhead = Math.max(0, shell.offsetHeight - logEl.offsetHeight);
    return Math.floor(bodyHeight - fixed - overhead - LOG_MAIN_MIN);
  }

  function applyLogHeight(height, persist) {
    var shell = document.querySelector('.app-log-shell');
    var logEl = shell ? shell.querySelector('.ui-log') : null;
    if (!shell || !logEl) {
      return;
    }
    var request = Number(height);
    if (!isFinite(request) || request <= 0) {
      request = defaultLogHeight();
    }
    request = Math.round(Math.max(LOG_HEIGHT_MIN, request));
    var max = maxLogHeight(shell, logEl);
    if (max > 0) {
      request = Math.min(request, Math.max(LOG_HEIGHT_MIN, max));
    }
    logLayoutState.height = request;
    var text = request + 'px';
    /* 值没变不写 CSS 变量，避免 ResizeObserver 回调里无意义触发布局 */
    if (shell.style.getPropertyValue('--app-log-height') !== text) {
      shell.style.setProperty('--app-log-height', text);
    }
    if (persist && app().persistWebUi) {
      app().persistWebUi('appLogHeight', request);
    }
  }

  function startLogDrag(event) {
    if (event.button !== undefined && event.button !== 0) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    var splitter = event.currentTarget;
    var startY = Number(event.clientY) || 0;
    var startHeight = logLayoutState.height || defaultLogHeight();
    if (splitter && splitter.classList) {
      splitter.classList.add('is-active');
    }
    document.body.classList.add('is-log-resizing');
    logLayoutState.userAdjusted = true;

    function onMove(moveEvent) {
      var delta = (Number(moveEvent.clientY) || 0) - startY;
      /* 上沿向上拖（delta<0）日志变高、上方主区自动变矮；向下拖日志变矮、主区自动拉伸填满 */
      applyLogHeight(startHeight - delta, false);
    }

    function onUp() {
      document.removeEventListener('pointermove', onMove, false);
      document.removeEventListener('pointerup', onUp, false);
      document.removeEventListener('pointercancel', onUp, false);
      document.body.classList.remove('is-log-resizing');
      if (splitter && splitter.classList) {
        splitter.classList.remove('is-active');
      }
      if (logLayoutState.height && app().persistWebUi) {
        app().persistWebUi('appLogHeight', logLayoutState.height);
      }
    }

    document.addEventListener('pointermove', onMove, false);
    document.addEventListener('pointerup', onUp, false);
    document.addEventListener('pointercancel', onUp, false);
  }

  function ensureLogResize() {
    var shell = document.querySelector('.app-log-shell');
    var resizer = shell ? shell.querySelector('.app-log-resizer') : null;
    if (!shell || !resizer) {
      return;
    }
    if (!logLayoutState.height) {
      logLayoutState.height = savedWebUiNumber('appLogHeight') || defaultLogHeight();
    }
    if (!logLayoutState.userAdjusted) {
      var saved = savedWebUiNumber('appLogHeight');
      if (saved) {
        logLayoutState.height = saved;
      }
    }
    if (resizer.getAttribute('data-log-resize-wired') !== '1') {
      resizer.setAttribute('data-log-resize-wired', '1');
      resizer.addEventListener('pointerdown', startLogDrag, false);
      resizer.addEventListener('dblclick', function () {
        /* 双击恢复 ui.config.json 里的默认高度 */
        logLayoutState.userAdjusted = true;
        applyLogHeight(defaultLogHeight(), true);
      }, false);
      resizer.addEventListener('keydown', function (event) {
        if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') {
          return;
        }
        event.preventDefault();
        var step = event.shiftKey ? 40 : 12;
        /* 日志上沿：↑ = 日志变高，↓ = 日志变矮 */
        var delta = event.key === 'ArrowUp' ? step : -step;
        var base = logLayoutState.height || defaultLogHeight();
        logLayoutState.userAdjusted = true;
        applyLogHeight(base + delta, true);
      }, false);
    }
    if (!logLayoutState.observing) {
      logLayoutState.observing = true;
      if (typeof global.ResizeObserver !== 'undefined') {
        /* 窗口缩放 / 日志栏从 hidden 变可见时重新夹紧日志高度，并把剩余高度交给上方主区 */
        logLayoutState.observer = new global.ResizeObserver(function () {
          if (logLayoutState.height) {
            applyLogHeight(logLayoutState.height, false);
          }
        });
        logLayoutState.observer.observe(shell);
      }
      global.addEventListener('resize', function () {
        if (logLayoutState.height) {
          applyLogHeight(logLayoutState.height, false);
        }
      }, false);
    }
    applyLogHeight(logLayoutState.height, false);
  }

  /* ---- 2) 探针面板下沿拖动（下方操作面板自动拉伸填充） ---- */
  function probeMaxHeight(side, splitter) {
    if (!side || !side.clientHeight) {
      return 0;
    }
    var splitterHeight = splitter ? splitter.getBoundingClientRect().height : 0;
    return Math.floor(side.clientHeight - splitterHeight - BUILD_ACTIONS_MIN);
  }

  function applyProbeHeight(height, persist) {
    var side = el('ui-build-panel-side');
    var probe = el('ui-build-probe');
    var actions = el('ui-build-actions');
    var splitter = el('ui-build-splitter-side');
    if (!side || !probe || !actions || !splitter) {
      return;
    }
    var h = Number(height);
    if (!isFinite(h) || h <= 0) {
      /* 尚未拖动过且服务端无记忆值：不写 CSS 变量，保持旧版「探针/操作 flex 均分」布局，
         等用户真正拖动时再按拖动起点的实际高度固定探针高度并把剩余高度交给操作面板 */
      return;
    }
    h = Math.max(BUILD_PROBE_MIN, Math.round(h));
    var max = probeMaxHeight(side, splitter);
    if (max > 0) {
      h = Math.min(h, Math.max(BUILD_PROBE_MIN, max));
    }
    sideLayoutState.probeHeight = h;
    side.style.setProperty('--build-probe-height', h + 'px');
    side.style.setProperty('--build-probe-flex', '0 0 auto');
    side.style.setProperty('--build-actions-flex', '1 1 0');
    if (persist && app().persistWebUi) {
      app().persistWebUi('buildProbeHeight', h);
    }
  }

  function startSideDrag(event) {
    if (event.button !== undefined && event.button !== 0) {
      return;
    }
    var side = el('ui-build-panel-side');
    var probe = el('ui-build-probe');
    var splitter = event.currentTarget;
    if (!side || !probe) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    if (sideLayoutState.probeHeight == null) {
      var measured = Math.round(probe.getBoundingClientRect().height);
      if (!measured) {
        return;
      }
      sideLayoutState.probeHeight = measured;
    }
    var startY = Number(event.clientY) || 0;
    var startHeight = sideLayoutState.probeHeight;
    var maxProbe = probeMaxHeight(side, splitter);
    if (splitter && splitter.classList) {
      splitter.classList.add('is-active');
    }
    document.body.classList.add('is-row-resizing');
    sideLayoutState.userAdjusted = true;

    function onMove(moveEvent) {
      var delta = (Number(moveEvent.clientY) || 0) - startY;
      /* 向下拖（delta>0）探针变高、操作面板变矮；向上拖操作面板自动拉伸增高 */
      var upper = maxProbe > 0 ? Math.max(BUILD_PROBE_MIN, maxProbe) : Infinity;
      var next = clampLayoutNumber(startHeight + delta, BUILD_PROBE_MIN, upper);
      applyProbeHeight(next, false);
    }

    function onUp() {
      document.removeEventListener('pointermove', onMove, false);
      document.removeEventListener('pointerup', onUp, false);
      document.removeEventListener('pointercancel', onUp, false);
      document.body.classList.remove('is-row-resizing');
      if (splitter && splitter.classList) {
        splitter.classList.remove('is-active');
      }
      if (sideLayoutState.probeHeight && app().persistWebUi) {
        app().persistWebUi('buildProbeHeight', sideLayoutState.probeHeight);
      }
    }

    document.addEventListener('pointermove', onMove, false);
    document.addEventListener('pointerup', onUp, false);
    document.addEventListener('pointercancel', onUp, false);
  }

  function ensureSideResize() {
    var side = el('ui-build-panel-side');
    var splitter = el('ui-build-splitter-side');
    if (!side || !splitter) {
      return;
    }
    if (!sideLayoutState.userAdjusted) {
      var saved = savedWebUiNumber('buildProbeHeight');
      if (saved) {
        sideLayoutState.probeHeight = saved;
      }
    }
    if (splitter.getAttribute('data-side-resize-wired') !== '1') {
      splitter.setAttribute('data-side-resize-wired', '1');
      splitter.addEventListener('pointerdown', startSideDrag, false);
      splitter.addEventListener('keydown', function (event) {
        if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') {
          return;
        }
        event.preventDefault();
        if (sideLayoutState.probeHeight == null) {
          var probe = el('ui-build-probe');
          var measured = probe ? Math.round(probe.getBoundingClientRect().height) : 0;
          if (!measured) {
            return;
          }
          sideLayoutState.probeHeight = measured;
        }
        var step = event.shiftKey ? 40 : 12;
        /* 探针下沿：↑ = 探针变矮（操作面板增高），↓ = 探针变高 */
        var delta = event.key === 'ArrowUp' ? -step : step;
        sideLayoutState.userAdjusted = true;
        applyProbeHeight(sideLayoutState.probeHeight + delta, true);
      }, false);
    }
    applyProbeHeight(sideLayoutState.probeHeight, false);
  }

  /* ---- 3) 产品列表下沿拖动（下方按钮区自动拉伸填充） ---- */
  function productListMaxHeight(panel, header, splitter) {
    if (!panel || !panel.clientHeight) {
      return 0;
    }
    var style = global.getComputedStyle(panel);
    var padding = (parseFloat(style.paddingTop) || 0) + (parseFloat(style.paddingBottom) || 0);
    var headerHeight = header ? header.getBoundingClientRect().height : 0;
    var headerMargin = header
      ? (parseFloat(global.getComputedStyle(header).marginBottom) || 0)
      : 0;
    var splitterHeight = splitter ? splitter.getBoundingClientRect().height : 0;
    return Math.floor(panel.clientHeight - padding - headerHeight - headerMargin -
      splitterHeight - BUILD_BUTTONS_MIN);
  }

  function applyProductListHeight(height, persist) {
    var panel = el('ui-build-panel-products');
    var list = el('ui-build-product-list');
    var buttons = el('ui-build-products-actions');
    var splitter = el('ui-build-splitter-products');
    if (!panel || !list || !buttons || !splitter) {
      return;
    }
    var h = Number(height);
    if (!isFinite(h) || h <= 0) {
      /* 尚未拖动过且服务端无记忆值：保持旧版「列表 flex 吃掉剩余高度、按钮贴底」布局，
         不提前锁定高度；用户拖动时按起点实际高度固定列表，按钮区再自动拉伸填充剩余空间 */
      return;
    }
    h = Math.max(BUILD_LIST_MIN, Math.round(h));
    var max = productListMaxHeight(panel, panel.querySelector('.panel__header'), splitter);
    if (max > 0) {
      h = Math.min(h, Math.max(BUILD_LIST_MIN, max));
    }
    productLayoutState.listHeight = h;
    panel.style.setProperty('--build-list-height', h + 'px');
    panel.style.setProperty('--build-list-flex', '0 0 auto');
    panel.style.setProperty('--build-buttons-flex', '1 1 0');
    if (persist && app().persistWebUi) {
      app().persistWebUi('buildProductListHeight', h);
    }
  }

  function startProductSplitDrag(event) {
    if (event.button !== undefined && event.button !== 0) {
      return;
    }
    var panel = el('ui-build-panel-products');
    var list = el('ui-build-product-list');
    var splitter = event.currentTarget;
    if (!panel || !list) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    if (productLayoutState.listHeight == null) {
      var measured = Math.round(list.getBoundingClientRect().height);
      if (!measured) {
        return;
      }
      productLayoutState.listHeight = measured;
    }
    var startY = Number(event.clientY) || 0;
    var startHeight = productLayoutState.listHeight;
    var maxList = productListMaxHeight(panel, panel.querySelector('.panel__header'), splitter);
    if (splitter && splitter.classList) {
      splitter.classList.add('is-active');
    }
    document.body.classList.add('is-row-resizing');
    productLayoutState.userAdjusted = true;

    function onMove(moveEvent) {
      var delta = (Number(moveEvent.clientY) || 0) - startY;
      /* 列表下沿向下拖（delta>0）列表变高、按钮区变矮；向上拖按钮区自动拉伸填充 */
      var upper = maxList > 0 ? Math.max(BUILD_LIST_MIN, maxList) : Infinity;
      var next = clampLayoutNumber(startHeight + delta, BUILD_LIST_MIN, upper);
      applyProductListHeight(next, false);
    }

    function onUp() {
      document.removeEventListener('pointermove', onMove, false);
      document.removeEventListener('pointerup', onUp, false);
      document.removeEventListener('pointercancel', onUp, false);
      document.body.classList.remove('is-row-resizing');
      if (splitter && splitter.classList) {
        splitter.classList.remove('is-active');
      }
      if (productLayoutState.listHeight && app().persistWebUi) {
        app().persistWebUi('buildProductListHeight', productLayoutState.listHeight);
      }
    }

    document.addEventListener('pointermove', onMove, false);
    document.addEventListener('pointerup', onUp, false);
    document.addEventListener('pointercancel', onUp, false);
  }

  function ensureProductResize() {
    var panel = el('ui-build-panel-products');
    var splitter = el('ui-build-splitter-products');
    if (!panel || !splitter) {
      return;
    }
    if (!productLayoutState.userAdjusted) {
      var saved = savedWebUiNumber('buildProductListHeight');
      if (saved) {
        productLayoutState.listHeight = saved;
      }
    }
    if (splitter.getAttribute('data-product-resize-wired') !== '1') {
      splitter.setAttribute('data-product-resize-wired', '1');
      splitter.addEventListener('pointerdown', startProductSplitDrag, false);
      splitter.addEventListener('keydown', function (event) {
        if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') {
          return;
        }
        event.preventDefault();
        if (productLayoutState.listHeight == null) {
          var list = el('ui-build-product-list');
          var measured = list ? Math.round(list.getBoundingClientRect().height) : 0;
          if (!measured) {
            return;
          }
          productLayoutState.listHeight = measured;
        }
        var step = event.shiftKey ? 40 : 12;
        /* 列表下沿：↑ = 列表变矮（按钮区增高），↓ = 列表变高 */
        var delta = event.key === 'ArrowUp' ? -step : step;
        productLayoutState.userAdjusted = true;
        applyProductListHeight(productLayoutState.listHeight + delta, true);
      }, false);
    }
    applyProductListHeight(productLayoutState.listHeight, false);
  }

  function render() {
    renderProducts();
    renderEntries();
    renderEntryNote();
    renderElfSelect();
    renderProbe();
    renderPacket(false);
    updateDeleteVariantButton();
    ensureLayoutResize();
    ensureLogResize();
  }

  /* ---------------- 选择（产品 / 构建目标） ---------------- */
  function applySelectionResult(res, options) {
    if (!res || typeof res !== 'object') {
      return;
    }
    var st = stateApi.get();
    if (res.product && res.product !== st.selectedProductId) {
      return; /* 过期响应：用户已切到别的产品 */
    }
    var product = currentProduct();
    var elfs = Array.isArray(res.elfs) ? res.elfs : [];
    var entry = currentEntry();
    if (entry && elfs.length) {
      entry.elfs = elfs;
    }
    if ((!st.entries || !st.entries.length) && Array.isArray(res.entries) && !isMock()) {
      st.entries = res.entries;
    }
    st.elfs = elfs;
    /* 保留用户已选产物；旧的已不存在时才采用后端返回的 elf（通常是最新）或首个 */
    st.selectedElf = pickElf(st.selectedElf, elfs, res.elf || '');
    if (Array.isArray(res.generated_presets)) {
      st.generatedPresets = res.generated_presets;
    }
    if (res.debug && typeof res.debug === 'object') {
      st.probe = probeFromDebugObject(res.debug);
    }
    if (res.product && product) {
      st.serverState = st.serverState || {};
      st.serverState.entries = st.serverState.entries || {};
      if (res.preset) {
        st.serverState.entries[res.product] = res.preset;
      }
    }
    render();
    if (app().renderAll) {
      app().renderAll();
    }
    if (app().updateControls) {
      app().updateControls();
    }
  }

  function selectProduct(productId) {
    var st = stateApi.get();
    var product = null;
    (st.products || []).forEach(function (item) {
      if (item.id === productId) {
        product = item;
      }
    });
    if (!product) {
      return;
    }
    var entries = product.entries || [];
    if (isMock()) {
      st.selectedProductId = product.id;
      st.entries = entries;
      st.selectedPreset = entries[0] ? entries[0].preset : '';
      st.selectedPresets = st.selectedPreset ? [st.selectedPreset] : [];
      st.entryAnchor = entries.length ? 0 : -1;
      st.elfs = product.elfs || [];
      st.selectedElf = pickElf('', st.elfs, '');
      st.probe = mockProbe(product);
      st.generatedPresets = [];
      render();
      if (app().renderAll) {
        app().renderAll();
      }
      if (app().updateControls) {
        app().updateControls();
      }
      return;
    }

    var wanted = (st.serverState && st.serverState.entries && st.serverState.entries[product.id]) || '';
    var entry = entryFor(product, wanted) || entries[0] || null;
    var preset = entry ? entry.preset : '';
    st.selectedProductId = product.id;
    st.entries = entries;
    st.selectedPreset = preset;
    st.selectedPresets = preset ? [preset] : [];
    st.entryAnchor = entry ? entries.indexOf(entry) : -1;
    st.elfs = entry && entry.elfs ? entry.elfs : [];
    st.selectedElf = pickElf('', st.elfs, '');
    st.generatedPresets = [];
    st.probe = probeFallback(product, preset);
    render();
    if (app().renderAll) {
      app().renderAll();
    }
    if (app().updateControls) {
      app().updateControls();
    }

    var seq = ++selectionSeq;
    probeSeq += 1;
    api().call('selection.set', { product: product.id, preset: preset || null }).then(function (res) {
      if (seq !== selectionSeq) {
        return;
      }
      applySelectionResult(res);
    }, function (err) {
      if (seq !== selectionSeq) {
        return;
      }
      if (app().showError) {
        app().showError(err);
      }
    });
  }

  function selectEntry(preset, modifiers) {
    var st = stateApi.get();
    if (!preset) {
      return;
    }
    var entries = st.entries || [];
    var index = -1;
    for (var i = 0; i < entries.length; i += 1) {
      if (entries[i].preset === preset) {
        index = i;
        break;
      }
    }
    if (index < 0) {
      return;
    }
    if (isMock()) {
      st.selectedPreset = preset;
      st.selectedPresets = [preset];
      st.entryAnchor = index;
      render();
      if (app().renderAll) {
        app().renderAll();
      }
      if (app().updateControls) {
        app().updateControls();
      }
      return;
    }
    var ctrl = !!(modifiers && (modifiers.ctrlKey || modifiers.metaKey));
    var shift = !!(modifiers && modifiers.shiftKey);
    var current = (st.selectedPresets || []).slice();
    var next = [];
    if (shift && typeof st.entryAnchor === 'number' && st.entryAnchor >= 0 &&
      st.entryAnchor < entries.length) {
      var start = Math.min(st.entryAnchor, index);
      var end = Math.max(st.entryAnchor, index);
      for (var k = start; k <= end; k += 1) {
        next.push(entries[k].preset);
      }
    } else if (ctrl) {
      next = current.slice();
      var existing = next.indexOf(preset);
      if (existing >= 0) {
        next.splice(existing, 1);
      } else {
        next.push(preset);
      }
    } else {
      next = [preset];
    }
    var oldPrimary = st.selectedPreset;
    st.selectedPresets = next;
    st.selectedPreset = next.indexOf(preset) >= 0 ? preset : (next[0] || '');
    st.entryAnchor = index;
    var primaryChanged = st.selectedPreset !== oldPrimary;
    var product = currentProduct();
    if (primaryChanged || !st.elfs || !st.elfs.length) {
      var entry = currentEntry();
      st.elfs = entry && entry.elfs ? entry.elfs : [];
      st.selectedElf = pickElf(st.selectedElf, st.elfs, '');
      if (product) {
        st.probe = probeFallback(product, st.selectedPreset);
      }
    }
    render();
    if (app().renderAll) {
      app().renderAll();
    }
    if (app().updateControls) {
      app().updateControls();
    }
    if (!primaryChanged || !st.selectedPreset) {
      return;
    }
    var seq = ++selectionSeq;
    probeSeq += 1;
    api().call('selection.set', {
      product: st.selectedProductId,
      preset: st.selectedPreset
    }).then(function (res) {
      if (seq !== selectionSeq) {
        return;
      }
      applySelectionResult(res);
    }, function (err) {
      if (seq !== selectionSeq) {
        return;
      }
      if (app().showError) {
        app().showError(err);
      }
    });
  }

  /* ---------------- 探针设置保存（/api/selection） ---------------- */
  function readProbeFromInputs() {
    var speed = Number((el('ui-build-probe-speed') || {}).value);
    if (!isFinite(speed) || speed <= 0) {
      speed = 1000;
    }
    return {
      interface: String((el('ui-build-probe-interface') || {}).value || '').trim(),
      transport: String((el('ui-build-probe-transport') || {}).value || 'swd').trim(),
      target: String((el('ui-build-probe-target') || {}).value || '').trim(),
      speed: speed,
      verify: !!(el('ui-build-probe-verify') || {}).checked,
      erase: !!(el('ui-build-probe-erase') || {}).checked
    };
  }

  function onProbeChange() {
    var st = stateApi.get();
    st.probe = readProbeFromInputs();
    if (isMock()) {
      return;
    }
    if (!st.selectedProductId || !st.selectedPreset) {
      return;
    }
    var seq = ++probeSeq;
    var payload = {
      product: st.selectedProductId,
      preset: st.selectedPreset,
      debug: {
        interface: st.probe.interface,
        transport: st.probe.transport,
        target: st.probe.target,
        speedKHz: st.probe.speed,
        verify: !!st.probe.verify,
        erase: !!st.probe.erase
      }
    };
    api().call('selection.set', payload).then(function (res) {
      if (seq !== probeSeq) {
        return; /* 已有更新的编辑，忽略旧响应 */
      }
      applySelectionResult(res);
    }, function (err) {
      if (seq !== probeSeq) {
        return;
      }
      if (app().showError) {
        app().showError(err);
      }
    });
  }

  /* ---------------- 产物投递设置（/api/settings） ---------------- */
  function applyPacketSettings(settings) {
    if (!settings || typeof settings !== 'object') {
      return;
    }
    var st = stateApi.get();
    st.settings = settings;
    var cfg = settings.firmware_packet;
    if (cfg && typeof cfg === 'object') {
      st.packet.enabled = cfg.enabled === undefined ? true : !!cfg.enabled;
      st.packet.root = cfg.root ? String(cfg.root) : '';
      st.packet.effectiveRoot = cfg.effective_root ? String(cfg.effective_root) : '';
    }
  }

  function savePacket(options) {
    var opts = options || {};
    var st = stateApi.get();
    if (isMock()) {
      renderPacket(true);
      return Promise.resolve(null);
    }
    var payload = {
      firmware_packet: {
        enabled: !!st.packet.enabled,
        root: String(st.packet.root == null ? '' : st.packet.root)
      }
    };
    return api().call('settings.set', payload).then(function (res) {
      if (res && res.settings) {
        applyPacketSettings(res.settings);
      }
      renderPacket(true);
      if (opts.notify) {
        UI.toast('success', t('common.saved'));
      }
      return res;
    }, function (err) {
      if (app().showError) {
        app().showError(err);
      }
      renderPacket(true);
      return null;
    });
  }

  function onPacketEnabledChange() {
    var st = stateApi.get();
    var box = el('ui-build-packet-enabled');
    st.packet.enabled = !!(box && box.checked);
    savePacket({ notify: false });
  }

  function onPacketRootChange() {
    var st = stateApi.get();
    var input = el('ui-build-packet-root');
    st.packet.root = String(input && input.value != null ? input.value : '').trim();
    savePacket({ notify: false });
  }

  function resetPacketRoot() {
    var st = stateApi.get();
    if (isMock()) {
      st.packet.root = '..\\firmware_packet';
      renderPacket(true);
      UI.toast('info', t('common.phase1.placeholder'));
      return;
    }
    st.packet.root = '';
    renderPacket(true);
    savePacket({ notify: true });
  }

  /* ---------------- ELF 刷新 ---------------- */
  function refreshElfs() {
    if (isMock()) {
      UI.toast('info', t('common.phase1.placeholder'));
      return;
    }
    if (app().refreshBootstrap) {
      app().refreshBootstrap({ preserveSelection: true, reason: 'elf_refresh' }).catch(function (err) {
        if (app().showError) {
          app().showError(err);
        }
      });
    }
  }

  /* ---------------- 操作按钮 ---------------- */
  function jobOptions() {
    var st = stateApi.get();
    var s = st.settings && st.settings.firmware_packet ? st.settings.firmware_packet : null;
    var effRoot = (s && s.effective_root) ? s.effective_root : (st.packet.root || null);
    var speed = Number(st.probe.speed);
    if (!isFinite(speed) || speed <= 0) {
      speed = 1000;
    }
    return {
      elf: st.selectedElf || null,
      verify: !!st.probe.verify,
      erase: !!st.probe.erase,
      interface: String(st.probe.interface || '').trim(),
      transport: String(st.probe.transport || '').trim(),
      target: String(st.probe.target || '').trim(),
      speed_khz: speed,
      packet_enabled: !!st.packet.enabled,
      packet_root: effRoot
    };
  }

  function submitJob(kind) {
    var st = stateApi.get();
    var seq = ++jobRequestSeq;
    var prepare = kind === 'clean' ? Promise.resolve() :
      app().ensureSettings().catch(function () { return null; });
    prepare.then(function () {
      if (st.sessionLost || st.tokenMissing) {
        return;
      }
      var payload = {
        kind: kind,
        product: st.selectedProductId,
        preset: st.selectedPreset
      };
      if (kind !== 'clean') {
        payload.options = jobOptions();
      }
      return api().call('jobs.start', payload).then(function (res) {
        if (seq !== jobRequestSeq) {
          return;
        }
        var jobId = res && res.job_id ? res.job_id : '';
        if (jobId && st.lastFinishedJobId === jobId) {
          return; /* 极快的任务可能在响应返回前已收到 job_done，避免把 busy 重新置起 */
        }
        st.busy = true;
        st.currentJob = {
          job_id: jobId,
          kind: kind,
          product: st.selectedProductId,
          preset: st.selectedPreset,
          started_at: res && res.started_at ? res.started_at : 0,
          log_file: res && res.log_file ? res.log_file : ''
        };
        st.status.text = tf('status.jobRunning', { title: t('build.job.title.' + kind) });
        st.status.textKey = '';
        if (app().updateControls) {
          app().updateControls();
        }
        if (app().renderStatus) {
          app().renderStatus();
        }
      }, function (err) {
        if (seq !== jobRequestSeq) {
          return;
        }
        if (err && err.code === 'busy') {
          UI.toast('info', t('build.jobs.busy'));
          if (app().localLog) {
            app().localLog(t('build.jobs.busy'), 'warn');
          }
          return;
        }
        if (err && err.code === 'no_target') {
          UI.toast('info', t('build.jobs.noTarget'));
          return;
        }
        if (app().showError) {
          app().showError(err);
        }
      });
    });
  }

  function runJob(kind) {
    var st = stateApi.get();
    if (isMock()) {
      api().call('jobs.start', { kind: kind });
      UI.toast('info', t('common.phase1.placeholder'));
      return;
    }
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    if (st.busy) {
      UI.toast('info', t('build.jobs.busy'));
      return;
    }
    if (!st.selectedProductId || !st.selectedPreset) {
      UI.toast('info', t('build.jobs.noTarget'));
      return;
    }
    if (kind === 'clean') {
      var entry = currentEntry();
      var folder = entry && entry.binary_dir ? entry.binary_dir : '-';
      app().confirm(t('build.jobs.cleanTitle'), tf('build.jobs.cleanConfirm', { folder: folder }))
        .then(function (ok) {
          if (ok) {
            submitJob('clean');
          }
        });
      return;
    }
    submitJob(kind);
  }

  function stopJob() {
    var st = stateApi.get();
    if (isMock()) {
      api().call('jobs.cancel', {});
      UI.toast('info', t('common.phase1.placeholder'));
      return;
    }
    if (st.sessionLost || st.tokenMissing) {
      return;
    }
    var jobReq = api().call('jobs.cancel', {}).catch(function (err) {
      return { __error: err };
    });
    var tcReq = api().call('toolchain.cancel', {}).catch(function (err) {
      return { __error: err };
    });
    Promise.all([jobReq, tcReq]).then(function (results) {
      var jr = results[0] || {};
      var tr = results[1] || {};
      var err = jr.__error || tr.__error || null;
      var acted = !!(jr.had_job || jr.killed || tr.requested || tr.installing ||
        st.busy || st.installing);
      if (acted) {
        if (app().localLog) {
          app().localLog(t('build.jobs.stopDone'), 'warn');
        }
        UI.toast('warn', t('build.jobs.stopDone'));
      } else {
        if (app().localLog) {
          app().localLog(t('build.jobs.stopNone'), 'info');
        }
        UI.toast('info', t('build.jobs.stopNone'));
      }
      if (err && app().showError) {
        app().showError(err);
      }
    });
  }

  global.BotyardViews = global.BotyardViews || {};
  global.BotyardViews.build = {
    render: render,
    selectProduct: selectProduct,
    selectEntry: selectEntry,
    onProbeChange: onProbeChange,
    onPacketEnabledChange: onPacketEnabledChange,
    onPacketRootChange: onPacketRootChange,
    resetPacketRoot: resetPacketRoot,
    savePacket: savePacket,
    applyPacketSettings: applyPacketSettings,
    refreshElfs: refreshElfs,
    runJob: runJob,
    stopJob: stopJob,
    updateDeleteVariantButton: updateDeleteVariantButton
  };
}(window));
