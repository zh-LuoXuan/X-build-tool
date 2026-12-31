/* ==========================================================================
   build-gui 选项字节视图（webui/js/views/options.js）
   --------------------------------------------------------------------------
   职责：
     - 通过 GET /api/options/read 读取当前产品/目标对应 STM32 芯片的选项字节，
       按芯片系列展示常用位域（RDP/BOR/看门狗/复位/启动等）与全部原始寄存器；
     - 修改位域或原始 hex 后，经用户二次确认调用 POST /api/options/write；
       提交 expected（读取时的全量当前值）供后端复核芯片未变化；后端写入前自动备份；
     - 写入成功后自动重新读取并刷新显示；RDP Level 2 / Level 1 降级会额外警示并
       发送 confirm_level2 / confirm_erase，避免误操作锁死芯片；
     - 预览模式（preview.html）使用内置 STM32G4 示例，不访问网络/探针。
   文案一律从 labels 读取。
   ========================================================================== */
(function (global) {
  'use strict';

  var UI = global.BotyardUI;
  var stateApi = global.BotyardState;

  var opt = {
    loading: false,
    busy: false,
    read: null,
    edits: {},
    status: '',
    backupPath: '',
    keepStatus: false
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

  function hex(value) {
    var n = Number(value);
    if (!isFinite(n)) {
      n = 0;
    }
    var text = (n >>> 0).toString(16).toUpperCase();
    while (text.length < 8) {
      text = '0' + text;
    }
    return '0x' + text;
  }

  function parseHex(text) {
    var raw = String(text == null ? '' : text).trim();
    if (raw.slice(0, 2).toLowerCase() === '0x') {
      raw = raw.slice(2);
    }
    if (!/^[0-9a-fA-F]{1,8}$/.test(raw)) {
      return null;
    }
    return parseInt(raw, 16) >>> 0;
  }

  function currentSelection() {
    var st = stateApi.get();
    var productId = st.selectedProductId || '';
    var preset = st.selectedPreset || '';
    var products = st.products || [];
    var product = null;
    for (var i = 0; i < products.length; i += 1) {
      if (products[i].id === productId) {
        product = products[i];
        break;
      }
    }
    return {
      productId: productId,
      preset: preset,
      productName: product ? (product.display_name || product.name || product.id) : productId
    };
  }

  function registers() {
    return opt.read && Array.isArray(opt.read.registers) ? opt.read.registers : [];
  }

  function registerByKey(key) {
    var list = registers();
    for (var i = 0; i < list.length; i += 1) {
      if (list[i].key === key) {
        return list[i];
      }
    }
    return null;
  }

  function currentRaw(register) {
    if (!register) {
      return 0;
    }
    if (Object.prototype.hasOwnProperty.call(opt.edits, register.key)) {
      return opt.edits[register.key] >>> 0;
    }
    return Number(register.value) >>> 0;
  }

  function fieldValue(register, field, raw) {
    var value = raw === undefined ? currentRaw(register) : raw;
    return ((value & Number(field.mask)) >>> Number(field.shift)) >>> 0;
  }

  function fieldLabel(field) {
    return field.label_key ? t(field.label_key) : String(field.key || '');
  }

  function fieldDesc(field) {
    return field.desc_key ? t(field.desc_key) : '';
  }

  function fieldOptionLabel(option) {
    return option.label_key ? t(option.label_key) : String(option.value);
  }

  function setRegisterEdit(register, raw) {
    if (!register) {
      return;
    }
    var value = raw >>> 0;
    if (value === (Number(register.value) >>> 0)) {
      delete opt.edits[register.key];
    } else {
      opt.edits[register.key] = value;
    }
    opt.keepStatus = false;
    renderStatus();
  }

  function setFieldEdit(register, field, value) {
    var current = currentRaw(register);
    var mask = Number(field.mask);
    var shift = Number(field.shift);
    var encoded = Number(value);
    if (!isFinite(encoded)) {
      encoded = 0;
    }
    var next = ((current & ~mask) | ((encoded << shift) & mask)) >>> 0;
    setRegisterEdit(register, next);
    syncRegisterDom(register);
  }

  function registerDom(register, raw) {
    // 只更新下方“全部选项寄存器”表格里的原始 hex 输入框；
    // 上方常用字段的 select/checkbox 也带 data-option-register，不能误选。
    var input = document.querySelector(
      '#ui-options-registers-body input[data-option-register="' + register.key + '"]');
    if (input) {
      input.value = hex(raw);
    }
    var label = document.querySelector(
      '[data-option-register-raw="' + register.key + '"]');
    if (label) {
      setText(label, hex(raw));
    }
    syncFieldsForRegister(register, raw);
  }

  function syncRegisterDom(register) {
    registerDom(register, currentRaw(register));
  }

  function syncFieldsForRegister(register, raw) {
    var value = raw === undefined ? currentRaw(register) : raw;
    var fields = Array.isArray(register.fields) ? register.fields : [];
    fields.forEach(function (field) {
      var control = document.querySelector(
        '[data-option-field="' + field.key + '"][data-option-register="' +
        register.key + '"]');
      if (!control) {
        return;
      }
      var current = fieldValue(register, field, value);
      if (field.kind === 'bool') {
        control.checked = !!current;
      } else if (field.kind === 'enum') {
        ensureEnumOption(control, field, current);
        control.value = String(current);
      } else {
        control.value = String(current);
      }
    });
  }

  function ensureEnumOption(select, field, value) {
    var options = Array.isArray(field.options) ? field.options : [];
    var found = false;
    for (var i = 0; i < options.length; i += 1) {
      if (Number(options[i].value) === Number(value)) {
        found = true;
        break;
      }
    }
    if (found) {
      return;
    }
    var existing = select.querySelector('option[data-unknown-value="' + value + '"]');
    if (!existing) {
      existing = document.createElement('option');
      existing.value = String(value);
      existing.setAttribute('data-unknown-value', String(value));
      existing.textContent = tf('option.unknownValue', { value: hex(value).slice(2) });
      select.appendChild(existing);
    }
  }

  function deviceText(info) {
    if (!info || typeof info !== 'object') {
      return '';
    }
    var parts = [];
    if (info.chip) {
      parts.push(String(info.chip));
    }
    if (info.flash_size_kib) {
      parts.push(String(info.flash_size_kib) + ' KiB');
    }
    if (info.flash_mode) {
      parts.push(String(info.flash_mode));
    }
    return parts.join(' · ');
  }

  function applicable(register) {
    return !register || register.applicable !== false;
  }

  function renderTypeBadge() {
    var wrap = el('ui-options-family');
    if (!wrap) {
      return;
    }
    if (!opt.read) {
      wrap.hidden = !isMock();
      setText(wrap, isMock() ? t('option.status.mock') : '');
      return;
    }
    wrap.hidden = false;
    var text = tf('option.family', { family: opt.read.family_label || opt.read.family || '' });
    var extra = deviceText(opt.read.device);
    if (extra) {
      text += ' · ' + extra;
    }
    setText(wrap, text);
  }

  function renderHeader() {
    var ctx = currentSelection();
    var context = el('ui-options-context');
    var text = ctx.productId
      ? tf('option.context', { product: ctx.productName, preset: ctx.preset || '—' })
      : t('option.status.noTarget');
    if (opt.read && opt.read.target) {
      text += ' · ' + tf('option.target', { target: opt.read.target });
    }
    setText(context, text);
    renderTypeBadge();
  }

  function renderStatus() {
    var status = el('ui-options-status');
    var text = opt.status;
    if (opt.loading) {
      text = t('option.status.reading');
    } else if (opt.busy) {
      text = t('option.status.writing');
    } else if (opt.read && !text && !opt.keepStatus) {
      text = tf('option.status.loaded', { time: opt.read.read_at || '' });
    }
    setText(status, text);
    var st = stateApi.get();
    var blocked = !!st.sessionLost || !!st.tokenMissing;
    var ctx = currentSelection();
    var hasTarget = !!ctx.productId && !!ctx.preset;
    var readBtn = el('ui-options-read');
    if (readBtn) {
      readBtn.disabled = opt.loading || opt.busy || blocked || !hasTarget;
    }
    var resetBtn = el('ui-options-reset');
    if (resetBtn) {
      resetBtn.disabled = opt.loading || opt.busy || !opt.read || !Object.keys(opt.edits).length;
    }
    var writeBtn = el('ui-options-write');
    if (writeBtn) {
      writeBtn.disabled = opt.loading || opt.busy || blocked || !opt.read ||
        !Object.keys(opt.edits).length;
    }
    var applyBox = el('ui-options-apply');
    if (applyBox) {
      applyBox.disabled = opt.loading || opt.busy || !opt.read;
    }
    var controls = document.querySelectorAll(
      '#ui-dlg-options [data-option-field], #ui-dlg-options [data-option-register]');
    Array.prototype.forEach.call(controls, function (control) {
      control.disabled = opt.loading || opt.busy || !opt.read;
    });
  }

  function renderFields() {
    var host = el('ui-options-fields');
    var empty = el('ui-options-fields-empty');
    if (!host) {
      return;
    }
    host.innerHTML = '';
    var count = 0;
    registers().forEach(function (register) {
      var fields = Array.isArray(register.fields) ? register.fields : [];
      if (!fields.length || !applicable(register)) {
        return;
      }
      count += fields.length;
      var card = document.createElement('section');
      card.className = 'option-field-group';
      var head = document.createElement('header');
      head.className = 'option-field-group__header';
      var title = document.createElement('span');
      title.className = 'option-field-group__title';
      title.textContent = register.name;
      var raw = document.createElement('span');
      raw.className = 'option-field-group__raw';
      raw.setAttribute('data-option-register-raw', register.key);
      raw.textContent = hex(currentRaw(register));
      head.appendChild(title);
      head.appendChild(raw);
      card.appendChild(head);
      var grid = document.createElement('div');
      grid.className = 'option-fields';
      fields.forEach(function (field) {
        var row = document.createElement('div');
        row.className = 'option-field';
        var label = document.createElement('label');
        label.className = 'option-field__label';
        label.textContent = fieldLabel(field);
        label.setAttribute('for', 'ui-option-field-' + register.key + '-' + field.key);
        var desc = fieldDesc(field);
        if (desc) {
          label.title = desc;
        }
        row.appendChild(label);
        var control = null;
        var current = fieldValue(register, field);
        if (field.kind === 'enum') {
          control = document.createElement('select');
          control.className = 'ui-select option-field__control';
          var options = Array.isArray(field.options) ? field.options : [];
          options.forEach(function (option) {
            var node = document.createElement('option');
            node.value = String(option.value);
            node.textContent = fieldOptionLabel(option);
            control.appendChild(node);
          });
          ensureEnumOption(control, field, current);
          control.value = String(current);
        } else if (field.kind === 'bool') {
          control = document.createElement('input');
          control.type = 'checkbox';
          control.className = 'ui-checkbox option-field__checkbox';
          control.checked = !!current;
        } else {
          control = document.createElement('input');
          control.type = 'number';
          control.className = 'ui-input option-field__number';
          control.min = '0';
          control.max = String(Math.pow(2, Number(field.width || 1)) - 1);
          control.step = '1';
          control.value = String(current);
        }
        control.id = 'ui-option-field-' + register.key + '-' + field.key;
        control.setAttribute('data-option-field', field.key);
        control.setAttribute('data-option-register', register.key);
        control.setAttribute('data-field-kind', field.kind || 'uint');
        if (desc) {
          control.title = desc;
        }
        control.disabled = opt.loading || opt.busy;
        control.addEventListener('change', function () {
          if (field.kind === 'bool') {
            setFieldEdit(register, field, control.checked ? 1 : 0);
          } else if (field.kind === 'enum') {
            setFieldEdit(register, field, parseInt(control.value, 10));
          } else {
            var num = parseInt(control.value, 10);
            var max = Math.pow(2, Number(field.width || 1)) - 1;
            if (!isFinite(num) || num < 0 || num > max) {
              setText(el('ui-options-status'), t('option.invalidField'));
              control.value = String(fieldValue(register, field));
              return;
            }
            setFieldEdit(register, field, num);
          }
        });
        row.appendChild(control);
        grid.appendChild(row);
      });
      card.appendChild(grid);
      host.appendChild(card);
    });
    if (empty) {
      empty.hidden = count > 0 || !opt.read;
    }
  }

  function renderRegisters() {
    var body = el('ui-options-registers-body');
    if (!body) {
      return;
    }
    body.innerHTML = '';
    registers().forEach(function (register) {
      if (!applicable(register)) {
        return;
      }
      var tr = document.createElement('tr');
      var nameCell = document.createElement('td');
      nameCell.setAttribute('data-column', 'register');
      var strong = document.createElement('strong');
      strong.textContent = register.name || register.key;
      nameCell.appendChild(strong);
      var keyLine = document.createElement('div');
      keyLine.className = 'ui-muted';
      keyLine.textContent = register.key;
      nameCell.appendChild(keyLine);
      tr.appendChild(nameCell);

      var offsetCell = document.createElement('td');
      offsetCell.setAttribute('data-column', 'offset');
      offsetCell.textContent = register.offset_text || '';
      tr.appendChild(offsetCell);

      var currentCell = document.createElement('td');
      currentCell.setAttribute('data-column', 'current');
      currentCell.textContent = hex(register.value);
      tr.appendChild(currentCell);

      var targetCell = document.createElement('td');
      targetCell.setAttribute('data-column', 'target');
      var input = document.createElement('input');
      input.type = 'text';
      input.className = 'ui-input option-register-raw';
      input.autocomplete = 'off';
      input.spellcheck = false;
      input.value = hex(currentRaw(register));
      input.setAttribute('data-option-register', register.key);
      input.setAttribute('aria-label', (register.name || register.key) + ' ' + t('option.rawPlaceholder'));
      input.disabled = opt.loading || opt.busy;
      input.addEventListener('change', function () {
        var value = parseHex(input.value);
        if (value === null) {
          UI.toast('error', t('option.invalidHex'));
          input.value = hex(currentRaw(register));
          return;
        }
        setRegisterEdit(register, value);
        registerDom(register, value);
      });
      targetCell.appendChild(input);
      tr.appendChild(targetCell);

      var noteCell = document.createElement('td');
      noteCell.setAttribute('data-column', 'note');
      noteCell.textContent = register.note_key ? t(register.note_key) : '';
      tr.appendChild(noteCell);
      body.appendChild(tr);
    });
  }

  function render() {
    renderHeader();
    renderFields();
    renderRegisters();
    renderStatus();
  }

  /* ---------------- 读取 / 写回 ---------------- */

  function mockRead() {
    var now = new Date();
    function pad(n) { return n < 10 ? '0' + n : String(n); }
    var stamp = now.getFullYear() + '-' + pad(now.getMonth() + 1) + '-' + pad(now.getDate()) +
      ' ' + pad(now.getHours()) + ':' + pad(now.getMinutes()) + ':' + pad(now.getSeconds());
    return {
      ok: true,
      family: 'stm32g4',
      family_label: 'STM32G4',
      target: 'target/stm32g4x.cfg（预览示例）',
      read_at: stamp,
      registers: [
        {
          key: 'OPTR', name: 'FLASH_OPTR', offset_text: '0x20',
          value: 0xFFEFF8AA, write_mask: 0x7FFF7F0F,
          note_key: 'option.note.OPTR',
          fields: [
            {
              key: 'RDP', kind: 'enum', shift: 0, width: 8, mask: 0x000000FF,
              value: 0xAA, label_key: 'option.field.RDP', desc_key: 'option.desc.RDP',
              risk: 'rdp',
              options: [
                { value: 0xAA, label_key: 'option.rdp.level0' },
                { value: 0xBB, label_key: 'option.rdp.level1' },
                { value: 0xCC, label_key: 'option.rdp.level2' }
              ]
            },
            {
              key: 'BOR_LEV', kind: 'enum', shift: 8, width: 3, mask: 0x00000700,
              value: 0, label_key: 'option.field.BOR_LEV', desc_key: 'option.desc.BOR_LEV',
              options: [
                { value: 0, label_key: 'option.bor_g4.level0' },
                { value: 1, label_key: 'option.bor_g4.level1' },
                { value: 2, label_key: 'option.bor_g4.level2' },
                { value: 3, label_key: 'option.bor_g4.level3' },
                { value: 4, label_key: 'option.bor_g4.level4' }
              ]
            },
            {
              key: 'IWDG_SW', kind: 'bool', shift: 16, width: 1, mask: 0x00010000,
              value: 1, label_key: 'option.field.IWDG_SW', desc_key: 'option.desc.IWDG_SW'
            },
            {
              key: 'WWDG_SW', kind: 'bool', shift: 19, width: 1, mask: 0x00080000,
              value: 1, label_key: 'option.field.WWDG_SW', desc_key: 'option.desc.WWDG_SW'
            }
          ]
        },
        {
          key: 'WRP1AR', name: 'FLASH_WRP1AR', offset_text: '0x2C',
          value: 0x00FF0000, write_mask: 0xFFFFFFFF,
          note_key: 'option.note.WRP1AR', fields: []
        }
      ]
    };
  }

  function read(options) {
    var opts = options || {};
    if (opt.loading || opt.busy) {
      return Promise.resolve(null);
    }
    var ctx = currentSelection();
    if (!ctx.productId || !ctx.preset) {
      opt.status = t('option.status.noTarget');
      renderStatus();
      return Promise.resolve(null);
    }
    if (isMock()) {
      opt.read = mockRead();
      opt.edits = {};
      opt.status = t('option.status.mock');
      opt.backupPath = '';
      opt.keepStatus = false;
      render();
      return Promise.resolve(opt.read);
    }
    var st = stateApi.get();
    if (st.sessionLost || st.tokenMissing) {
      opt.status = t('option.status.sessionLost');
      renderStatus();
      return Promise.resolve(null);
    }
    opt.loading = true;
    if (!opts.keepStatus) {
      opt.keepStatus = false;
      opt.status = '';
      opt.backupPath = '';
    }
    renderStatus();
    return api().call('options.read', {
      product: ctx.productId,
      preset: ctx.preset
    }).then(function (res) {
      opt.loading = false;
      opt.read = res && typeof res === 'object' ? res : null;
      opt.edits = {};
      if (!opts.keepStatus) {
        opt.status = '';
      }
      opt.keepStatus = !!opts.keepStatus;
      render();
      return res;
    }, function (err) {
      opt.loading = false;
      opt.read = null;
      opt.edits = {};
      opt.status = err && err.message ? err.message : t('option.status.readFailed');
      render();
      showError(err, 'option.status.readFailed');
      return null;
    });
  }

  function open() {
    var ctx = currentSelection();
    opt.read = null;
    opt.edits = {};
    opt.status = '';
    opt.backupPath = '';
    opt.keepStatus = false;
    opt.loading = false;
    opt.busy = false;
    render();
    if (UI.openDialog) {
      UI.openDialog('ui-dlg-options');
    }
    if (!ctx.productId || !ctx.preset) {
      opt.status = t('option.status.noTarget');
      renderStatus();
      return;
    }
    read();
  }

  function resetEdits() {
    if (!opt.read || opt.loading || opt.busy) {
      return;
    }
    opt.edits = {};
    opt.keepStatus = false;
    renderFields();
    renderRegisters();
    renderStatus();
  }

  function isRdpLevel1(value) {
    return value === 0xBB || value === 0x55;
  }

  function rdpChangeInfo() {
    if (!opt.read) {
      return null;
    }
    var list = registers();
    for (var i = 0; i < list.length; i += 1) {
      var fields = Array.isArray(list[i].fields) ? list[i].fields : [];
      for (var j = 0; j < fields.length; j += 1) {
        if (fields[j].risk !== 'rdp') {
          continue;
        }
        var register = list[i];
        var field = fields[j];
        var oldRaw = Number(register.value) >>> 0;
        var newRaw = currentRaw(register);
        var oldValue = fieldValue(register, field, oldRaw);
        var newValue = fieldValue(register, field, newRaw);
        if (oldValue !== newValue) {
          return { oldValue: oldValue, newValue: newValue };
        }
      }
    }
    return null;
  }

  function changeSummary(changes) {
    var lines = [];
    registers().forEach(function (register) {
      if (!Object.prototype.hasOwnProperty.call(changes, register.key) ||
        !applicable(register)) {
        return;
      }
      lines.push(register.name + ': ' + hex(register.value) + ' → ' + hex(changes[register.key]));
    });
    return lines.join('\n');
  }

  function write() {
    if (isMock()) {
      placeholder();
      return;
    }
    if (opt.loading || opt.busy || !opt.read) {
      return;
    }
    var keys = Object.keys(opt.edits);
    if (!keys.length) {
      UI.toast('info', t('option.status.noChanges'));
      return;
    }
    var changes = {};
    keys.forEach(function (key) {
      changes[key] = opt.edits[key] >>> 0;
    });
    var expected = {};
    registers().forEach(function (register) {
      expected[register.key] = Number(register.value) >>> 0;
    });
    var rdp = rdpChangeInfo();
    var needLevel2 = !!(rdp && rdp.newValue === 0xCC);
    var needErase = !!(rdp && isRdpLevel1(rdp.oldValue) && rdp.newValue === 0xAA);
    var message = tf('option.confirm.generic', { changes: changeSummary(changes) });
    if (rdp) {
      message += '\n\n' + t('option.confirm.rdp');
      if (needLevel2) {
        message += '\n' + t('option.confirm.level2');
      }
      if (needErase) {
        message += '\n' + t('option.confirm.erase');
      }
    }
    app().confirm(t('option.confirm.title'), message).then(function (ok) {
      if (!ok) {
        return;
      }
      opt.busy = true;
      opt.status = '';
      opt.keepStatus = false;
      opt.backupPath = '';
      renderStatus();
      var applyBox = el('ui-options-apply');
      var payload = {
        product: currentSelection().productId,
        preset: currentSelection().preset,
        registers: changes,
        expected: expected,
        confirm: true,
        apply: !!(applyBox && applyBox.checked)
      };
      if (needLevel2) {
        payload.confirm_level2 = true;
      }
      if (needErase) {
        payload.confirm_erase = true;
      }
      api().call('options.write', payload).then(function (res) {
        opt.busy = false;
        var count = res && res.changes ? Object.keys(res.changes).length : keys.length;
        var backup = res && res.backup_path ? String(res.backup_path) : '';
        opt.backupPath = backup;
        opt.keepStatus = !!backup;
        opt.status = tf(res && res.applied === false
          ? 'option.status.writtenNoApply' : 'option.status.written',
          { count: count, path: backup });
        UI.toast('success', opt.status);
        opt.edits = {};
        if (applyBox) {
          applyBox.disabled = false;
        }
        render();
        // 写入后自动读回验证；保留写入/备份提示，方便用户看到最终值
        if (isMock()) {
          return null;
        }
        return read({ keepStatus: true });
      }, function (err) {
        opt.busy = false;
        opt.keepStatus = !!opt.status;
        var details = err && err.details && typeof err.details === 'object' ? err.details : {};
        if (details.backup_path) {
          opt.backupPath = String(details.backup_path);
        }
        if (err && err.code === 'option_changed') {
          opt.status = t('option.status.conflict');
          UI.toast('warn', opt.status);
          renderStatus();
          read();
          return;
        }
        opt.status = err && err.message ? err.message : t('option.status.writeFailed');
        if (opt.backupPath) {
          opt.status += ' ' + tf('option.status.writtenSuffix', { path: opt.backupPath });
        }
        renderStatus();
        showError(err, 'option.status.writeFailed');
      });
    });
  }

  global.BotyardViews = global.BotyardViews || {};
  global.BotyardViews.options = {
    open: open,
    read: read,
    write: write,
    resetEdits: resetEdits,
    render: render
  };
}(window));
