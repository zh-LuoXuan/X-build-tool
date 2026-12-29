/* ==========================================================================
   build-gui 日志面板组件（webui/js/components/log.js）
   --------------------------------------------------------------------------
   职责（构建页全局日志面板，应用壳 index.html / preview.html 共用）：
     - 接收 SSE `log` 事件的批量行（payload.lines）并逐行渲染到
       [data-bind="log.body"] 容器；按级别加 .log-line.log-<kind> 类
       （err/warn/ok/cmd/info/out），默认规则与旧 Tk _append_log 对齐；
     - 诊断行（契约 diag:{path,line,col} 或正则兜底）渲染为可点击的
       .log-diag span，点击走 actions.js 的 build.log.diag → POST /api/open；
     - 限量渲染：DOM 最多 MAX_DOM_LINES 行，状态里最多 MAX_STATE_LINES 行，
       避免长时间编译拖动页面；自动滚动开关读取 [data-bind="log.auto"]；
     - 维护错误/告警计数（对齐 ui.py:1838-1841 的计数规则）和 lastCommand；
     - 提供清空 / 取全文（复制日志）、本地日志追加、ensureLine（防重复补日志）。
   ========================================================================== */
(function (global) {
  'use strict';

  var UI = global.BotyardUI;
  var stateApi = global.BotyardState;

  var MAX_DOM_LINES = 3000;
  var MAX_STATE_LINES = 5000;
  var KINDS = { err: true, warn: true, ok: true, cmd: true, info: true, out: true };

  /* 与 buildgui/ui.py:20-23 的 DIAG 对齐：path:line[:col]: level: message */
  var DIAG_RE = /^(.+?):(\d+)(?::(\d+))?:\s*(fatal error|error|warning|note):\s*(.*)$/;

  function qsa(selector, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(selector));
  }

  function bodies() {
    return qsa('[data-bind="log.body"]');
  }

  function pad2(n) {
    return n < 10 ? '0' + n : String(n);
  }

  function nowTime() {
    var d = new Date();
    return pad2(d.getHours()) + ':' + pad2(d.getMinutes()) + ':' + pad2(d.getSeconds());
  }

  function isAutoScroll() {
    var st = stateApi.get();
    return st.logAutoscroll !== false;
  }

  function setAutoScroll(value) {
    var st = stateApi.get();
    st.logAutoscroll = !!value;
    qsa('input[data-bind="log.auto"]').forEach(function (box) {
      box.checked = !!value;
    });
  }

  function normalizeKind(kind) {
    return KINDS[kind] ? kind : 'out';
  }

  /**
   * 解析诊断信息：优先使用 SSE 行里的 diag 对象（契约 {path,line,col}），
   * 缺失时用与 Tk 相同的正则从文本中兜底提取。
   */
  function normalizeDiag(line) {
    var diag = line && line.diag && typeof line.diag === 'object' ? line.diag : null;
    if (diag) {
      var path = String(diag.path || diag.file || '');
      var lineNo = Number(diag.line || 0);
      var col = diag.col === undefined || diag.col === null ? 0 : Number(diag.col);
      if (path && lineNo > 0) {
        return { path: path, line: lineNo, col: col > 0 ? col : 0 };
      }
    }
    var text = String(line && line.text != null ? line.text : '');
    var match = DIAG_RE.exec(text);
    if (match) {
      return {
        path: match[1],
        line: Number(match[2]) || 0,
        col: Number(match[3]) || 0
      };
    }
    return null;
  }

  function buildLineElement(entry) {
    var kind = normalizeKind(entry.kind || entry.level);
    var div = document.createElement('div');
    div.className = 'log-line log-' + kind;
    var time = document.createElement('span');
    time.className = 'log-time';
    time.textContent = entry.time || nowTime();
    var text = document.createElement('span');
    text.className = 'log-text';
    var diag = entry.diag;
    if (diag && diag.path && diag.line > 0) {
      var diagEl = document.createElement('span');
      diagEl.className = 'log-diag';
      diagEl.setAttribute('role', 'button');
      diagEl.setAttribute('tabindex', '0');
      diagEl.setAttribute('data-action', 'build.log.diag');
      diagEl.setAttribute('data-path', diag.path);
      diagEl.setAttribute('data-line', String(diag.line));
      if (diag.col > 0) {
        diagEl.setAttribute('data-col', String(diag.col));
      }
      diagEl.textContent = String(entry.text == null ? '' : entry.text);
      text.appendChild(diagEl);
    } else {
      text.textContent = String(entry.text == null ? '' : entry.text);
    }
    div.appendChild(time);
    div.appendChild(text);
    return div;
  }

  function appendElement(body, entry) {
    body.appendChild(buildLineElement(entry));
    while (body.children.length > MAX_DOM_LINES) {
      body.removeChild(body.firstChild);
    }
  }

  function scrollIfNeeded(body) {
    if (isAutoScroll()) {
      body.scrollTop = body.scrollHeight;
    }
  }

  function updateCountsForLine(entry) {
    var st = stateApi.get();
    var text = String(entry.text == null ? '' : entry.text);
    var lowered = text.toLowerCase();
    if (lowered.indexOf('error:') >= 0 || lowered.indexOf(' error ') >= 0 ||
      text.indexOf('[失败]') === 0) {
      st.status.errors = (Number(st.status.errors) || 0) + 1;
    }
    if (lowered.indexOf('warning:') >= 0) {
      st.status.warnings = (Number(st.status.warnings) || 0) + 1;
    }
    if ((entry.kind || entry.level) === 'cmd') {
      st.lastCommand = text;
    }
  }

  function notifyStatus() {
    var app = global.BotyardApp;
    if (app && typeof app.renderStatus === 'function') {
      app.renderStatus();
    }
  }

  /**
   * 追加一批日志行（SSE `log` 事件或本地日志）。每行：
   * {text, kind?, level?, diag?, time?}；state.logs 与 DOM 同步限量。
   */
  function appendLines(lines, options) {
    var opts = options || {};
    var list = Array.isArray(lines) ? lines : [lines];
    if (!list.length) {
      return;
    }
    var st = stateApi.get();
    var targets = opts.onlyDom ? [] : bodies();
    list.forEach(function (raw) {
      if (!raw) {
        return;
      }
      var kind = normalizeKind(raw.kind || raw.level || 'out');
      var entry = {
        time: raw.time || nowTime(),
        level: kind,
        kind: kind,
        text: String(raw.text == null ? '' : raw.text),
        diag: normalizeDiag(raw)
      };
      if (!opts.noState) {
        st.logs.push(entry);
        if (st.logs.length > MAX_STATE_LINES) {
          st.logs.splice(0, st.logs.length - MAX_STATE_LINES);
        }
        updateCountsForLine(entry);
      }
      targets.forEach(function (body) {
        appendElement(body, entry);
      });
    });
    targets.forEach(scrollIfNeeded);
    if (!opts.noState) {
      notifyStatus();
    }
  }

  function appendLocal(message, kind, options) {
    appendLines([{ text: String(message == null ? '' : message), kind: kind || 'info' }], options);
  }

  /* 若最近 20 行里还没有相同文本，则补一条本地日志（避免与后端主动发送的日志重复） */
  function ensureLine(message, kind) {
    var text = String(message == null ? '' : message);
    if (!text) {
      return false;
    }
    var st = stateApi.get();
    var recent = (st.logs || []).slice(-20);
    for (var i = recent.length - 1; i >= 0; i -= 1) {
      if (recent[i].text === text) {
        return false;
      }
    }
    appendLocal(text, kind || 'info');
    return true;
  }

  /** 预览场景切换 / 刷新时整屏重绘（保留场景给定的计数与 lastCommand） */
  function renderAll(logs) {
    var targets = bodies();
    targets.forEach(function (body) {
      body.textContent = '';
    });
    (logs || []).forEach(function (entry) {
      var kind = normalizeKind(entry.level || entry.kind || 'out');
      var item = {
        time: entry.time || nowTime(),
        level: kind,
        kind: kind,
        text: String(entry.text == null ? '' : entry.text),
        diag: normalizeDiag(entry)
      };
      targets.forEach(function (body) {
        appendElement(body, item);
      });
    });
    targets.forEach(scrollIfNeeded);
  }

  function clear() {
    bodies().forEach(function (body) {
      body.textContent = '';
    });
    var st = stateApi.get();
    st.logs = [];
    st.lastCommand = '';
    if (st.status) {
      st.status.errors = 0;
      st.status.warnings = 0;
    }
    notifyStatus();
  }

  function getText() {
    var st = stateApi.get();
    var logs = st.logs || [];
    if (logs.length) {
      return logs.map(function (entry) {
        return (entry.time ? entry.time + ' ' : '') + String(entry.text == null ? '' : entry.text);
      }).join('\n');
    }
    /* 兜底：极少数情况下 DOM 有内容但状态被重置，直接读 DOM */
    var dom = bodies()[0];
    if (!dom) {
      return '';
    }
    return qsa('.log-line', dom).map(function (line) {
      var timeEl = line.querySelector('.log-time');
      var textEl = line.querySelector('.log-text');
      return (timeEl ? timeEl.textContent + ' ' : '') + (textEl ? textEl.textContent : line.textContent);
    }).join('\n');
  }

  function lineCount() {
    var st = stateApi.get();
    return (st.logs || []).length;
  }

  function syncAutoBoxes() {
    qsa('input[data-bind="log.auto"]').forEach(function (box) {
      box.checked = isAutoScroll();
    });
  }

  global.BotyardLog = {
    appendLines: appendLines,
    appendLocal: appendLocal,
    ensureLine: ensureLine,
    renderAll: renderAll,
    clear: clear,
    getText: getText,
    lineCount: lineCount,
    isAutoScroll: isAutoScroll,
    setAutoScroll: setAutoScroll,
    syncAutoBoxes: syncAutoBoxes,
    normalizeDiag: normalizeDiag
  };
}(window));
