/* ==========================================================================
   build-gui 前端 API 适配层（webui/js/api.js）
   --------------------------------------------------------------------------
   职责（契约见 memory/wp-html/phase1-bridge-contract.md）：
     - token 读取顺序：URL ?token= → sessionStorage → 内存；读到 URL token 后
       用 history.replaceState 去掉 query，并写入 sessionStorage（仅同源）；
     - 统一 call(action, payload) -> Promise：把稳定的动作名映射到 /api/* 端点，
       所有 fetch 统一带 X-Botyard-Token，credentials omit / same-origin / no-store；
     - 统一解析契约 §0.2 错误信封 {ok:false,error:{code,message,details}}
       （也兼容扁平 {ok:false,code,message,details}），reject ApiError
       {status, code, message, details}；401/403 会话类错误通知全局会话失效；
     - SSE /api/events：用 fetch + ReadableStream 自实现（可带 X-Botyard-Token 头、
       可控制 since 与重连退避），解析 data: JSON 帧、按 seq 去重、断线指数退避
       重连（500ms→1s→2s→5s + 抖动）、since=lastSeq 补发；暴露连接状态给顶栏；
     - 心跳：每 10s POST /api/heartbeat（驱动后端空闲退出；401/403 停止并提示失效）；
     - 预览模式（preview.html）：不访问网络，call() 委托 window.BotyardMock.handle()，
       保留 Phase 1 离线静态预览体验；
     - 退出按钮调用 POST /api/shutdown。
   本文件不写死任何界面文案（错误 message 来自后端信封；网络错误用 code 标记，
   由 app.js 按 labels 键展示）。
   ========================================================================== */
(function (global) {
  'use strict';

  var TOKEN_KEY = 'botyard.token';
  var SEQ_KEY = 'botyard.lastSeq';
  var HEARTBEAT_MS = 10000;
  var MAX_RETRY_MS = 5000;
  var INITIAL_RETRY_MS = 500;

  /* 端点路由表：动作名 → [HTTP 方法, 路径]。与契约 3.x 一一对应。 */
  var ROUTES = {
    /* 基础 / 会话 */
    'bootstrap': ['GET', '/api/bootstrap'],
    'selection.set': ['POST', '/api/selection'],
    'settings.get': ['GET', '/api/settings'],
    'settings.set': ['POST', '/api/settings'],
    'env.get': ['GET', '/api/env'],
    'shutdown': ['POST', '/api/shutdown'],
    'heartbeat': ['POST', '/api/heartbeat'],

    /* 前台任务 / 事件 */
    'jobs.start': ['POST', '/api/jobs'],
    'jobs.cancel': ['POST', '/api/jobs/cancel'],

    /* 工具链 / skills */
    'toolchain.install': ['POST', '/api/toolchain/install'],
    'toolchain.cancel': ['POST', '/api/toolchain/cancel'],
    'skills.sync': ['POST', '/api/skills/sync'],

    /* 文件 / 打开 */
    'fs.list': ['GET', '/api/fs/list'],
    'open': ['POST', '/api/open'],

    /* 产品清单 */
    'products.discover': ['GET', '/api/products/discover'],
    'products.reload': ['POST', '/api/products/reload'],
    'products.scan': ['POST', '/api/products/scan'],
    'products.add': ['POST', '/api/products/add'],
    'products.edit': ['POST', '/api/products/edit'],
    'products.delete': ['POST', '/api/products/delete'],

    /* 产物管理（2b 前端使用，适配层先全部列好） */
    'artifacts.scan': ['POST', '/api/artifacts/scan'],
    'artifacts.preview': ['POST', '/api/artifacts/preview'],
    'artifacts.copy': ['POST', '/api/artifacts/copy'],
    'artifacts.cut': ['POST', '/api/artifacts/cut'],
    'artifacts.paste': ['POST', '/api/artifacts/paste'],
    'artifacts.export': ['POST', '/api/artifacts/export'],
    'artifacts.delete': ['POST', '/api/artifacts/delete'],
    'artifacts.rename': ['POST', '/api/artifacts/rename'],
    'artifacts.systemCopy': ['POST', '/api/artifacts/system-copy'],
    'artifacts.systemPaste': ['POST', '/api/artifacts/system-paste'],

    /* Git（2b 前端使用） */
    'git.branches': ['GET', '/api/git/branches'],
    'git.status': ['GET', '/api/git/status'],
    'git.fetch': ['POST', '/api/git/fetch'],
    'git.switch': ['POST', '/api/git/switch'],
    'git.pull': ['POST', '/api/git/pull'],
    'git.commit': ['POST', '/api/git/commit'],
    'git.log': ['GET', '/api/git/log'],
    'git.worktrees': ['GET', '/api/git/worktrees'],
    'git.worktrees.create': ['POST', '/api/git/worktrees/create'],
    'git.worktrees.remove': ['POST', '/api/git/worktrees/remove'],
    'git.worktrees.prune': ['POST', '/api/git/worktrees/prune'],
    'git.worktrees.repair': ['POST', '/api/git/worktrees/repair'],
    'git.worktrees.register': ['POST', '/api/git/worktrees/register'],

    /* STM32 选项字节（探针；读取 GET / 写入 POST） */
    'options.read': ['GET', '/api/options/read'],
    'options.write': ['POST', '/api/options/write'],

    /* VS Code（2b 前端使用） */
    'vscode.context': ['GET', '/api/vscode/context'],
    'vscode.plan': ['POST', '/api/vscode/plan'],
    'vscode.apply': ['POST', '/api/vscode/apply'],
    'vscode.restore': ['POST', '/api/vscode/restore'],
    'vscode.cleanup': ['POST', '/api/vscode/cleanup'],
    'vscode.deleteVariant': ['POST', '/api/vscode/delete-variant'],
    'vscode.launchText': ['GET', '/api/vscode/launch-text'],

    /* CMake（2b 前端使用） */
    'cmake.tree': ['GET', '/api/cmake/tree'],
    'cmake.read': ['GET', '/api/cmake/read'],
    'cmake.save': ['POST', '/api/cmake/save'],
    'cmake.injectGet': ['GET', '/api/cmake/inject'],
    'cmake.injectAdd': ['POST', '/api/cmake/inject/add'],
    'cmake.injectUpdate': ['POST', '/api/cmake/inject/update'],
    'cmake.injectPreview': ['POST', '/api/cmake/inject/preview'],
    'cmake.injectGenerate': ['POST', '/api/cmake/inject/generate'],
    'cmake.injectRemove': ['POST', '/api/cmake/inject/remove'],
    'cmake.cacheGet': ['GET', '/api/cmake/cache'],
    'cmake.cacheApply': ['POST', '/api/cmake/cache/apply'],

    /* 合并烧录（2b 前端使用） */
    'merge.plan': ['POST', '/api/merge/plan'],
    'merge.merge': ['POST', '/api/merge/merge'],
    'merge.flash': ['POST', '/api/merge/flash']
  };

  var cfg = {
    mode: 'app',
    token: '',
    tokenSource: 'none',
    isMock: false
  };

  var listeners = { any: [], byType: {} };
  var connectionListeners = [];
  var sessionLostListeners = [];

  var connection = 'disconnected';
  var authExpired = false;

  var sse = {
    stopped: true,
    started: false,
    controller: null,
    retryTimer: null,
    retryDelay: INITIAL_RETRY_MS,
    lastSeq: 0,
    buffer: '',
    dataLines: [],
    pendingId: null
  };

  var heartbeatTimer = null;
  var heartbeatInFlight = false;

  /* ---------------- 基础工具 ---------------- */
  function makeApiError(status, code, message, details) {
    var text = message || code || ('HTTP ' + status);
    var err = new Error(text);
    err.name = 'ApiError';
    err.status = Number(status) || 0;
    err.code = String(code || 'unknown_error');
    err.message = text;
    err.details = details === undefined ? null : details;
    return err;
  }

  function isAuthError(err) {
    if (!err) {
      return false;
    }
    if (err.status === 401) {
      return true;
    }
    return err.code === 'token_missing' || err.code === 'token_invalid' ||
      err.code === 'forbidden_host' || err.code === 'forbidden_origin';
  }

  function storageGet(key) {
    try {
      return global.sessionStorage ? (global.sessionStorage.getItem(key) || '') : '';
    } catch (err) {
      return '';
    }
  }

  function storageSet(key, value) {
    try {
      if (global.sessionStorage) {
        global.sessionStorage.setItem(key, String(value));
      }
    } catch (err) {
      /* sessionStorage 不可用时忽略，token 仍保存在内存 */
    }
  }

  function captureToken() {
    var search = global.location ? (global.location.search || '') : '';
    var params = new URLSearchParams(search);
    var fromUrl = params.get('token') || '';
    var stored = storageGet(TOKEN_KEY);
    if (fromUrl) {
      cfg.token = fromUrl;
      cfg.tokenSource = 'url';
      storageSet(TOKEN_KEY, fromUrl);
      /* 读取 URL token 后立即从地址栏移除，避免误复制/驻留历史；保留其他查询参数 */
      try {
        params.delete('token');
        var query = params.toString();
        var clean = global.location.pathname + (query ? '?' + query : '') + (global.location.hash || '');
        if (global.history && typeof global.history.replaceState === 'function') {
          global.history.replaceState(null, global.document ? global.document.title : '', clean);
        }
      } catch (err) {
        /* history.replaceState 失败不影响后续请求 */
      }
    } else if (stored) {
      cfg.token = stored;
      cfg.tokenSource = 'session';
    } else {
      cfg.token = '';
      cfg.tokenSource = 'none';
    }
  }

  function setConnection(next) {
    var value = String(next || 'disconnected');
    if (connection === value) {
      return;
    }
    connection = value;
    connectionListeners.forEach(function (fn) {
      try {
        fn(value);
      } catch (err) {
        if (global.console && console.error) {
          console.error('[build-gui] connection listener error:', err);
        }
      }
    });
  }

  function notifySessionLost(err) {
    if (authExpired) {
      return;
    }
    authExpired = true;
    stopHeartbeatInternal();
    stopEventsInternal();
    sse.started = false;
    setConnection('expired');
    sessionLostListeners.forEach(function (fn) {
      try {
        fn(err || makeApiError(401, 'token_invalid', '', null));
      } catch (error) {
        if (global.console && console.error) {
          console.error('[build-gui] session-lost listener error:', error);
        }
      }
    });
  }

  /* ---------------- 配置（由 app.js 在启动时调用） ---------------- */
  function configure(options) {
    var opts = options || {};
    cfg.mode = opts.mode || (global.document && global.document.body
      ? (global.document.body.getAttribute('data-mode') || 'app') : 'app');
    cfg.isMock = cfg.mode === 'preview';
    authExpired = false;
    sse.stopped = true;
    sse.started = false;
    sse.lastSeq = 0;
    sse.buffer = '';
    sse.dataLines = [];
    sse.pendingId = null;
    if (cfg.isMock) {
      cfg.token = '';
      cfg.tokenSource = 'mock';
      captureUrlCleanupOnly();
      setConnection('mock');
    } else {
      captureToken();
      setConnection(cfg.token ? 'disconnected' : 'no_token');
      if (!cfg.token) {
        cfg.tokenMissing = true;
      }
    }
    return api_state();
  }

  function captureUrlCleanupOnly() {
    /* 预览页不需要 token；若地址带了 token 也顺手清掉，避免误留在书签/历史 */
    try {
      var params = new URLSearchParams(global.location ? (global.location.search || '') : '');
      if (params.get('token')) {
        params.delete('token');
        var query = params.toString();
        var clean = global.location.pathname + (query ? '?' + query : '') + (global.location.hash || '');
        if (global.history && typeof global.history.replaceState === 'function') {
          global.history.replaceState(null, global.document ? global.document.title : '', clean);
        }
      }
    } catch (err) {
      /* 忽略 */
    }
  }

  function api_state() {
    return {
      mode: cfg.mode,
      isMock: cfg.isMock,
      hasToken: !!(cfg.token && !cfg.isMock),
      tokenSource: cfg.tokenSource,
      connection: connection
    };
  }

  /* ---------------- 请求发送与信封解析 ---------------- */
  function buildQuery(payload) {
    var parts = [];
    var data = payload || {};
    Object.keys(data).forEach(function (key) {
      var value = data[key];
      if (value === null || value === undefined) {
        return;
      }
      var text = typeof value === 'object' ? JSON.stringify(value) : String(value);
      parts.push(encodeURIComponent(key) + '=' + encodeURIComponent(text));
    });
    return parts.join('&');
  }

  function parseErrorEnvelope(status, data, fallbackText) {
    var body = {};
    if (data && typeof data === 'object') {
      if (data.error && typeof data.error === 'object') {
        body = data.error;
      } else {
        body = data;
      }
    }
    var code = body.code || ('http_' + status);
    var message = body.message || fallbackText || '';
    return makeApiError(status, code, message, body.details === undefined ? null : body.details);
  }

  function request(method, path, queryPayload, body) {
    if (!cfg.token) {
      var missing = makeApiError(401, 'token_missing', '', null);
      notifySessionLost(missing);
      return Promise.reject(missing);
    }
    if (authExpired) {
      return Promise.reject(makeApiError(401, 'token_invalid', '', null));
    }
    var url = path;
    if (method === 'GET') {
      var query = buildQuery(queryPayload);
      if (query) {
        url += (url.indexOf('?') >= 0 ? '&' : '?') + query;
      }
    }
    var headers = {
      'X-Botyard-Token': cfg.token,
      'Accept': 'application/json'
    };
    var options = {
      method: method,
      headers: headers,
      cache: 'no-store',
      credentials: 'omit',
      mode: 'same-origin'
    };
    if (method === 'POST') {
      headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body === undefined || body === null ? {} : body);
    }
    var retried = false;

    /* 网络层错误（浏览器 TypeError: Failed to fetch）统一标记 code=network_error，
       message 留空由 app.js 按 labels 的 error.network 展示中文提示；原始异常文本放在
       details.cause 便于排查，不再直接把英文 Failed to fetch 弹给用户。 */
    function toNetworkError(networkErr) {
      var cause = networkErr && networkErr.message ? String(networkErr.message) : '';
      return makeApiError(0, 'network_error', '', { cause: cause });
    }

    function fetchOnce() {
      return global.fetch(url, options).catch(function (networkErr) {
        /* 只读 GET 遇到瞬时网络抖动自动重试一次（POST 可能有副作用，不自动重放） */
        if (method === 'GET' && !retried) {
          retried = true;
          return new Promise(function (resolve) {
            global.setTimeout(resolve, 200);
          }).then(function () {
            return global.fetch(url, options);
          }).catch(function (retryErr) {
            throw toNetworkError(retryErr);
          });
        }
        throw toNetworkError(networkErr);
      });
    }

    return fetchOnce().then(function (response) {
      return response.text().then(function (text) {
        var data = null;
        if (text) {
          try {
            data = JSON.parse(text);
          } catch (parseErr) {
            data = null;
          }
        }
        if (!response.ok) {
          var httpErr = parseErrorEnvelope(response.status, data, response.statusText || '');
          if (isAuthError(httpErr)) {
            notifySessionLost(httpErr);
          }
          throw httpErr;
        }
        if (data && typeof data === 'object' && data.ok === false) {
          var businessErr = parseErrorEnvelope(response.status || 400, data, '');
          if (isAuthError(businessErr)) {
            notifySessionLost(businessErr);
          }
          throw businessErr;
        }
        return data && typeof data === 'object' ? data : { ok: true };
      });
    }).catch(function (err) {
      /* response.text() 读取阶段也可能抛 TypeError（连接被重置等），
         与 fetch 阶段一样归为 network_error；已带业务 code 的错误原样抛出。 */
      if (err && err.code) {
        throw err;
      }
      throw toNetworkError(err);
    });
  }

  /**
   * 统一调用入口。动作名见 ROUTES；预览模式下委托 mock.handle()。
   * @param {string} action
   * @param {object} payload
   * @returns {Promise<object>}
   */
  function call(action, payload) {
    var data = payload && typeof payload === 'object' ? payload : {};
    if (cfg.isMock) {
      var mock = global.BotyardMock;
      if (mock && typeof mock.handle === 'function') {
        var result = mock.handle(action, data);
        return Promise.resolve(result && typeof result === 'object' ? result : { ok: true, mock: true });
      }
      return Promise.resolve({ ok: true, mock: true });
    }
    var route = ROUTES[action];
    if (!route) {
      return Promise.reject(makeApiError(0, 'unknown_action', action, null));
    }
    if (route[0] === 'GET') {
      return request('GET', route[1], data, null);
    }
    return request('POST', route[1], null, data);
  }

  /* ---------------- SSE 事件流 ---------------- */
  function onEvent(type, handler) {
    if (typeof type === 'function') {
      listeners.any.push(type);
      return;
    }
    if (!listeners.byType[type]) {
      listeners.byType[type] = [];
    }
    if (typeof handler === 'function') {
      listeners.byType[type].push(handler);
    }
  }

  function onConnectionChange(handler) {
    if (typeof handler === 'function') {
      connectionListeners.push(handler);
    }
  }

  function onSessionLost(handler) {
    if (typeof handler === 'function') {
      sessionLostListeners.push(handler);
    }
  }

  function dispatchEvent(evt) {
    try {
      listeners.any.slice().forEach(function (fn) { fn(evt); });
      var typed = listeners.byType[evt.type] || [];
      typed.slice().forEach(function (fn) { fn(evt.payload || {}, evt); });
    } catch (err) {
      if (global.console && console.error) {
        console.error('[build-gui] event listener error:', err);
      }
    }
  }

  function processFrame() {
    if (!sse.dataLines.length) {
      sse.pendingId = null;
      return;
    }
    var raw = sse.dataLines.join('\n');
    sse.dataLines = [];
    sse.pendingId = null;
    var evt = null;
    try {
      evt = JSON.parse(raw);
    } catch (err) {
      return;
    }
    if (!evt || typeof evt !== 'object' || typeof evt.type !== 'string') {
      return;
    }
    var payload = evt.payload && typeof evt.payload === 'object' ? evt.payload : {};
    evt.payload = payload;
    var seq = Number(evt.seq);
    var isSinceExpired = evt.type === 'reload' && payload.reason === 'since_expired';
    if (isSinceExpired) {
      /* since_expired 帧按契约 seq=0；用 latest_seq 推进本地游标，绕过 seq 去重 */
      if (typeof payload.latest_seq === 'number' && payload.latest_seq > sse.lastSeq) {
        sse.lastSeq = payload.latest_seq;
        storageSet(SEQ_KEY, sse.lastSeq);
      }
      dispatchEvent(evt);
      return;
    }
    if (isFinite(seq) && seq > 0) {
      if (seq <= sse.lastSeq) {
        return; /* 补发/重连去重 */
      }
      sse.lastSeq = seq;
      storageSet(SEQ_KEY, sse.lastSeq);
    }
    sse.retryDelay = INITIAL_RETRY_MS;
    if (connection !== 'connected') {
      setConnection('connected');
    }
    dispatchEvent(evt);
  }

  function feedSseText(chunk) {
    sse.buffer += chunk;
    var index;
    while ((index = sse.buffer.indexOf('\n')) >= 0) {
      var line = sse.buffer.slice(0, index);
      sse.buffer = sse.buffer.slice(index + 1);
      if (line.charAt(line.length - 1) === '\r') {
        line = line.slice(0, -1);
      }
      if (line === '') {
        processFrame();
        continue;
      }
      if (line.charAt(0) === ':') {
        /* 注释心跳帧（: hb <ts>）或保活：只说明连接存活 */
        if (connection !== 'connected') {
          setConnection('connected');
        }
        sse.retryDelay = INITIAL_RETRY_MS;
        continue;
      }
      var colon = line.indexOf(':');
      var field = colon >= 0 ? line.slice(0, colon) : line;
      var value = colon >= 0 ? line.slice(colon + 1) : '';
      if (value.charAt(0) === ' ') {
        value = value.slice(1);
      }
      if (field === 'data') {
        sse.dataLines.push(value);
      } else if (field === 'id') {
        sse.pendingId = value;
      }
      /* 契约约定事件类型在 data.type 中，不使用 event: 分发；其他字段忽略 */
    }
  }

  function scheduleReconnect() {
    if (sse.stopped || authExpired || sse.retryTimer) {
      return;
    }
    var base = Math.min(MAX_RETRY_MS, sse.retryDelay);
    var jitter = Math.floor(Math.random() * 250);
    sse.retryDelay = Math.min(MAX_RETRY_MS, sse.retryDelay * 2);
    sse.retryTimer = global.setTimeout(function () {
      sse.retryTimer = null;
      connectEvents();
    }, base + jitter);
  }

  function connectEvents() {
    if (sse.stopped || authExpired || cfg.isMock || !cfg.token) {
      return;
    }
    if (sse.controller) {
      try { sse.controller.abort(); } catch (err) { /* 忽略 */ }
    }
    sse.controller = typeof global.AbortController === 'function' ? new global.AbortController() : null;
    setConnection('connecting');
    var since = sse.lastSeq > 0 ? sse.lastSeq : 0;
    var url = '/api/events?since=' + encodeURIComponent(String(since)) +
      '&token=' + encodeURIComponent(cfg.token);
    var fetchOptions = {
      method: 'GET',
      headers: {
        'X-Botyard-Token': cfg.token,
        'Accept': 'text/event-stream'
      },
      cache: 'no-store',
      credentials: 'omit',
      mode: 'same-origin'
    };
    if (sse.controller) {
      fetchOptions.signal = sse.controller.signal;
    }
    global.fetch(url, fetchOptions).then(function (response) {
      if (!response.ok) {
        var err = makeApiError(response.status, 'http_' + response.status, '', null);
        if (isAuthError(err)) {
          notifySessionLost(err);
          return null;
        }
        throw err;
      }
      if (!response.body || typeof response.body.getReader !== 'function') {
        throw makeApiError(0, 'sse_unsupported', '', null);
      }
      setConnection('connected');
      var reader = response.body.getReader();
      var decoder = new global.TextDecoder('utf-8');
      function pump() {
        return reader.read().then(function (chunk) {
          if (chunk.done) {
            throw makeApiError(0, 'sse_eof', '', null);
          }
          feedSseText(decoder.decode(chunk.value, { stream: true }));
          return pump();
        });
      }
      return pump();
    }).catch(function (err) {
      if (sse.stopped || authExpired) {
        return;
      }
      if (err && err.name === 'AbortError') {
        return;
      }
      setConnection('reconnecting');
      scheduleReconnect();
    });
  }

  function startEvents() {
    if (cfg.isMock || !cfg.token || authExpired) {
      return;
    }
    sse.stopped = false;
    sse.started = true;
    sse.lastSeq = 0;
    sse.retryDelay = INITIAL_RETRY_MS;
    sse.buffer = '';
    sse.dataLines = [];
    connectEvents();
  }

  function stopEventsInternal() {
    sse.stopped = true;
    sse.started = false;
    if (sse.retryTimer) {
      global.clearTimeout(sse.retryTimer);
      sse.retryTimer = null;
    }
    if (sse.controller) {
      try { sse.controller.abort(); } catch (err) { /* 忽略 */ }
      sse.controller = null;
    }
    sse.buffer = '';
    sse.dataLines = [];
  }

  function stopEvents() {
    stopEventsInternal();
    if (!cfg.isMock && !authExpired) {
      setConnection('disconnected');
    }
  }

  /* ---------------- 心跳（每 10s POST /api/heartbeat） ---------------- */
  function beatOnce() {
    if (cfg.isMock || !cfg.token || authExpired || heartbeatInFlight) {
      return;
    }
    heartbeatInFlight = true;
    call('heartbeat', {}).then(function () {
      heartbeatInFlight = false;
    }, function (err) {
      heartbeatInFlight = false;
      if (isAuthError(err)) {
        notifySessionLost(err);
      }
      /* 网络抖动不弹错误风暴：SSE 重连指示灯已表达连接状态 */
    });
  }

  function startHeartbeat(intervalMs) {
    stopHeartbeatInternal();
    if (cfg.isMock || !cfg.token || authExpired) {
      return;
    }
    var wait = typeof intervalMs === 'number' && intervalMs > 0 ? intervalMs : HEARTBEAT_MS;
    beatOnce();
    heartbeatTimer = global.setInterval(beatOnce, wait);
  }

  function stopHeartbeatInternal() {
    if (heartbeatTimer) {
      global.clearInterval(heartbeatTimer);
      heartbeatTimer = null;
    }
  }

  function stopHeartbeat() {
    stopHeartbeatInternal();
  }

  function stop() {
    stopHeartbeatInternal();
    stopEvents();
  }

  /* ---------------- 对外导出 ---------------- */
  var api = {
    configure: configure,
    call: call,
    getToken: function () { return cfg.token; },
    hasToken: function () { return !!(cfg.token && !cfg.isMock); },
    getState: api_state,
    getConnection: function () { return connection; },
    getLastSeq: function () { return sse.lastSeq; },
    onEvent: onEvent,
    onConnectionChange: onConnectionChange,
    onSessionLost: onSessionLost,
    startEvents: startEvents,
    stopEvents: stopEvents,
    startHeartbeat: startHeartbeat,
    stopHeartbeat: stopHeartbeat,
    stop: stop,
    routes: ROUTES,
    isMock: false,
    isMockMode: function () { return cfg.isMock; }
  };

  /* 兼容旧代码读取 api.isMock 的地方：configure 后同时更新这个属性 */
  var originalConfigure = api.configure;
  api.configure = function (options) {
    var result = originalConfigure(options);
    api.isMock = cfg.isMock;
    return result;
  };

  global.BotyardApi = api;
}(window));
