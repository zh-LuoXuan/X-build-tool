/* ==========================================================================
   build-gui 关于 / 更新检查视图（webui/js/views/about.js）
   --------------------------------------------------------------------------
   职责（第 5 批设计反馈）：
     - 「关于」模态（dialogs/about.html）：展示软件当前版本、更新信息（当前/最新版
       本、发布时间、更新说明、更新源）与版本日志（changelog）；提供手动「检查更新」
       与「更新」按钮；
     - 自动检查更新：启动/场景切换后延迟自动检查一次（ui.config.json updates.checkOnStart
       可关）；发现新版本时：
         1) 构建页「关于」按钮右上角显示小红点（#ui-build-btn-about-dot）；
         2) 窗口右下角弹出更新提示（#ui-update-toast），含版本信息、「更新」「稍后」与关闭；
     - 状态联动：手动检查结果与红点/弹窗一致——检查到已是最新时清除红点并收起提示；
       检查失败时不显示红点/提示；点「稍后/关闭」只隐藏右下角提示并记住版本号
       （同一版本不再重复弹），红点仍保留直到更新完成或无新版本；
     - 数据来源与取舍：
         · 预览模式（isMock）：完全不联网，由 mock.js 各场景 updates 数据驱动
           （default=有 0.2.0 新版本 / empty=已是最新 / error=检查失败）；
           「更新」按钮仅本地模拟（短延迟后把当前版本提升为最新版本并提示），不写文件；
         · 正式模式：读取 webui/config/ui.config.json 的 updates 节（可配置更新源）；
           若 source.manifestUrl 非空且为 http/https，会尝试 GET 该 JSON 清单（5s 超时，
           失败优雅降级为检查失败态）；默认 manifestUrl 为空时只在本地比较配置里的
           版本号，不发起任何网络请求（file:// 静态服务下也可用）；
           「更新」按钮：后端当前没有 /api/update/apply 真实升级接口，前端不假装成功，
           而是提示暂未接入在线升级并说明后续接入点（ui.config.json updates.source.note）；
     - 文案全部走 labels 键；本文件不硬编码界面文案；经典脚本（非 ES module）。
   ========================================================================== */
(function (global) {
  'use strict';

  var UI = global.BotyardUI;
  var stateApi = global.BotyardState;

  /* 时间常量：自动检查延迟让首屏先渲染完；手动检查/预览模拟更新保留短暂的过渡态，
     便于用户感知「正在检查 / 正在下载」，同时不拖慢交互（都在 1s 内完成） */
  var AUTO_CHECK_DELAY_MS = 350;
  var MANUAL_CHECK_DELAY_MS = 450;
  var UPDATE_SIMULATE_MS = 700;
  var MANIFEST_TIMEOUT_MS = 5000;

  /* 定时器与请求序号：场景切换/重复触发时清理旧定时器并用序号丢弃过期回调，
     避免旧场景的检查结果覆盖新场景状态或重复弹窗 */
  var checkTimer = null;
  var updateTimer = null;
  var checkSeq = 0;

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

  function pad2(n) {
    return n < 10 ? '0' + n : String(n);
  }

  function clockText(date) {
    var d = date || new Date();
    return pad2(d.getHours()) + ':' + pad2(d.getMinutes()) + ':' + pad2(d.getSeconds());
  }

  /* 版本号归一化：去掉可能的前导 v/V，纯数字点分比较（缺位按 0 补齐） */
  function normalizeVersion(value) {
    return String(value == null ? '' : value).trim().replace(/^v/i, '');
  }

  function compareVersions(a, b) {
    var left = normalizeVersion(a).split('.');
    var right = normalizeVersion(b).split('.');
    var len = Math.max(left.length, right.length);
    for (var i = 0; i < len; i += 1) {
      var lv = parseInt(left[i] || '0', 10);
      var rv = parseInt(right[i] || '0', 10);
      if (isNaN(lv)) {
        lv = 0;
      }
      if (isNaN(rv)) {
        rv = 0;
      }
      if (lv > rv) {
        return 1;
      }
      if (lv < rv) {
        return -1;
      }
    }
    return 0;
  }

  function versionLabel(value) {
    var v = normalizeVersion(value);
    if (!v) {
      return t('about.update.versionUnknown');
    }
    return tf('about.version.format', { version: v });
  }

  /* 更新说明/版本日志条目既可存 labels 键（推荐，随界面语言切换），也允许直接放文本 */
  function labelOrRaw(raw) {
    if (raw == null) {
      return '';
    }
    var key = String(raw);
    var st = stateApi.get();
    var labels = st.labels || {};
    if (Object.prototype.hasOwnProperty.call(labels, key)) {
      return String(labels[key]);
    }
    return key;
  }

  /* 取得 state.updates 并兜底补齐字段（state.js 已有默认值；场景重置/异常时不至于报错） */
  function updatesState() {
    var st = stateApi.get();
    if (!st.updates || typeof st.updates !== 'object') {
      st.updates = {
        status: 'idle',
        currentVersion: '',
        latestVersion: '',
        releasedAt: '',
        notes: [],
        changelog: [],
        sourceKind: '',
        sourceUrl: '',
        checkedAt: '',
        updateBusy: false,
        message: '',
        dismissedVersion: '',
        autoScheduled: false
      };
    }
    return st.updates;
  }

  function configUpdates() {
    var st = stateApi.get();
    var cfg = st.config || {};
    return (cfg.updates && typeof cfg.updates === 'object') ? cfg.updates : {};
  }

  function scenarioUpdates() {
    if (!isMock()) {
      return null;
    }
    var st = stateApi.get();
    var data = st.data;
    if (data && data.updates && typeof data.updates === 'object') {
      return data.updates;
    }
    return null;
  }

  function fallbackCurrentVersion() {
    var st = stateApi.get();
    /* 正式后端 /api/bootstrap 的 ui.version 形如 web-0.1.0；去掉 web- 前缀作为兜底版本号 */
    var v = st.ui && st.ui.version ? String(st.ui.version) : '';
    return v.replace(/^web-/i, '');
  }

  /* 从「配置（正式模式）」或「mock 场景（预览模式）」解析出基础更新模型 */
  function resolveModel() {
    var cfg = configUpdates();
    var sc = scenarioUpdates();
    var cfgLatest = (cfg.latest && typeof cfg.latest === 'object') ? cfg.latest : {};
    if (sc) {
      return {
        currentVersion: sc.currentVersion || cfg.currentVersion || fallbackCurrentVersion(),
        channel: sc.channel || cfg.channel || '',
        latestVersion: sc.latestVersion || '',
        releasedAt: sc.releasedAt || '',
        notes: Array.isArray(sc.notes) ? sc.notes.slice() : [],
        changelog: Array.isArray(sc.changelog) ? sc.changelog.slice() : [],
        checkState: sc.checkState || '',
        sourceKind: 'mock',
        sourceUrl: ''
      };
    }
    var src = (cfg.source && typeof cfg.source === 'object') ? cfg.source : {};
    var manifestUrl = src.manifestUrl ? String(src.manifestUrl) : '';
    return {
      currentVersion: cfg.currentVersion || fallbackCurrentVersion(),
      channel: cfg.channel || '',
      latestVersion: cfgLatest.version ? String(cfgLatest.version) : '',
      releasedAt: cfgLatest.releasedAt ? String(cfgLatest.releasedAt) : '',
      notes: Array.isArray(cfgLatest.notes) ? cfgLatest.notes.slice() : [],
      changelog: Array.isArray(cfg.changelog) ? cfg.changelog.slice() : [],
      checkState: '',
      sourceKind: manifestUrl ? 'manifest' : 'config',
      sourceUrl: manifestUrl
    };
  }

  /* 预览模式检查结果：直接按当前 mock 场景的 checkState 映射（不联网、不读文件） */
  function resolveMockResult(model) {
    var state = model.checkState || '';
    if (state === 'error') {
      return { status: 'error', sourceKind: 'mock' };
    }
    var hasNew = !!model.latestVersion && compareVersions(model.latestVersion, model.currentVersion) > 0;
    if (state === 'update') {
      return {
        status: hasNew ? 'update' : 'latest',
        latestVersion: hasNew ? model.latestVersion : (model.latestVersion || model.currentVersion),
        releasedAt: model.releasedAt,
        notes: model.notes,
        changelog: model.changelog,
        sourceKind: 'mock'
      };
    }
    if (state === 'latest') {
      return {
        status: 'latest',
        latestVersion: model.latestVersion || model.currentVersion,
        releasedAt: model.releasedAt,
        notes: model.notes,
        changelog: model.changelog,
        sourceKind: 'mock'
      };
    }
    /* 未指定场景状态时按版本号比较兜底 */
    return {
      status: hasNew ? 'update' : 'latest',
      latestVersion: model.latestVersion || model.currentVersion,
      releasedAt: model.releasedAt,
      notes: model.notes,
      changelog: model.changelog,
      sourceKind: 'mock'
    };
  }

  /* 正式模式：source.manifestUrl 非空（且为 http/https）时 GET JSON 清单：
     约定清单格式 { latest: { version, releasedAt, notes }, changelog: [...] }，
     也兼容直接返回 { version, releasedAt, notes }；5s 超时/网络错误/格式错误统一降级为
     「检查失败」状态（不抛未捕获异常、不产生 console.error）。 */
  function fetchManifest(model) {
    var controller = (typeof global.AbortController === 'function') ? new global.AbortController() : null;
    var timer = setTimeout(function () {
      if (controller) {
        try {
          controller.abort();
        } catch (err) { /* 忽略 */ }
      }
    }, MANIFEST_TIMEOUT_MS);
    return global.fetch(model.sourceUrl, {
      method: 'GET',
      cache: 'no-store',
      credentials: 'omit',
      mode: 'cors',
      signal: controller ? controller.signal : undefined
    }).then(function (response) {
      if (!response || !response.ok) {
        throw new Error('HTTP ' + (response ? response.status : 0));
      }
      return response.json();
    }).then(function (data) {
      var latest = (data && data.latest && typeof data.latest === 'object') ? data.latest : (data || {});
      var version = latest.version ? String(latest.version) : '';
      if (!version) {
        throw new Error('invalid manifest');
      }
      return {
        status: compareVersions(version, model.currentVersion) > 0 ? 'update' : 'latest',
        latestVersion: version,
        releasedAt: latest.releasedAt ? String(latest.releasedAt) : '',
        notes: Array.isArray(latest.notes) ? latest.notes.slice() : [],
        changelog: (data && Array.isArray(data.changelog)) ? data.changelog.slice() : model.changelog,
        sourceKind: 'manifest'
      };
    }).catch(function () {
      return { status: 'error', errorKey: 'about.update.statusError', sourceKind: 'manifest' };
    }).then(function (out) {
      clearTimeout(timer);
      return out;
    });
  }

  /* 正式模式检查结果：默认读取本地配置的版本号比较（不联网）；配置缺失则判定失败态 */
  function resolveAppCheck(model) {
    if (model.sourceKind === 'manifest' && /^https?:\/\//i.test(model.sourceUrl)) {
      return fetchManifest(model);
    }
    if (!model.currentVersion) {
      return Promise.resolve({ status: 'error', errorKey: 'about.update.statusUnavailable', sourceKind: 'config' });
    }
    if (!model.latestVersion) {
      return Promise.resolve({ status: 'error', errorKey: 'about.update.statusError', sourceKind: 'config' });
    }
    return Promise.resolve({
      status: compareVersions(model.latestVersion, model.currentVersion) > 0 ? 'update' : 'latest',
      latestVersion: model.latestVersion,
      releasedAt: model.releasedAt,
      notes: model.notes,
      changelog: model.changelog,
      sourceKind: 'config'
    });
  }

  function cancelPending() {
    if (checkTimer) {
      clearTimeout(checkTimer);
      checkTimer = null;
    }
    if (updateTimer) {
      clearTimeout(updateTimer);
      updateTimer = null;
    }
    checkSeq += 1;
  }

  function checkOnStartEnabled() {
    return configUpdates().checkOnStart !== false;
  }

  /* 按当前配置/场景重置状态（不自动检查）：切换 mock 场景或正式模式启动时调用 */
  function resetState() {
    cancelPending();
    var model = resolveModel();
    var u = updatesState();
    u.status = 'idle';
    u.currentVersion = model.currentVersion;
    u.latestVersion = model.latestVersion;
    u.releasedAt = model.releasedAt;
    u.notes = model.notes.slice();
    u.changelog = model.changelog.slice();
    u.sourceKind = model.sourceKind;
    u.sourceUrl = model.sourceUrl;
    u.checkedAt = '';
    u.updateBusy = false;
    u.message = '';
    u.dismissedVersion = '';
    u.autoScheduled = false;
    /* channel 用 labels 里的格式化模板展示，不单独存原始字符串 */
    u.channel = model.channel;
  }

  /* 执行一次检查（manual=true 表示用户点「检查更新」）：
     1) 立即进入 checking 并渲染（按钮禁用/文案切换）；
     2) 延迟后按预览 mock 或正式配置得出结果写回 state；
     3) 刷新红点/弹窗/模态；结果与状态联动（无更新/失败清除红点并收起提示）。 */
  function runCheck(manual) {
    var u = updatesState();
    if (u.status === 'checking' || u.updateBusy) {
      return;
    }
    if (checkTimer) {
      clearTimeout(checkTimer);
      checkTimer = null;
    }
    var model = resolveModel();
    u.status = 'checking';
    u.message = '';
    u.updateBusy = false;
    /* 检查期间先同步基础信息，模态不会出现旧版本号/空白 */
    u.currentVersion = model.currentVersion;
    u.channel = model.channel;
    if (!u.changelog || !u.changelog.length) {
      u.changelog = model.changelog.slice();
    }
    u.sourceKind = model.sourceKind;
    u.sourceUrl = model.sourceUrl;
    u.checkedAt = '';
    render();
    var seq = ++checkSeq;
    var delay = manual ? MANUAL_CHECK_DELAY_MS : AUTO_CHECK_DELAY_MS;
    checkTimer = setTimeout(function () {
      checkTimer = null;
      if (seq !== checkSeq) {
        return;
      }
      var pending = isMock() ? Promise.resolve(resolveMockResult(resolveModel())) : resolveAppCheck(resolveModel());
      pending.then(function (result) {
        if (seq !== checkSeq) {
          return;
        }
        var next = updatesState();
        var res = result || { status: 'error', errorKey: 'about.update.statusError' };
        var base = resolveModel();
        next.checkedAt = clockText(new Date());
        next.autoScheduled = true;
        next.sourceKind = res.sourceKind || base.sourceKind;
        next.sourceUrl = base.sourceUrl;
        next.currentVersion = base.currentVersion;
        if (res.status === 'error') {
          /* 失败：清空最新版本信息，避免把未知信息误报为「有新版本」；保留版本日志供查看 */
          next.status = 'error';
          next.latestVersion = '';
          next.releasedAt = '';
          next.notes = [];
          if (!next.changelog || !next.changelog.length) {
            next.changelog = base.changelog.slice();
          }
        } else {
          next.status = res.status;
          next.latestVersion = res.latestVersion || base.currentVersion;
          next.releasedAt = res.releasedAt || '';
          next.notes = res.notes || [];
          if (Array.isArray(res.changelog)) {
            next.changelog = res.changelog.slice();
          }
          if (next.status === 'latest' && (!next.latestVersion || compareVersions(next.latestVersion, next.currentVersion) <= 0)) {
            next.latestVersion = next.currentVersion;
          }
        }
        render();
      });
    }, delay);
  }

  /* 自动检查：每次启动/场景切换调度一次（autoScheduled 防重复） */
  function scheduleAutoCheck() {
    var u = updatesState();
    if (u.autoScheduled || !checkOnStartEnabled()) {
      return;
    }
    u.autoScheduled = true;
    if (checkTimer) {
      clearTimeout(checkTimer);
      checkTimer = null;
    }
    var seq = ++checkSeq;
    checkTimer = setTimeout(function () {
      checkTimer = null;
      if (seq !== checkSeq) {
        return;
      }
      runCheck(false);
    }, AUTO_CHECK_DELAY_MS);
  }

  function sourceText(u) {
    if (u.sourceKind === 'mock') {
      return t('about.update.sourceMock');
    }
    if (u.sourceKind === 'manifest') {
      return tf('about.update.sourceManifest', { url: u.sourceUrl || '' });
    }
    return t('about.update.sourceConfig');
  }

  function renderChangelog(u) {
    var host = el('ui-about-changelog');
    if (!host) {
      return;
    }
    host.textContent = '';
    var entries = Array.isArray(u.changelog) ? u.changelog : [];
    if (!entries.length) {
      var empty = document.createElement('p');
      empty.className = 'about-changelog__empty';
      empty.textContent = t('about.changelog.empty');
      host.appendChild(empty);
      return;
    }
    entries.forEach(function (entry, index) {
      if (!entry || typeof entry !== 'object') {
        return;
      }
      var article = document.createElement('article');
      article.className = 'about-changelog__entry' + (index === 0 ? ' is-latest' : '');
      var header = document.createElement('div');
      header.className = 'about-changelog__header';
      var ver = document.createElement('span');
      ver.className = 'about-changelog__version';
      ver.textContent = versionLabel(entry.version);
      header.appendChild(ver);
      if (index === 0) {
        var badge = document.createElement('span');
        badge.className = 'ui-badge ui-badge--info';
        badge.textContent = t('about.changelog.latestBadge');
        header.appendChild(badge);
      }
      if (entry.date) {
        var date = document.createElement('span');
        date.className = 'about-changelog__date';
        date.textContent = tf('about.changelog.dateFormat', { date: String(entry.date) });
        header.appendChild(date);
      }
      article.appendChild(header);
      var items = Array.isArray(entry.items) ? entry.items : [];
      if (items.length) {
        var list = document.createElement('ul');
        list.className = 'about-changelog__items';
        items.forEach(function (item) {
          var li = document.createElement('li');
          li.textContent = labelOrRaw(item);
          list.appendChild(li);
        });
        article.appendChild(list);
      }
      host.appendChild(article);
    });
  }

  function renderToast(u, hasUpdate) {
    var toast = el('ui-update-toast');
    if (!toast) {
      return;
    }
    /* 同一版本被用户「稍后/关闭」后不再重复弹；检查到无更新/失败时也立即收起 */
    var shouldShow = hasUpdate && u.dismissedVersion !== u.latestVersion;
    toast.hidden = !shouldShow;
    if (!shouldShow) {
      return;
    }
    setText(el('ui-update-toast-title'), tf('about.update.toastTitle', { version: versionLabel(u.latestVersion) }));
    var bodyKey = u.releasedAt ? 'about.update.toastBody' : 'about.update.toastBodyNoDate';
    setText(el('ui-update-toast-body'), tf(bodyKey, {
      current: versionLabel(u.currentVersion),
      version: versionLabel(u.latestVersion),
      date: u.releasedAt || ''
    }));
    var toastUpdate = el('ui-update-toast-update');
    if (toastUpdate) {
      toastUpdate.disabled = !!u.updateBusy;
      toastUpdate.textContent = t(u.updateBusy ? 'about.update.updating' : 'about.update.updateNow');
    }
  }

  function render() {
    var u = updatesState();
    var hasUpdate = u.status === 'update' && !!u.latestVersion &&
      compareVersions(u.latestVersion, u.currentVersion) > 0;

    /* 1) 关于按钮红点 + 可访问性提示（有新版本时 title/aria-label 补充版本号） */
    var dot = el('ui-build-btn-about-dot');
    if (dot) {
      dot.hidden = !hasUpdate;
    }
    var aboutBtn = el('ui-build-btn-about');
    if (aboutBtn) {
      if (hasUpdate) {
        aboutBtn.setAttribute('title', tf('build.actions.aboutNewTitle', { version: versionLabel(u.latestVersion) }));
        aboutBtn.setAttribute('aria-label', t('build.actions.about') + ' · ' +
          tf('about.update.toastTitle', { version: versionLabel(u.latestVersion) }));
      } else {
        aboutBtn.removeAttribute('title');
        aboutBtn.removeAttribute('aria-label');
      }
    }

    /* 2) 「关于」模态：版本、更新信息、状态、更新说明、检查/更新按钮 */
    setText(el('ui-about-current-version'), versionLabel(u.currentVersion));
    setText(el('ui-about-channel'), u.channel ? tf('about.channel.format', { channel: u.channel }) : '');
    setText(el('ui-about-update-current'), versionLabel(u.currentVersion));
    setText(el('ui-about-update-latest'), u.latestVersion ? versionLabel(u.latestVersion) : '—');
    setText(el('ui-about-update-released'), u.releasedAt || '—');

    var statusNode = el('ui-about-update-status');
    if (statusNode) {
      var statusCls = 'about-update-status';
      var statusText = '';
      if (u.status === 'checking') {
        statusText = t('about.update.checking');
      } else if (u.status === 'update' && hasUpdate) {
        statusText = tf('about.update.statusAvailable', {
          version: versionLabel(u.latestVersion),
          current: versionLabel(u.currentVersion)
        });
        statusCls += ' is-available';
      } else if (u.status === 'latest') {
        statusText = tf('about.update.statusLatest', { version: versionLabel(u.latestVersion || u.currentVersion) });
        statusCls += ' is-ok';
      } else if (u.status === 'error') {
        statusText = t('about.update.statusError');
        statusCls += ' is-error';
      } else {
        statusText = t('about.update.statusIdle');
      }
      statusNode.className = statusCls;
      statusNode.textContent = statusText;
    }

    var messageNode = el('ui-about-update-message');
    if (messageNode) {
      messageNode.textContent = u.message || '';
      messageNode.hidden = !u.message;
    }

    var notesWrap = el('ui-about-update-notes');
    var notesList = el('ui-about-update-notes-list');
    if (notesWrap && notesList) {
      notesList.textContent = '';
      var noteItems = (u.status === 'error') ? [] : (u.notes || []);
      noteItems.forEach(function (item) {
        var li = document.createElement('li');
        li.textContent = labelOrRaw(item);
        notesList.appendChild(li);
      });
      notesWrap.hidden = !noteItems.length;
    }

    var checkBtn = el('ui-about-check');
    if (checkBtn) {
      checkBtn.disabled = (u.status === 'checking') || !!u.updateBusy;
      checkBtn.textContent = t(u.status === 'checking' ? 'about.update.checking'
        : (u.checkedAt ? 'about.update.recheck' : 'about.update.check'));
    }

    var updateBtn = el('ui-about-update-now');
    if (updateBtn) {
      updateBtn.hidden = !hasUpdate;
      updateBtn.disabled = !!u.updateBusy;
      updateBtn.textContent = t(u.updateBusy ? 'about.update.updating' : 'about.update.updateNow');
    }

    setText(el('ui-about-last-checked'), u.checkedAt ? tf('about.update.checkedAt', { time: u.checkedAt }) : '');
    setText(el('ui-about-source'), sourceText(u));

    renderChangelog(u);
    renderToast(u, hasUpdate);
  }

  function open() {
    render();
    UI.openDialog('ui-dlg-about');
  }

  /* 手动「检查更新」 */
  function check() {
    runCheck(true);
  }

  /* 手动「更新」：预览下本地模拟；正式模式如实提示尚未接入在线升级 */
  function updateNow() {
    var u = updatesState();
    if (u.updateBusy || u.status !== 'update') {
      return;
    }
    u.updateBusy = true;
    u.message = '';
    render();
    if (isMock()) {
      var targetVersion = u.latestVersion;
      var seq = checkSeq;
      if (updateTimer) {
        clearTimeout(updateTimer);
      }
      updateTimer = setTimeout(function () {
        updateTimer = null;
        if (seq !== checkSeq) {
          return;
        }
        var next = updatesState();
        next.updateBusy = false;
        next.currentVersion = targetVersion || next.currentVersion;
        next.status = 'latest';
        next.checkedAt = clockText(new Date());
        next.dismissedVersion = '';
        next.message = tf('about.update.previewDone', { version: versionLabel(next.currentVersion) });
        render();
        UI.toast('success', tf('about.update.previewDone', { version: versionLabel(next.currentVersion) }));
      }, UPDATE_SIMULATE_MS);
      return;
    }
    /* 正式模式：不假装升级成功；立即恢复按钮并提示手动下载/后续接入点 */
    u.updateBusy = false;
    u.message = t('about.update.actualUnavailable');
    render();
    UI.toast('info', t('about.update.actualUnavailable'));
  }

  /* 右下角更新提示的关闭/稍后：记住当前版本号，同一版本不再重复弹窗；红点保留 */
  function dismissToast() {
    var u = updatesState();
    if (u.latestVersion) {
      u.dismissedVersion = u.latestVersion;
    }
    render();
  }

  /* 预览场景切换后调用：按新场景重置状态并重新自动检查 */
  function onScenarioApplied() {
    resetState();
    render();
    scheduleAutoCheck();
  }

  /* 正式模式启动后调用（不依赖是否有后端 token：本地静态服务下也可查看关于与检查配置） */
  function init() {
    resetState();
    render();
    scheduleAutoCheck();
  }

  global.BotyardViews = global.BotyardViews || {};
  global.BotyardViews.about = {
    render: render,
    open: open,
    check: check,
    updateNow: updateNow,
    dismissToast: dismissToast,
    init: init,
    onScenarioApplied: onScenarioApplied,
    compareVersions: compareVersions
  };
}(window));
