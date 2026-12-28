/* 最小示例壳页 - 动作注册与页面专属交互（无业务逻辑、无后端调用） */
(function () {
  'use strict';

  var UI = window.BotyardUI;

  function t(key) {
    return UI.labelText(key);
  }

  UI.registerActions({
    'example.refresh': function () {
      UI.byId('ui-example-status-text').textContent = t('example.status.ready');
      UI.toast('info', t('example.toast.refreshed'));
    },
    'example.primary': function () {
      UI.toast('success', t('example.toast.primary'));
    },
    'example.dialog.open': function () {
      UI.openDialog('ui-example-dialog');
    },
    'example.dialog.close': function () {
      UI.closeDialog('ui-example-dialog');
    },
    'example.dialog.confirm': function () {
      UI.closeDialog('ui-example-dialog');
      UI.toast('success', t('example.dialog.confirmed'));
    },
    'example.log.clear': function () {
      UI.clearLog(UI.byId('ui-example-log-body'));
    },
    'example.toast': function () {
      UI.toast('info', t('example.toast.shortcut'));
    }
  });

  /* 与 ui.config.json 的 shortcuts.F2 对应；浏览器保留键请勿绑定 */
  UI.registerShortcut('F2', 'example.toast');

  UI.ready(function () {
    UI.setLabels(window.BOTYARD_LABELS || {});
  });
}());
