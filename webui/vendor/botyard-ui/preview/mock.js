/* ==========================================================================
   Botyard UI Common - 离线预览模拟数据与交互（preview/mock.js）
   --------------------------------------------------------------------------
   用途：
     - 让老板/两工具开发者双击 preview.html（file://）即可查看全部共享组件效果；
     - 演示 data-action 注册、data-i18n 文案应用、Toast/模态/日志/进度/表格/快捷键。
   约束：
     - 经典脚本（非 ES module）、无 fetch、无 localStorage、无任何后端调用；
     - 不含 build-gui / EtherCAT Master 业务字段，数据全部是中性占位；
     - UI 文案来自 labels 表（与 labels.zh-CN.json 同步；file:// 无法 fetch JSON 故内嵌一份），
       MOCK 中的示例日志/行数据属于演示数据。
   ========================================================================== */
(function () {
  'use strict';

  var UI = window.BotyardUI;

  /* 与 preview/labels.zh-CN.json 保持一致的文案表（合法 JSON 子集，便于校验） */
  var LABELS = {
    "common.statusbar.errors": "错误",
    "common.statusbar.warnings": "警告",
    "common.table.selectAll": "全选",
    "common.table.selectRow": "选择行",
    "common.log.title": "日志",
    "common.log.copyCommand": "复制命令",
    "common.log.copyAll": "复制日志",
    "common.log.clear": "清空",
    "common.log.autoScroll": "自动滚动",
    "common.dialog.close": "关闭",
    "common.toast.region": "通知",
    "preview.title": "Botyard UI Common 离线预览",
    "preview.subtitle": "纯静态组件预览：无后端、无网络、无构建",
    "preview.theme.toDark": "切换深色主题",
    "preview.theme.toLight": "切换浅色主题",
    "preview.tabs.status": "状态条",
    "preview.tabs.table": "表格",
    "preview.tabs.log": "日志",
    "preview.tabs.modal": "模态与提示",
    "preview.status.title": "状态条与进度",
    "preview.status.desc": "底部状态条会随操作变化：进度、状态文字与错误/警告计数。",
    "preview.status.run": "开始进度演示",
    "preview.status.indeterminate": "切换不确定进度",
    "preview.status.addError": "增加错误/警告计数",
    "preview.status.reset": "重置状态",
    "preview.status.ready": "就绪",
    "preview.status.running": "正在演示进度…",
    "preview.status.done": "演示完成",
    "preview.controls.title": "按钮 / 输入框 / 下拉 / 复选",
    "preview.controls.name": "名称",
    "preview.controls.namePlaceholder": "请输入名称",
    "preview.controls.mode": "模式",
    "preview.controls.modeA": "模式一",
    "preview.controls.modeB": "模式二",
    "preview.controls.option": "启用示例选项",
    "preview.controls.primary": "主要操作",
    "preview.controls.secondary": "次要操作",
    "preview.controls.danger": "危险操作",
    "preview.controls.ghost": "幽灵按钮",
    "preview.controls.disabled": "禁用按钮",
    "preview.table.title": "表格场景",
    "preview.table.desc": "支持多选、排序、空状态；示例数据为中性占位，不含任何业务字段。",
    "preview.table.selectedLabel": "已选行数",
    "preview.table.clear": "清空数据（空状态）",
    "preview.table.restore": "恢复示例数据",
    "preview.table.name": "名称",
    "preview.table.status": "状态",
    "preview.table.detail": "详情",
    "preview.table.emptyTitle": "暂无示例数据",
    "preview.table.emptyDesc": "点击“恢复示例数据”重新加载。",
    "preview.table.emptyAction": "恢复示例数据",
    "preview.log.title": "日志场景",
    "preview.log.desc": "分级日志、复制命令/日志、清空、自动滚动；点击诊断行会触发示例动作。",
    "preview.log.addInfo": "追加信息",
    "preview.log.addCmd": "追加命令",
    "preview.log.addOk": "追加成功",
    "preview.log.addWarn": "追加警告",
    "preview.log.addError": "追加错误",
    "preview.log.copyDone": "日志已复制",
    "preview.log.copyFail": "复制失败，请手动选择文本",
    "preview.log.copyCmdDone": "命令已复制",
    "preview.log.command": "示例命令：demo --run",
    "preview.log.diagHint": "诊断行已点击（示例）",
    "preview.modal.title": "模态框与提示",
    "preview.modal.desc": "原生 dialog 模态框与 Toast 提示，均由纯前端演示数据驱动。",
    "preview.dialog.title": "示例确认对话框",
    "preview.dialog.message": "这是一个纯静态预览对话框，不涉及任何业务逻辑。",
    "preview.dialog.open": "打开对话框",
    "preview.dialog.cancel": "取消",
    "preview.dialog.confirm": "确定",
    "preview.dialog.confirmed": "已确认（示例提示）",
    "preview.toast.title": "提示 / Toast",
    "preview.toast.info": "信息提示",
    "preview.toast.success": "成功提示",
    "preview.toast.warn": "警告提示",
    "preview.toast.error": "错误提示",
    "preview.toast.sampleInfo": "这是一条信息提示",
    "preview.toast.sampleSuccess": "操作成功（示例）",
    "preview.toast.sampleWarn": "请注意检查输入（示例）",
    "preview.toast.sampleError": "发生错误（示例）",
    "preview.shortcut.title": "快捷键",
    "preview.shortcut.hint": "按 F2 触发示例提示（快捷键仅在非输入控件聚焦时生效）。",
    "preview.shortcut.triggered": "快捷键 F2 已触发（示例）"
  };

  /* 中性演示数据：不含任何真实业务字段 */
  var MOCK = {
    rows: [
      { id: 'row-a', name: '示例工程 A', status: '就绪', statusKind: 'ok', detail: '中性占位说明 A' },
      { id: 'row-b', name: '示例工程 B', status: '处理中', statusKind: 'info', detail: '中性占位说明 B' },
      { id: 'row-c', name: '示例工程 C', status: '异常', statusKind: 'error', detail: '中性占位说明 C' }
    ],
    logLines: [
      { time: '09:00:00', level: 'info', text: '预览已加载：无后端、无网络、无构建' },
      { time: '09:00:01', level: 'cmd', text: 'demo --run --target preview' },
      { time: '09:00:02', level: 'out', text: '示例输出：正在渲染组件…' },
      { time: '09:00:03', level: 'ok', text: '示例成功：组件预览就绪' },
      { time: '09:00:04', level: 'warn', text: '示例警告：这是一条占位警告' },
      { time: '09:00:05', level: 'err', text: '示例错误：这是一条占位错误' }
    ],
    selected: {},
    rowsVisible: true,
    sortKey: '',
    sortDir: 'asc',
    theme: 'light',
    errorCount: 0,
    warnCount: 0,
    progressTimer: null
  };

  function t(key) {
    return UI.labelText(key);
  }

  function autoScrollOn() {
    var cb = UI.byId('ui-preview-log-auto');
    return !cb || cb.checked;
  }

  function stopProgressTimer() {
    if (MOCK.progressTimer !== null) {
      window.clearInterval(MOCK.progressTimer);
      MOCK.progressTimer = null;
    }
  }

  function setStatusLabel(key) {
    var el = UI.byId('ui-preview-status-text');
    if (el) {
      el.textContent = t(key);
    }
  }

  function updateCounts() {
    var err = UI.byId('ui-preview-error-count');
    var warn = UI.byId('ui-preview-warning-count');
    if (err) {
      err.textContent = String(MOCK.errorCount);
    }
    if (warn) {
      warn.textContent = String(MOCK.warnCount);
    }
  }

  function updateSelectedCount() {
    var el = UI.byId('ui-preview-selected-count');
    if (el) {
      el.textContent = String(Object.keys(MOCK.selected).length);
    }
  }

  function resetStatus() {
    stopProgressTimer();
    MOCK.errorCount = 0;
    MOCK.warnCount = 0;
    updateCounts();
    UI.setProgress(UI.byId('ui-preview-progress'), 0, false);
    setStatusLabel('preview.status.ready');
  }

  /* ---------------- 表格渲染 ---------------- */
  function sortedRows() {
    var rows = MOCK.rows.slice();
    if (!MOCK.sortKey) {
      return rows;
    }
    rows.sort(function (a, b) {
      var av = String(a[MOCK.sortKey] || '');
      var bv = String(b[MOCK.sortKey] || '');
      var cmp = av < bv ? -1 : (av > bv ? 1 : 0);
      return MOCK.sortDir === 'desc' ? -cmp : cmp;
    });
    return rows;
  }

  function renderTable() {
    var body = UI.byId('ui-preview-table-body');
    var table = UI.byId('ui-preview-table');
    var empty = UI.byId('ui-preview-empty');
    body.textContent = '';
    if (!MOCK.rowsVisible) {
      table.hidden = true;
      empty.hidden = false;
      updateSelectedCount();
      return;
    }
    table.hidden = false;
    empty.hidden = true;
    var rows = sortedRows();
    rows.forEach(function (row) {
      var tr = document.createElement('tr');
      if (MOCK.selected[row.id]) {
        tr.className = 'is-selected';
      }

      var tdSelect = document.createElement('td');
      tdSelect.setAttribute('data-column', 'select');
      var cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.className = 'ui-checkbox';
      cb.id = 'ui-preview-row-' + row.id;
      cb.setAttribute('data-action', 'preview.table.select-row');
      cb.setAttribute('data-row-id', row.id);
      cb.setAttribute('aria-label', t('common.table.selectRow'));
      cb.checked = !!MOCK.selected[row.id];
      tdSelect.appendChild(cb);
      tr.appendChild(tdSelect);

      var tdName = document.createElement('td');
      tdName.setAttribute('data-column', 'name');
      tdName.textContent = row.name;
      tr.appendChild(tdName);

      var tdStatus = document.createElement('td');
      tdStatus.setAttribute('data-column', 'status');
      var badge = document.createElement('span');
      badge.className = 'ui-badge ui-badge--' + row.statusKind;
      badge.textContent = row.status;
      tdStatus.appendChild(badge);
      tr.appendChild(tdStatus);

      var tdDetail = document.createElement('td');
      tdDetail.setAttribute('data-column', 'detail');
      tdDetail.className = 'ui-muted';
      tdDetail.textContent = row.detail;
      tr.appendChild(tdDetail);

      body.appendChild(tr);
    });

    var selectAll = UI.byId('ui-preview-table-select-all');
    if (selectAll) {
      var allSelected = rows.length > 0 && rows.every(function (row) {
        return !!MOCK.selected[row.id];
      });
      selectAll.checked = allSelected;
    }
    updateSelectedCount();
  }

  /* ---------------- 日志渲染 ---------------- */
  function appendDiagLine() {
    var body = UI.byId('ui-preview-log-body');
    var line = UI.appendLog(body, 'info', '', { autoScroll: false });
    var textEl = line.querySelector('.log-text');
    var diag = document.createElement('span');
    diag.className = 'log-diag';
    diag.setAttribute('role', 'button');
    diag.setAttribute('tabindex', '0');
    diag.setAttribute('data-action', 'preview.log.open-diagnostic');
    diag.textContent = '示例诊断行：点击触发示例动作';
    textEl.appendChild(diag);
  }

  function renderLogs() {
    var body = UI.byId('ui-preview-log-body');
    body.textContent = '';
    MOCK.logLines.forEach(function (item) {
      UI.appendLog(body, item.level, item.text, { autoScroll: false, time: item.time });
    });
    appendDiagLine();
    body.scrollTop = 0;
  }

  function appendDemoLog(level, text) {
    UI.appendLog(UI.byId('ui-preview-log-body'), level, text, { autoScroll: autoScrollOn() });
  }

  function copyWithToast(text, okKey) {
    UI.copyText(text).then(function (ok) {
      if (ok) {
        UI.toast('success', t(okKey));
      } else {
        UI.toast('error', t('preview.log.copyFail'));
      }
    });
  }

  /* ---------------- 动作注册（与 preview.html 中 data-action 一一对应） ---------------- */
  UI.registerActions({
    'preview.theme.toggle': function () {
      MOCK.theme = MOCK.theme === 'light' ? 'dark' : 'light';
      document.documentElement.setAttribute('data-theme', MOCK.theme);
      var btn = UI.byId('ui-preview-theme-toggle');
      var key = MOCK.theme === 'dark' ? 'preview.theme.toLight' : 'preview.theme.toDark';
      btn.setAttribute('data-i18n', key);
      btn.textContent = t(key);
    },
    'preview.tab.select': function (ctx) {
      var tab = ctx.element.getAttribute('data-tab');
      var tabs = UI.byId('ui-preview-tabs');
      UI.qsa('.ui-tab', tabs).forEach(function (btn) {
        var active = btn.getAttribute('data-tab') === tab;
        btn.classList.toggle('is-active', active);
        btn.setAttribute('aria-selected', active ? 'true' : 'false');
      });
      ['status', 'table', 'log', 'modal'].forEach(function (name) {
        var panel = UI.byId('ui-preview-panel-' + name);
        if (panel) {
          panel.hidden = name !== tab;
        }
      });
    },
    'preview.status.run': function () {
      stopProgressTimer();
      var track = UI.byId('ui-preview-progress');
      var value = 0;
      UI.setProgress(track, 0, false);
      setStatusLabel('preview.status.running');
      MOCK.progressTimer = window.setInterval(function () {
        value += 8;
        if (value >= 100) {
          value = 100;
          stopProgressTimer();
          setStatusLabel('preview.status.done');
        }
        UI.setProgress(track, value, false);
      }, 80);
    },
    'preview.status.indeterminate': function () {
      stopProgressTimer();
      var track = UI.byId('ui-preview-progress');
      var next = !track.classList.contains('ui-progress--indeterminate');
      UI.setProgress(track, 0, next);
      setStatusLabel(next ? 'preview.status.running' : 'preview.status.ready');
    },
    'preview.status.count': function () {
      MOCK.errorCount += 1;
      MOCK.warnCount += 1;
      updateCounts();
    },
    'preview.status.reset': function () {
      resetStatus();
    },
    'preview.controls.primary': function () {
      UI.toast('success', t('preview.toast.sampleSuccess'));
    },
    'preview.controls.secondary': function () {
      UI.toast('info', t('preview.toast.sampleInfo'));
    },
    'preview.controls.danger': function () {
      UI.toast('warn', t('preview.toast.sampleWarn'));
    },
    'preview.controls.ghost': function () {
      UI.toast('info', t('preview.toast.sampleInfo'));
    },
    'preview.table.clear': function () {
      MOCK.rowsVisible = false;
      MOCK.selected = {};
      renderTable();
    },
    'preview.table.restore': function () {
      MOCK.rowsVisible = true;
      renderTable();
    },
    'preview.table.select-all': function (ctx) {
      var checked = ctx.element.checked;
      MOCK.rows.forEach(function (row) {
        if (checked) {
          MOCK.selected[row.id] = true;
        } else {
          delete MOCK.selected[row.id];
        }
      });
      renderTable();
    },
    'preview.table.select-row': function (ctx) {
      var rowId = ctx.element.getAttribute('data-row-id');
      if (!rowId) {
        return;
      }
      if (ctx.element.checked) {
        MOCK.selected[rowId] = true;
      } else {
        delete MOCK.selected[rowId];
      }
      renderTable();
    },
    'preview.table.sort': function (ctx) {
      var key = ctx.element.getAttribute('data-sort-key');
      if (MOCK.sortKey === key) {
        MOCK.sortDir = MOCK.sortDir === 'asc' ? 'desc' : 'asc';
      } else {
        MOCK.sortKey = key;
        MOCK.sortDir = 'asc';
      }
      var table = UI.byId('ui-preview-table');
      UI.qsa('thead th[aria-sort]', table).forEach(function (th) {
        th.setAttribute('aria-sort', 'none');
      });
      var th = ctx.element.parentElement;
      if (th) {
        th.setAttribute('aria-sort', MOCK.sortDir === 'asc' ? 'ascending' : 'descending');
      }
      renderTable();
    },
    'preview.log.add-info': function () {
      appendDemoLog('info', '追加信息日志（示例）');
    },
    'preview.log.add-cmd': function () {
      appendDemoLog('cmd', 'demo --step ' + (UI.qsa('.log-line', UI.byId('ui-preview-log-body')).length + 1));
    },
    'preview.log.add-ok': function () {
      appendDemoLog('ok', '追加成功日志（示例）');
    },
    'preview.log.add-warn': function () {
      appendDemoLog('warn', '追加警告日志（示例）');
    },
    'preview.log.add-error': function () {
      appendDemoLog('err', '追加错误日志（示例）');
    },
    'preview.log.copy-command': function () {
      copyWithToast(t('preview.log.command'), 'preview.log.copyCmdDone');
    },
    'preview.log.copy-all': function () {
      var text = UI.getLogText(UI.byId('ui-preview-log-body'));
      copyWithToast(text, 'preview.log.copyDone');
    },
    'preview.log.clear': function () {
      UI.clearLog(UI.byId('ui-preview-log-body'));
    },
    'preview.log.open-diagnostic': function () {
      UI.toast('info', t('preview.log.diagHint'));
    },
    'preview.dialog.open': function () {
      UI.openDialog('ui-preview-dialog');
    },
    'preview.dialog.close': function () {
      UI.closeDialog('ui-preview-dialog');
    },
    'preview.dialog.confirm': function () {
      UI.closeDialog('ui-preview-dialog');
      UI.toast('success', t('preview.dialog.confirmed'));
    },
    'preview.toast.info': function () {
      UI.toast('info', t('preview.toast.sampleInfo'));
    },
    'preview.toast.success': function () {
      UI.toast('success', t('preview.toast.sampleSuccess'));
    },
    'preview.toast.warn': function () {
      UI.toast('warn', t('preview.toast.sampleWarn'));
    },
    'preview.toast.error': function () {
      UI.toast('error', t('preview.toast.sampleError'));
    },
    'preview.shortcut.trigger': function () {
      UI.toast('info', t('preview.shortcut.triggered'));
    }
  });

  UI.registerShortcut('F2', 'preview.shortcut.trigger');

  UI.ready(function () {
    UI.setLabels(LABELS);
    renderLogs();
    renderTable();
    resetStatus();
  });
}());
