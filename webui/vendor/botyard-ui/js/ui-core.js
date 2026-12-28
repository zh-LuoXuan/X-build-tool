/* ==========================================================================
   Botyard UI Common - 共享前端工具（js/ui-core.js）
   --------------------------------------------------------------------------
   设计约束：
     - 经典 <script>（不用 ES module），可直接通过 file:// 打开；不使用 fetch / localStorage；
     - 不包含任何业务逻辑、后端地址或 build-gui / EtherCAT Master 业务字段；
     - 不写死任何颜色（动态数值通过 CSS 自定义属性设置，如 --progress）；
     - 所有数据/动作由各工具在页面脚本中注册（BotyardUI.registerActions / setLabels）。

   对外 API 见文件末尾 window.BotyardUI，详细约定见 docs/BOTYARD-WEB-UI-SPEC.md。
   ========================================================================== */
(function (global) {
  'use strict';

  var VERSION = '0.1.0';
  var actions = Object.create(null);
  var shortcuts = [];
  var labels = Object.create(null);
  var eventsBound = false;
  var LOG_LEVELS = { err: true, warn: true, ok: true, cmd: true, info: true, out: true };

  /* ---------------- 基础查询 ---------------- */
  function byId(id) {
    return document.getElementById(String(id));
  }

  function ui(name) {
    return document.querySelector('[data-ui="' + String(name) + '"]');
  }

  function qsa(selector, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(selector));
  }

  /* ---------------- data-action 动作注册与事件委托 ---------------- */
  function registerAction(name, handler) {
    if (typeof name !== 'string' || !name) {
      throw new Error('[BotyardUI] registerAction 需要一个非空动作名');
    }
    if (typeof handler !== 'function') {
      throw new Error('[BotyardUI] registerAction("' + name + '") 需要处理函数');
    }
    actions[name] = handler;
    return handler;
  }

  function registerActions(map) {
    if (!map || typeof map !== 'object') {
      throw new Error('[BotyardUI] registerActions 需要动作对象');
    }
    Object.keys(map).forEach(function (name) {
      registerAction(name, map[name]);
    });
    return map;
  }

  function getAction(name) {
    return actions[name] || null;
  }

  function dispatch(name, context) {
    var handler = actions[name];
    if (typeof handler !== 'function') {
      return false;
    }
    var payload = context || {};
    payload.action = name;
    handler(payload);
    return true;
  }

  function findActionElement(target) {
    var el = target;
    while (el && el.nodeType === 1) {
      if (el.hasAttribute && el.hasAttribute('data-action')) {
        return el;
      }
      el = el.parentElement;
    }
    return null;
  }

  function runActionElement(el, event) {
    if (!el || el.disabled) {
      return false;
    }
    var name = el.getAttribute('data-action');
    var handler = actions[name];
    if (typeof handler !== 'function') {
      if (global.console && console.warn) {
        console.warn('[BotyardUI] 未注册的 data-action: ' + name);
      }
      return false;
    }
    handler({ action: name, element: el, event: event });
    return true;
  }

  function onClick(event) {
    var el = findActionElement(event.target);
    if (!el) {
      return;
    }
    runActionElement(el, event);
  }

  /* ---------------- 快捷键（白名单：F1-F12 与 Ctrl/Alt/Shift 组合） ---------------- */
  function parseCombo(combo) {
    var spec = { key: '', ctrl: false, alt: false, shift: false };
    String(combo || '').split('+').forEach(function (part) {
      var token = part.trim();
      if (!token) {
        return;
      }
      var lower = token.toLowerCase();
      if (lower === 'ctrl' || lower === 'control') {
        spec.ctrl = true;
      } else if (lower === 'alt') {
        spec.alt = true;
      } else if (lower === 'shift') {
        spec.shift = true;
      } else {
        spec.key = lower;
      }
    });
    return spec;
  }

  function matchShortcut(combo, event) {
    var spec = parseCombo(combo);
    if (!spec.key || !event) {
      return false;
    }
    var key = String(event.key || '').toLowerCase();
    if (key !== spec.key) {
      return false;
    }
    if (!!event.ctrlKey !== spec.ctrl) {
      return false;
    }
    if (!!event.altKey !== spec.alt) {
      return false;
    }
    if (!!event.shiftKey !== spec.shift) {
      return false;
    }
    return true;
  }

  function registerShortcut(combo, actionName) {
    if (typeof combo !== 'string' || !combo || typeof actionName !== 'string' || !actionName) {
      throw new Error('[BotyardUI] registerShortcut 需要 (组合键, 动作名)');
    }
    shortcuts.push({ combo: combo, action: actionName });
    return shortcuts[shortcuts.length - 1];
  }

  function isEditingTarget(target) {
    if (!target || target.nodeType !== 1) {
      return false;
    }
    var tag = String(target.tagName || '').toLowerCase();
    return tag === 'input' || tag === 'textarea' || tag === 'select' || target.isContentEditable === true;
  }

  function onKeydown(event) {
    if (event.defaultPrevented) {
      return;
    }
    var editing = isEditingTarget(event.target);
    if (!editing && (event.key === 'Enter' || event.key === ' ')) {
      var el = findActionElement(event.target);
      var tag = el && el.tagName ? String(el.tagName).toLowerCase() : '';
      if (el && tag !== 'button' && tag !== 'a' && tag !== 'input') {
        if (runActionElement(el, event)) {
          event.preventDefault();
          return;
        }
      }
    }
    if (editing) {
      return;
    }
    for (var i = 0; i < shortcuts.length; i += 1) {
      var item = shortcuts[i];
      if (matchShortcut(item.combo, event)) {
        if (typeof actions[item.action] === 'function') {
          event.preventDefault();
          dispatch(item.action, { shortcut: item.combo, event: event });
          return;
        }
      }
    }
  }

  /* ---------------- 文案 labels ---------------- */
  function setLabels(map) {
    labels = Object.create(null);
    if (map && typeof map === 'object') {
      Object.keys(map).forEach(function (key) {
        labels[key] = map[key];
      });
    }
    applyLabels(document);
    return labels;
  }

  function hasLabel(key) {
    return Object.prototype.hasOwnProperty.call(labels, key);
  }

  function labelText(key) {
    return hasLabel(key) ? String(labels[key]) : String(key);
  }

  function applyLabels(root) {
    var scope = root || document;
    qsa('[data-i18n]', scope).forEach(function (el) {
      var key = el.getAttribute('data-i18n');
      if (hasLabel(key)) {
        el.textContent = labels[key];
      }
    });
    ['placeholder', 'title', 'aria-label'].forEach(function (attr) {
      var selector = '[data-i18n-' + attr + ']';
      qsa(selector, scope).forEach(function (el) {
        var key = el.getAttribute('data-i18n-' + attr);
        if (hasLabel(key)) {
          el.setAttribute(attr, labels[key]);
        }
      });
    });
  }

  /* ---------------- 通用组件辅助 ---------------- */
  function resolveElement(target) {
    if (!target) {
      return null;
    }
    if (typeof target === 'string') {
      return byId(target);
    }
    return target;
  }

  function toast(kind, text, options) {
    var opts = options || {};
    var stack = document.querySelector('[data-ui="common.toast.stack"]');
    if (!stack) {
      return null;
    }
    var kindMap = { info: true, success: true, warn: true, error: true };
    var k = kindMap[kind] ? kind : 'info';
    var node = document.createElement('div');
    node.className = 'ui-toast ui-toast--' + k;
    node.setAttribute('role', k === 'error' ? 'alert' : 'status');
    var span = document.createElement('span');
    span.className = 'ui-toast__text';
    span.textContent = String(text == null ? '' : text);
    node.appendChild(span);
    stack.appendChild(node);
    var ttl = typeof opts.timeout === 'number' ? opts.timeout : 3200;
    if (ttl > 0) {
      setTimeout(function () {
        if (node.parentNode) {
          node.parentNode.removeChild(node);
        }
      }, ttl);
    }
    return node;
  }

  function openDialog(target) {
    var dlg = resolveElement(target);
    if (!dlg) {
      return false;
    }
    if (typeof dlg.showModal === 'function') {
      if (!dlg.open) {
        try {
          dlg.showModal();
        } catch (err) {
          dlg.setAttribute('open', '');
        }
      }
    } else {
      dlg.setAttribute('open', '');
    }
    return true;
  }

  function closeDialog(target) {
    var dlg = resolveElement(target);
    if (!dlg) {
      return false;
    }
    if (typeof dlg.close === 'function') {
      if (dlg.open) {
        dlg.close();
      }
    } else {
      dlg.removeAttribute('open');
    }
    return true;
  }

  function setProgress(target, percent, indeterminate) {
    var el = resolveElement(target);
    if (!el) {
      return false;
    }
    var track = el;
    if (!(el.classList && el.classList.contains('ui-progress'))) {
      track = (el.querySelector && el.querySelector('.ui-progress')) || el;
    }
    if (indeterminate) {
      track.classList.add('ui-progress--indeterminate');
      track.removeAttribute('aria-valuenow');
      return true;
    }
    track.classList.remove('ui-progress--indeterminate');
    var value = Number(percent);
    if (!isFinite(value)) {
      value = 0;
    }
    value = Math.max(0, Math.min(100, Math.round(value)));
    track.style.setProperty('--progress', value + '%');
    track.setAttribute('aria-valuenow', String(value));
    return true;
  }

  /* ---------------- 日志面板辅助 ---------------- */
  function pad2(n) {
    return n < 10 ? '0' + n : String(n);
  }

  function nowTime() {
    var d = new Date();
    return pad2(d.getHours()) + ':' + pad2(d.getMinutes()) + ':' + pad2(d.getSeconds());
  }

  function appendLog(target, level, text, options) {
    var el = resolveElement(target);
    if (!el) {
      return null;
    }
    var opts = options || {};
    var lv = LOG_LEVELS[level] ? level : 'info';
    var line = document.createElement('div');
    line.className = 'log-line log-' + lv;
    var time = document.createElement('span');
    time.className = 'log-time';
    time.textContent = opts.time ? String(opts.time) : nowTime();
    var body = document.createElement('span');
    body.className = 'log-text';
    body.textContent = String(text == null ? '' : text);
    line.appendChild(time);
    line.appendChild(body);
    el.appendChild(line);
    var maxLines = typeof opts.maxLines === 'number' ? opts.maxLines : 2000;
    if (maxLines > 0) {
      while (el.children.length > maxLines) {
        el.removeChild(el.firstChild);
      }
    }
    if (opts.autoScroll !== false) {
      el.scrollTop = el.scrollHeight;
    }
    return line;
  }

  function clearLog(target) {
    var el = resolveElement(target);
    if (!el) {
      return false;
    }
    el.textContent = '';
    return true;
  }

  function getLogText(target) {
    var el = resolveElement(target);
    if (!el) {
      return '';
    }
    var lines = qsa('.log-line', el);
    return lines.map(function (line) {
      var timeEl = line.querySelector('.log-time');
      var textEl = line.querySelector('.log-text');
      return (timeEl ? timeEl.textContent + ' ' : '') + (textEl ? textEl.textContent : line.textContent);
    }).join('\n');
  }

  /* ---------------- 剪贴板（带 file:// 回退，不发网络请求） ---------------- */
  function legacyCopy(value) {
    try {
      var ta = document.createElement('textarea');
      ta.value = value;
      ta.setAttribute('readonly', '');
      ta.className = 'ui-sr-only';
      document.body.appendChild(ta);
      ta.select();
      var ok = false;
      try {
        ok = document.execCommand('copy');
      } catch (err) {
        ok = false;
      }
      document.body.removeChild(ta);
      return ok;
    } catch (err2) {
      return false;
    }
  }

  function copyText(text) {
    var value = String(text == null ? '' : text);
    if (global.navigator && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      return navigator.clipboard.writeText(value).then(function () {
        return true;
      }, function () {
        return legacyCopy(value);
      });
    }
    return Promise.resolve(legacyCopy(value));
  }

  /* ---------------- 元素注册收集（调试/测试辅助） ---------------- */
  function collectElements(root) {
    var scope = root || document;
    var byIdMap = {};
    var byUiMap = {};
    qsa('[id]', scope).forEach(function (el) {
      byIdMap[el.id] = el;
    });
    qsa('[data-ui]', scope).forEach(function (el) {
      var key = el.getAttribute('data-ui');
      if (!byUiMap[key]) {
        byUiMap[key] = [];
      }
      byUiMap[key].push(el);
    });
    return { byId: byIdMap, byUi: byUiMap };
  }

  /* ---------------- 初始化与自动事件绑定 ---------------- */
  function bindEvents() {
    if (eventsBound) {
      return;
    }
    eventsBound = true;
    document.addEventListener('click', onClick, false);
    document.addEventListener('keydown', onKeydown, false);
  }

  function ready(fn) {
    bindEvents();
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', function () {
        bindEvents();
        if (typeof fn === 'function') {
          fn();
        }
      }, false);
    } else if (typeof fn === 'function') {
      fn();
    }
  }

  function init(options) {
    var opts = options || {};
    if (opts.actions) {
      registerActions(opts.actions);
    }
    if (opts.shortcuts) {
      Object.keys(opts.shortcuts).forEach(function (combo) {
        registerShortcut(combo, opts.shortcuts[combo]);
      });
    }
    if (opts.labels) {
      setLabels(opts.labels);
    }
    bindEvents();
    applyLabels(document);
    return api;
  }

  var api = {
    version: VERSION,
    byId: byId,
    ui: ui,
    qsa: qsa,
    registerAction: registerAction,
    registerActions: registerActions,
    getAction: getAction,
    dispatch: dispatch,
    setLabels: setLabels,
    applyLabels: applyLabels,
    labelText: labelText,
    toast: toast,
    openDialog: openDialog,
    closeDialog: closeDialog,
    setProgress: setProgress,
    appendLog: appendLog,
    clearLog: clearLog,
    getLogText: getLogText,
    copyText: copyText,
    registerShortcut: registerShortcut,
    matchShortcut: matchShortcut,
    collectElements: collectElements,
    bindEvents: bindEvents,
    ready: ready,
    init: init
  };

  global.BotyardUI = api;

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bindEvents, false);
  } else {
    bindEvents();
  }
}(window));
