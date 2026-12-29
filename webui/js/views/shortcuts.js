/* ==========================================================================
   build-gui 快捷键视图（webui/js/views/shortcuts.js）
   --------------------------------------------------------------------------
   职责（契约 7.5 / 3.1.4；对应旧 Tk shortcuts_ui.py + ui.py:1421-1460）：
     - 动作清单沿用 shortcuts.ACTIONS（8 个动作）与状态键 `shortcuts`；
     - 按键捕获：点「设置…」后按下按键（Esc 取消）；捕获时忽略纯修饰键，
       归一化规则与后端 shortcuts.normalize_key 一致（Control → Shift → Alt，
       单字母大写）；前端校验规则与 shortcuts.allowed 一致
       （F1–F12 或带 Ctrl/Alt 组合；F2/F3 与常用 Ctrl 键保留）；
     - 冲突：与其它动作重复时先询问，确认后旧动作解除绑定；
     - 清除 / 全部清除；持久化走 POST /api/settings {shortcuts}；
       后端返回 409 shortcut_conflict 时询问后带 conflicts:"overwrite" 重发；
     - 浏览器保留键（F5/F11/F12、Ctrl+W/T/N/L、Alt+F4）保存时提示
       「Web 版可能无法拦截」；
     - 全局触发：非输入控件聚焦、无打开模态、页面有焦点时匹配映射；stop 直接
       调 app.stopJob()；其它动作在 busy 时不触发；其余调用 app.runJob(action)。
   预览模式：使用 mock 快捷键表，本地捕获/清除可用，持久化给占位提示。
   文案一律来自 labels 键。
   ========================================================================== */
(function (global) {
  'use strict';

  var UI = global.BotyardUI;
  var stateApi = global.BotyardState;

  var ACTIONS = [
    { action: 'configure', labelKey: 'shortcuts.action.configure' },
    { action: 'compile', labelKey: 'shortcuts.action.compile' },
    { action: 'flash', labelKey: 'shortcuts.action.flash' },
    { action: 'debug', labelKey: 'shortcuts.action.debug' },
    { action: 'compile_flash', labelKey: 'shortcuts.action.compile_flash' },
    { action: 'debug_all', labelKey: 'shortcuts.action.compile_flash_debug' },
    { action: 'test', labelKey: 'shortcuts.action.test' },
    { action: 'stop', labelKey: 'shortcuts.action.stop' }
  ];

  var DEFAULT_RESERVED = [
    'F2', 'F3', '<Control-s>', '<Control-c>', '<Control-x>', '<Control-v>',
    '<Control-f>', '<Control-a>', '<Control-z>', '<Control-y>'
  ];

  var MODIFIER_KEYS = {
    'Control': true, 'Shift': true, 'Alt': true, 'Meta': true, 'OS': true,
    'AltGraph': true, 'CapsLock': true, 'NumLock': true, 'ScrollLock': true
  };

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

  function sc() {
    var st = stateApi.get();
    if (!st.shortcutsMapping || typeof st.shortcutsMapping !== 'object') {
      st.shortcutsMapping = {};
    }
    if (!Array.isArray(st.shortcutsReserved) || !st.shortcutsReserved.length) {
      st.shortcutsReserved = DEFAULT_RESERVED.slice();
    }
    if (typeof st.shortcutsCapture !== 'string') {
      st.shortcutsCapture = '';
    }
    if (typeof st.shortcutsStatus !== 'string') {
      st.shortcutsStatus = '';
    }
    if (typeof st.shortcutsCaptureError !== 'string') {
      st.shortcutsCaptureError = '';
    }
    if (!Array.isArray(st.shortcutsRows)) {
      st.shortcutsRows = [];
    }
    return st;
  }

  function labelForAction(action) {
    for (var i = 0; i < ACTIONS.length; i += 1) {
      if (ACTIONS[i].action === action) {
        return t(ACTIONS[i].labelKey);
      }
    }
    return action;
  }

  function labelKeyForAction(action) {
    for (var i = 0; i < ACTIONS.length; i += 1) {
      if (ACTIONS[i].action === action) {
        return ACTIONS[i].labelKey;
      }
    }
    return action;
  }

  /* 归一化：与 buildgui/shortcuts.normalize_key 等价 */
  function normalizeKey(keysym, ctrl, alt, shift) {
    if (!keysym || MODIFIER_KEYS[keysym]) {
      return '';
    }
    var parts = [];
    if (ctrl) {
      parts.push('Control');
    }
    if (shift) {
      parts.push('Shift');
    }
    if (alt) {
      parts.push('Alt');
    }
    var key = keysym;
    if (key.length === 1 && /[a-z]/i.test(key)) {
      key = key.toUpperCase();
    }
    if (parts.length) {
      return '<' + parts.concat([key]).join('-') + '>';
    }
    return key;
  }

  function normalizeEvent(event) {
    if (!event) {
      return '';
    }
    var key = String(event.key || '');
    if (!key || MODIFIER_KEYS[key]) {
      return '';
    }
    if (key === ' ') {
      key = 'Space';
    }
    return normalizeKey(key, !!event.ctrlKey, !!event.altKey, !!event.shiftKey);
  }

  function coreKey(sequence) {
    if (sequence.charAt(0) === '<' && sequence.charAt(sequence.length - 1) === '>') {
      var parts = sequence.slice(1, -1).split('-');
      return parts[parts.length - 1];
    }
    return sequence;
  }

  function hasModifier(sequence) {
    return sequence.charAt(0) === '<' && sequence.indexOf('-') >= 0;
  }

  function reservedSet() {
    var set = {};
    (sc().shortcutsReserved || []).forEach(function (seq) {
      set[String(seq).toLowerCase()] = true;
    });
    DEFAULT_RESERVED.forEach(function (seq) {
      set[String(seq).toLowerCase()] = true;
    });
    return set;
  }

  function allowed(sequence) {
    if (!sequence) {
      return t('shortcuts.error.invalid');
    }
    var reserved = reservedSet();
    if (reserved[String(sequence).toLowerCase()]) {
      return tf('shortcuts.error.reserved', { sequence: sequence });
    }
    var key = coreKey(sequence);
    if (/^F([1-9]|1[0-2])$/.test(key)) {
      return null;
    }
    if (hasModifier(sequence)) {
      return null;
    }
    return t('shortcuts.error.onlyF');
  }

  function displaySequence(sequence) {
    if (!sequence) {
      return t('shortcuts.unset');
    }
    var text = String(sequence);
    if (text.charAt(0) === '<' && text.charAt(text.length - 1) === '>') {
      var parts = text.slice(1, -1).split('-');
      parts = parts.map(function (part) {
        return part === 'Control' ? 'Ctrl' : part;
      });
      return parts.join(' + ');
    }
    return text;
  }

  function parseCombo(sequence) {
    var spec = { key: '', ctrl: false, alt: false, shift: false };
    String(sequence || '').split('+').forEach(function (part) {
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

  /* 浏览器保留键：F5/F11/F12、Ctrl+W/T/N/L、Alt+F4（保存时提示可能无法拦截） */
  function isBrowserBlocked(sequence) {
    var spec = parseCombo(sequence);
    if (!spec.key) {
      return false;
    }
    if (!spec.ctrl && !spec.alt && !spec.shift) {
      return ['f5', 'f11', 'f12'].indexOf(spec.key) >= 0;
    }
    if (spec.ctrl && !spec.alt && !spec.shift) {
      return ['w', 't', 'n', 'l'].indexOf(spec.key) >= 0;
    }
    if (spec.alt && !spec.ctrl && !spec.shift) {
      return spec.key === 'f4';
    }
    return false;
  }

  /* ---------------- 映射同步 ---------------- */
  function syncRows() {
    var st = sc();
    var mapping = st.shortcutsMapping || {};
    st.shortcutsRows = ACTIONS.map(function (item) {
      return {
        action: item.action,
        labelKey: item.labelKey,
        combo: mapping[item.action] || ''
      };
    });
    if (isMock()) {
      /* 预览兼容：把 mock 的 shortcuts 数组反映到映射（若映射还没有该动作） */
      if (Array.isArray(st.shortcuts)) {
        st.shortcuts.forEach(function (item) {
          if (item && item.key && mapping[item.key] === undefined && item.combo) {
            mapping[item.key] = item.combo;
          }
        });
        st.shortcutsRows = st.shortcutsRows.map(function (row) {
          return {
            action: row.action,
            labelKey: row.labelKey,
            combo: mapping[row.action] || row.combo || ''
          };
        });
        st.shortcuts = st.shortcutsRows.map(function (row) {
          return { actionKey: row.labelKey, key: row.action, combo: row.combo || '' };
        });
      }
    }
  }

  function syncFromServerState(serverState) {
    var st = sc();
    var mapping = serverState && serverState.shortcuts;
    if (mapping && typeof mapping === 'object' && !Array.isArray(mapping)) {
      var next = {};
      Object.keys(mapping).forEach(function (key) {
        if (typeof mapping[key] === 'string' && mapping[key]) {
          next[key] = mapping[key];
        }
      });
      st.shortcutsMapping = next;
    }
    syncRows();
    render();
  }

  function syncFromSettings(settings, reserved) {
    var st = sc();
    if (settings && typeof settings === 'object') {
      var mapping = settings.shortcuts;
      if (mapping && typeof mapping === 'object' && !Array.isArray(mapping)) {
        var next = {};
        Object.keys(mapping).forEach(function (key) {
          if (typeof mapping[key] === 'string' && mapping[key]) {
            next[key] = mapping[key];
          }
        });
        st.shortcutsMapping = next;
      }
    }
    if (Array.isArray(reserved) && reserved.length) {
      st.shortcutsReserved = reserved.slice();
    }
    syncRows();
    render();
  }

  /* ---------------- 渲染 ---------------- */
  function render() {
    var st = sc();
    syncRows();
    var body = el('ui-shortcuts-body');
    if (body) {
      body.textContent = '';
      (st.shortcutsRows || []).forEach(function (row) {
        var tr = document.createElement('tr');
        if (st.shortcutsCapture === row.action) {
          tr.classList.add('is-capturing');
        }
        tr.setAttribute('data-action-key', row.action);
        tr.appendChild(makeTd('action', t(row.labelKey)));
        tr.appendChild(makeTd('keys', displaySequence(row.combo)));
        var tdSet = document.createElement('td');
        tdSet.setAttribute('data-column', 'set');
        var setBtn = document.createElement('button');
        setBtn.type = 'button';
        setBtn.className = 'ui-btn ui-btn--sm';
        setBtn.setAttribute('data-action', 'shortcuts.set');
        setBtn.setAttribute('data-key', row.action);
        setBtn.textContent = st.shortcutsCapture === row.action ? t('shortcuts.capture.cancel') : t('shortcuts.set');
        if (st.shortcutsCapture === row.action) {
          setBtn.classList.add('is-active');
        }
        tdSet.appendChild(setBtn);
        tr.appendChild(tdSet);
        var tdClear = document.createElement('td');
        tdClear.setAttribute('data-column', 'clear');
        var clearBtn = document.createElement('button');
        clearBtn.type = 'button';
        clearBtn.className = 'ui-btn ui-btn--sm';
        clearBtn.setAttribute('data-action', 'shortcuts.clear');
        clearBtn.setAttribute('data-key', row.action);
        clearBtn.textContent = t('shortcuts.clear');
        clearBtn.disabled = !row.combo;
        tdClear.appendChild(clearBtn);
        tr.appendChild(tdClear);
        body.appendChild(tr);
      });
    }
    var hint = el('ui-shortcuts-capture-hint');
    if (hint) {
      if (st.shortcutsCapture) {
        hint.hidden = false;
        hint.textContent = st.shortcutsCaptureError || tf('shortcuts.capture.waiting', {
          action: labelForAction(st.shortcutsCapture)
        });
        hint.classList.toggle('is-error', !!st.shortcutsCaptureError);
      } else {
        hint.hidden = true;
        hint.textContent = t('shortcuts.capture.hint');
        hint.classList.remove('is-error');
      }
    }
    var status = el('ui-shortcuts-status');
    if (status) {
      setText(status, st.shortcutsStatus || '');
    }
    var blocked = !!stateApi.get().sessionLost || !!stateApi.get().tokenMissing;
    qsa('[data-action="shortcuts.set"], [data-action="shortcuts.clear"], [data-action="shortcuts.clear-all"]').forEach(function (btn) {
      btn.disabled = blocked;
    });
  }

  function makeTd(col, text) {
    var td = document.createElement('td');
    td.setAttribute('data-column', col);
    td.textContent = text == null || text === '' ? '—' : String(text);
    return td;
  }

  function open() {
    var st = sc();
    st.shortcutsCapture = '';
    st.shortcutsCaptureError = '';
    st.shortcutsStatus = '';
    UI.openDialog('ui-dlg-shortcuts');
    var server = stateApi.get().serverState;
    if (server && server.shortcuts && typeof server.shortcuts === 'object') {
      var current = {};
      Object.keys(server.shortcuts).forEach(function (key) {
        if (typeof server.shortcuts[key] === 'string' && server.shortcuts[key]) {
          current[key] = server.shortcuts[key];
        }
      });
      if (!Object.keys(st.shortcutsMapping || {}).length || !isMock()) {
        st.shortcutsMapping = current;
      }
    }
    render();
    if (isMock()) {
      return;
    }
    if (app().ensureSettings) {
      app().ensureSettings().then(function (settings) {
        syncFromSettings(settings, stateApi.get().settingsShortcutsReserved);
        /* 若后端 settings 已包含新值，覆盖映射；否则保留刚设置的本地值 */
        if (settings && settings.shortcuts && typeof settings.shortcuts === 'object') {
          var next = {};
          Object.keys(settings.shortcuts).forEach(function (key) {
            if (typeof settings.shortcuts[key] === 'string' && settings.shortcuts[key]) {
              next[key] = settings.shortcuts[key];
            }
          });
          st.shortcutsMapping = next;
          syncRows();
          render();
        }
      }).catch(function () {});
    }
  }

  /* ---------------- 捕获 ---------------- */
  function startCapture(action) {
    var st = sc();
    if (st.shortcutsCapture === action) {
      st.shortcutsCapture = '';
      st.shortcutsCaptureError = '';
      st.shortcutsStatus = t('shortcuts.capture.cancelled');
      render();
      return;
    }
    st.shortcutsCapture = action;
    st.shortcutsCaptureError = '';
    st.shortcutsStatus = '';
    render();
    var dialog = el('ui-dlg-shortcuts');
    if (dialog && typeof dialog.focus === 'function') {
      dialog.focus();
    }
  }

  function finishCapture() {
    var st = sc();
    st.shortcutsCapture = '';
    st.shortcutsCaptureError = '';
  }

  function assignSequence(action, sequence) {
    var st = sc();
    var mapping = st.shortcutsMapping || {};
    var other = null;
    Object.keys(mapping).forEach(function (key) {
      if (key !== action && String(mapping[key]).toLowerCase() === String(sequence).toLowerCase()) {
        other = key;
      }
    });
    var go = function () {
      var payload = {};
      payload[action] = sequence;
      if (other) {
        payload[other] = null;
      }
      persistMapping(payload, action, sequence, other);
    };
    if (other) {
      app().confirm(t('shortcuts.conflictTitle'), tf('shortcuts.conflictMessage', {
        sequence: displaySequence(sequence),
        other: labelForAction(other)
      })).then(function (ok) {
        if (ok) {
          go();
        } else {
          st.shortcutsStatus = t('shortcuts.capture.cancelled');
          render();
        }
      });
      return;
    }
    go();
  }

  function applyLocalMapping(payload) {
    var st = sc();
    var mapping = st.shortcutsMapping || {};
    Object.keys(payload).forEach(function (action) {
      if (payload[action] === null || payload[action] === undefined) {
        delete mapping[action];
      } else {
        mapping[action] = payload[action];
      }
    });
    st.shortcutsMapping = mapping;
    if (isMock()) {
      syncRows();
    }
  }

  function persistMapping(payload, action, sequence, other) {
    var st = sc();
    if (isMock()) {
      applyLocalMapping(payload);
      st.shortcutsStatus = tf('shortcuts.setStatus', {
        sequence: displaySequence(sequence),
        action: labelForAction(action)
      });
      UI.toast('info', t('common.phase1.placeholder'));
      render();
      return;
    }
    var settings = stateApi.get().settings;
    var reserved = stateApi.get().settingsShortcutsReserved;
    api().call('settings.set', { shortcuts: payload }).then(function (res) {
      if (res && res.settings) {
        var next = res.settings.shortcuts && typeof res.settings.shortcuts === 'object'
          ? res.settings.shortcuts : {};
        var mapping = {};
        Object.keys(next).forEach(function (key) {
          if (typeof next[key] === 'string' && next[key]) {
            mapping[key] = next[key];
          }
        });
        st.shortcutsMapping = mapping;
        if (settings) {
          settings.shortcuts = mapping;
        }
      } else {
        applyLocalMapping(payload);
      }
      if (reserved) {
        st.shortcutsReserved = reserved;
      }
      st.shortcutsStatus = tf('shortcuts.setStatus', {
        sequence: displaySequence(sequence),
        action: labelForAction(action)
      });
      if (other) {
        st.shortcutsStatus += t('common.listSep') + tf('shortcuts.tookOver', {
          action: labelForAction(other)
        });
      }
      UI.toast('success', t('common.saved'));
      if (isBrowserBlocked(sequence)) {
        UI.toast('warn', tf('shortcuts.browserBlocked', { sequence: displaySequence(sequence) }));
      }
      render();
    }, function (err) {
      if (err && err.status === 409 && err.code === 'shortcut_conflict') {
        app().confirm(t('shortcuts.conflictTitle'), err.message || t('shortcuts.conflict')).then(function (ok) {
          if (!ok) {
            st.shortcutsStatus = t('shortcuts.capture.cancelled');
            render();
            return;
          }
          var retryPayload = {};
          retryPayload[action] = sequence;
          api().call('settings.set', { shortcuts: retryPayload, conflicts: 'overwrite' }).then(function (res2) {
            if (res2 && res2.settings && res2.settings.shortcuts) {
              var mapping2 = {};
              Object.keys(res2.settings.shortcuts).forEach(function (key) {
                if (typeof res2.settings.shortcuts[key] === 'string' && res2.settings.shortcuts[key]) {
                  mapping2[key] = res2.settings.shortcuts[key];
                }
              });
              st.shortcutsMapping = mapping2;
            }
            st.shortcutsStatus = tf('shortcuts.setStatus', {
              sequence: displaySequence(sequence),
              action: labelForAction(action)
            });
            UI.toast('success', t('common.saved'));
            if (isBrowserBlocked(sequence)) {
              UI.toast('warn', tf('shortcuts.browserBlocked', { sequence: displaySequence(sequence) }));
            }
            render();
          }, function (err2) {
            st.shortcutsStatus = err2 && err2.message ? err2.message : t('shortcuts.saveFailed');
            render();
            showError(err2, 'shortcuts.saveFailed');
          });
        });
        return;
      }
      st.shortcutsStatus = err && err.message ? err.message : t('shortcuts.saveFailed');
      render();
      showError(err, 'shortcuts.saveFailed');
    });
  }

  function clearAction(action) {
    var st = sc();
    var payload = {};
    payload[action] = null;
    if (isMock()) {
      applyLocalMapping(payload);
      st.shortcutsStatus = t('shortcuts.cleared');
      render();
      return;
    }
    api().call('settings.set', { shortcuts: payload }).then(function (res) {
      if (res && res.settings && res.settings.shortcuts) {
        var mapping = {};
        Object.keys(res.settings.shortcuts).forEach(function (key) {
          if (typeof res.settings.shortcuts[key] === 'string' && res.settings.shortcuts[key]) {
            mapping[key] = res.settings.shortcuts[key];
          }
        });
        st.shortcutsMapping = mapping;
      } else {
        applyLocalMapping(payload);
      }
      st.shortcutsStatus = t('shortcuts.cleared');
      render();
    }, function (err) {
      st.shortcutsStatus = err && err.message ? err.message : t('shortcuts.saveFailed');
      render();
      showError(err, 'shortcuts.saveFailed');
    });
  }

  function clearAll() {
    var st = sc();
    var mapping = st.shortcutsMapping || {};
    var keys = Object.keys(mapping);
    if (!keys.length) {
      st.shortcutsStatus = t('shortcuts.cleared');
      render();
      return;
    }
    app().confirm(t('shortcuts.clearAllTitle'), t('shortcuts.clearAllConfirm')).then(function (ok) {
      if (!ok) {
        return;
      }
      var payload = {};
      keys.forEach(function (key) {
        payload[key] = null;
      });
      if (isMock()) {
        applyLocalMapping(payload);
        st.shortcutsStatus = t('shortcuts.clearedAll');
        render();
        return;
      }
      api().call('settings.set', { shortcuts: payload }).then(function (res) {
        st.shortcutsMapping = {};
        if (res && res.settings && res.settings.shortcuts) {
          var next = {};
          Object.keys(res.settings.shortcuts).forEach(function (key) {
            if (typeof res.settings.shortcuts[key] === 'string' && res.settings.shortcuts[key]) {
              next[key] = res.settings.shortcuts[key];
            }
          });
          st.shortcutsMapping = next;
        }
        st.shortcutsStatus = t('shortcuts.clearedAll');
        render();
      }, function (err) {
        st.shortcutsStatus = err && err.message ? err.message : t('shortcuts.saveFailed');
        render();
        showError(err, 'shortcuts.saveFailed');
      });
    });
  }

  /* ---------------- 键盘处理（捕获 + 全局触发） ---------------- */
  function handleKeydown(event) {
    if (!event) {
      return false;
    }
    var st = sc();
    if (st.shortcutsCapture) {
      event.preventDefault();
      if (event.key === 'Escape') {
        finishCapture();
        st.shortcutsStatus = t('shortcuts.capture.cancelled');
        render();
        return true;
      }
      var sequence = normalizeEvent(event);
      if (!sequence) {
        event.stopPropagation();
        return true;
      }
      var error = allowed(sequence);
      if (error) {
        st.shortcutsCaptureError = error;
        render();
        return true;
      }
      var action = st.shortcutsCapture;
      finishCapture();
      st.shortcutsCaptureError = '';
      assignSequence(action, sequence);
      return true;
    }
    /* 全局触发：输入控件内不触发；有模态打开时不触发；失焦自然收不到事件 */
    var target = event.target;
    if (target && target.nodeType === 1) {
      var tag = String(target.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || target.isContentEditable === true) {
        return false;
      }
    }
    if (document.querySelector && document.querySelector('dialog[open]')) {
      return false;
    }
    var mapping = st.shortcutsMapping || {};
    if (!Object.keys(mapping).length) {
      return false;
    }
    var seq = normalizeEvent(event);
    if (!seq) {
      return false;
    }
    var matched = null;
    Object.keys(mapping).forEach(function (actionKey) {
      if (!matched && String(mapping[actionKey]).toLowerCase() === seq.toLowerCase()) {
        matched = actionKey;
      }
    });
    if (!matched) {
      return false;
    }
    event.preventDefault();
    if (matched === 'stop') {
      if (app().stopJob) {
        app().stopJob();
      }
      return true;
    }
    var current = stateApi.get();
    if (current.busy) {
      UI.toast('info', t('build.jobs.busy'));
      return true;
    }
    if (app().runJob) {
      app().runJob(matched);
    }
    return true;
  }

  function onProductsChanged() {
    /* 快捷键映射来自 settings/state，不随产品刷新改变；仅在模态打开时重绘 */
    render();
  }

  global.BotyardViews = global.BotyardViews || {};
  global.BotyardViews.shortcuts = {
    render: render,
    open: open,
    startCapture: startCapture,
    clearAction: clearAction,
    clearAll: clearAll,
    handleKeydown: handleKeydown,
    displaySequence: displaySequence,
    normalizeEvent: normalizeEvent,
    allowed: allowed,
    syncFromServerState: syncFromServerState,
    syncFromSettings: syncFromSettings,
    onProductsChanged: onProductsChanged
  };
}(window));
