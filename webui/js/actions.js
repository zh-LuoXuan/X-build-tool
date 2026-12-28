/* ==========================================================================
   build-gui 前端动作注册表（webui/js/actions.js）
   --------------------------------------------------------------------------
   约定：
     - HTML 只用 data-action="<动作名>"，事件由 vendor/botyard-ui/js/ui-core.js 统一委托到这里；
     - 本文件覆盖 webui/ 下所有 HTML 片段里的 data-action（check_ui.py 强制校验）；
     - Phase 1 只做静态骨架与最小占位交互（切页签、开关模态、渲染 mock 数据、
       复制示例文本等），不调用任何真实后端/工具链/文件写操作；
     - 所有 UI 文案通过 BotyardUI.labelText(<labels 键>) 读取，不在本文件硬编码中文；
     - Phase 2 把占位 handler 替换为 BotyardApi.call(...) + SSE 事件处理即可。
   ========================================================================== */
(function () {
  'use strict';

  var UI = window.BotyardUI;

  function t(key) {
    return UI.labelText(key);
  }

  function app() {
    return window.BotyardApp || null;
  }

  function placeholderToast() {
    UI.toast('info', t('common.phase1.placeholder'));
  }

  function callAndPlaceholder(action, payload) {
    if (window.BotyardApi && typeof window.BotyardApi.call === 'function') {
      window.BotyardApi.call(action, payload || {}).then(function () {
        placeholderToast();
      });
    } else {
      placeholderToast();
    }
  }

  function openDialogFromElement(ctx) {
    var id = ctx.element && ctx.element.getAttribute('data-dialog');
    if (id) {
      UI.openDialog(id);
    }
  }

  function closeClosestDialog(ctx) {
    var id = ctx.element && ctx.element.getAttribute('data-dialog');
    if (id) {
      UI.closeDialog(id);
      return;
    }
    var node = ctx.element;
    while (node && node.nodeType === 1) {
      if (String(node.tagName).toLowerCase() === 'dialog') {
        UI.closeDialog(node);
        return;
      }
      node = node.parentElement;
    }
  }

  function copyWithToast(text) {
    UI.copyText(text || '').then(function (ok) {
      UI.toast(ok ? 'success' : 'error', t(ok ? 'common.phase1.copied' : 'common.phase1.copyFailed'));
    });
  }

  window.BotyardUI.registerActions({
    /* ---------------- 应用壳 / 通用 ---------------- */
    'app.view.select': function (ctx) {
      var view = ctx.element.getAttribute('data-tab') || 'build';
      if (app()) {
        app().showView(view);
      }
    },
    'app.dialog.close': function (ctx) {
      closeClosestDialog(ctx);
    },
    'app.shutdown': function () {
      placeholderToast();
    },

    /* ---------------- 预览页（preview.html 专用） ---------------- */
    'preview.scenario.select': function (ctx) {
      var name = ctx.element.getAttribute('data-scenario') || 'default';
      if (app()) {
        app().applyScenario(name);
      }
    },
    'preview.dialog.open': function (ctx) {
      openDialogFromElement(ctx);
    },
    'preview.theme.toggle': function (ctx) {
      if (app()) {
        app().toggleTheme(ctx.element);
      } else {
        placeholderToast();
      }
    },

    /* ---------------- 构建页 ---------------- */
    'build.product.select': function (ctx) {
      if (app()) {
        app().selectProduct(ctx.element.getAttribute('data-product-id') || '');
      }
    },
    'build.entry.select': function (ctx) {
      if (app()) {
        app().selectEntry(ctx.element.getAttribute('data-preset') || '');
      }
    },
    'build.products.rescan': function (ctx) {
      callAndPlaceholder('products.scan', {});
    },
    'build.products.manage': function () {
      UI.openDialog('ui-dlg-products');
    },
    'build.artifacts.manage': function () {
      UI.openDialog('ui-dlg-artifacts');
    },
    'build.products.add': function () {
      UI.openDialog('ui-dlg-dir-browser');
    },
    'build.products.worktree': function () {
      UI.openDialog('ui-dlg-git-worktree');
    },
    'build.elf.refresh': function () {
      placeholderToast();
    },
    'build.entries.delete-variant': function () {
      placeholderToast();
    },
    'build.packet.change': function () {
      UI.openDialog('ui-dlg-dir-browser');
    },
    'build.packet.default': function () {
      if (app()) {
        app().resetPacketRoot();
      }
      placeholderToast();
    },
    'build.job.configure': function (ctx) {
      callAndPlaceholder('jobs.configure', {});
    },
    'build.job.compile': function () {
      callAndPlaceholder('jobs.compile', {});
    },
    'build.job.flash': function () {
      callAndPlaceholder('jobs.flash', {});
    },
    'build.job.debug': function () {
      callAndPlaceholder('jobs.debug', {});
    },
    'build.job.compile-flash': function () {
      callAndPlaceholder('jobs.compile_flash', {});
    },
    'build.job.compile-flash-debug': function () {
      callAndPlaceholder('jobs.debug_all', {});
    },
    'build.job.test': function () {
      callAndPlaceholder('jobs.test', {});
    },
    'build.job.stop': function () {
      callAndPlaceholder('jobs.cancel', {});
    },
    'build.job.clean': function () {
      callAndPlaceholder('jobs.clean', {});
    },
    'build.merge.open': function () {
      UI.openDialog('ui-dlg-merge');
    },
    'build.shortcuts.open': function () {
      UI.openDialog('ui-dlg-shortcuts');
    },
    'build.log.clear': function () {
      if (app()) {
        app().clearLog();
      }
    },
    'build.log.copy-command': function () {
      var state = window.BotyardState ? window.BotyardState.get() : null;
      copyWithToast(state ? state.lastCommand : '');
    },
    'build.log.copy-all': function () {
      var bodies = UI.qsa('[data-bind="log.body"]');
      var text = bodies.length ? UI.getLogText(bodies[0]) : '';
      copyWithToast(text);
    },
    'build.log.open-dir': function () {
      placeholderToast();
    },
    'build.log.diag': function () {
      placeholderToast();
    },

    /* ---------------- 环境页 ---------------- */
    'env.refresh': function () {
      callAndPlaceholder('env.refresh', {});
    },
    'env.skills.sync': function () {
      callAndPlaceholder('skills.sync', {});
    },
    'env.toolchain.install': function () {
      callAndPlaceholder('toolchain.install', {});
    },
    'env.toolchain.cancel': function () {
      callAndPlaceholder('toolchain.cancel', {});
    },

    /* ---------------- VS Code 页 ---------------- */
    'vscode.product.refresh': function () {
      placeholderToast();
    },
    'vscode.preview': function () {
      placeholderToast();
    },
    'vscode.generate': function () {
      callAndPlaceholder('vscode.apply', {});
    },
    'vscode.restore': function () {
      callAndPlaceholder('vscode.restore', {});
    },
    'vscode.cleanup': function () {
      callAndPlaceholder('vscode.cleanup', {});
    },
    'vscode.copy-launch': function () {
      var state = window.BotyardState ? window.BotyardState.get() : null;
      var text = state && state.vscode && state.vscode.preview ? state.vscode.preview.launch : '';
      copyWithToast(text);
    },
    'vscode.preview.tab': function (ctx) {
      if (app()) {
        app().showVscodePreview(ctx.element.getAttribute('data-tab') || 'presets');
      }
    },
    'vscode.variant.custom': function () {
      placeholderToast();
    },
    'vscode.variant.restore': function () {
      placeholderToast();
    },

    /* ---------------- CMake 页 ---------------- */
    'cmake.refresh': function () {
      callAndPlaceholder('cmake.refresh', {});
    },
    'cmake.subtab.select': function (ctx) {
      if (app()) {
        app().showCmakeSubtab(ctx.element.getAttribute('data-subtab') || 'edit');
      }
    },
    'cmake.tree.toggle': function (ctx) {
      if (app()) {
        app().toggleTreeNode(ctx.element);
      }
    },
    'cmake.file.open': function (ctx) {
      if (app()) {
        app().openCmakeFile(ctx.element.getAttribute('data-path') || '');
      }
    },
    'cmake.editor.find-next': function () {
      placeholderToast();
    },
    'cmake.editor.replace': function () {
      placeholderToast();
    },
    'cmake.editor.replace-all': function () {
      placeholderToast();
    },
    'cmake.editor.save': function () {
      callAndPlaceholder('cmake.save', {});
    },
    'cmake.editor.save-configure': function () {
      callAndPlaceholder('cmake.save', { configure: true });
    },
    'cmake.editor.vscode': function () {
      callAndPlaceholder('open.vscode', {});
    },
    'cmake.inject.add-dir': function () {
      UI.openDialog('ui-dlg-dir-browser');
    },
    'cmake.inject.add-file': function () {
      UI.openDialog('ui-dlg-dir-browser');
    },
    'cmake.inject.add-define': function () {
      placeholderToast();
    },
    'cmake.inject.path.up': function () {
      placeholderToast();
    },
    'cmake.inject.path.down': function () {
      placeholderToast();
    },
    'cmake.inject.path.remove': function () {
      placeholderToast();
    },
    'cmake.inject.define.up': function () {
      placeholderToast();
    },
    'cmake.inject.define.down': function () {
      placeholderToast();
    },
    'cmake.inject.define.remove': function () {
      placeholderToast();
    },
    'cmake.inject.preview': function () {
      placeholderToast();
    },
    'cmake.inject.generate': function () {
      callAndPlaceholder('cmake.inject.generate', {});
    },
    'cmake.inject.generate-configure': function () {
      callAndPlaceholder('cmake.inject.generate', { configure: true });
    },
    'cmake.inject.remove': function () {
      callAndPlaceholder('cmake.inject.remove', {});
    },
    'cmake.cache.refresh': function () {
      placeholderToast();
    },
    'cmake.cache.apply': function () {
      callAndPlaceholder('cmake.cache.apply', {});
    },
    'cmake.cache.edit': function () {
      placeholderToast();
    },

    /* ---------------- 产品管理模态 ---------------- */
    'products.add-pending': function () {
      placeholderToast();
    },
    'products.scan': function () {
      UI.openDialog('ui-dlg-dir-browser');
    },
    'products.edit': function () {
      if (app()) {
        app().showProductsEditor(true);
      } else {
        placeholderToast();
      }
    },
    'products.delete': function () {
      placeholderToast();
    },
    'products.open-json': function () {
      callAndPlaceholder('open.products_json', {});
    },
    'products.editor.save': function () {
      callAndPlaceholder('products.edit', {});
    },
    'products.editor.cancel': function () {
      if (app()) {
        app().showProductsEditor(false);
      }
    },

    /* ---------------- 产物管理模态 ---------------- */
    'artifacts.refresh': function () {
      callAndPlaceholder('artifacts.scan', {});
    },
    'artifacts.tree.select': function () {
      placeholderToast();
    },
    'artifacts.view': function () {
      placeholderToast();
    },
    'artifacts.open': function () {
      callAndPlaceholder('open.file', {});
    },
    'artifacts.open-folder': function () {
      callAndPlaceholder('open.folder', {});
    },
    'artifacts.copy': function () {
      placeholderToast();
    },
    'artifacts.cut': function () {
      placeholderToast();
    },
    'artifacts.paste': function () {
      placeholderToast();
    },
    'artifacts.delete': function () {
      placeholderToast();
    },
    'artifacts.rename': function () {
      placeholderToast();
    },
    'artifacts.system-copy': function () {
      callAndPlaceholder('artifacts.system_copy', {});
    },
    'artifacts.system-paste': function () {
      callAndPlaceholder('artifacts.system_paste', {});
    },
    'artifacts.paste-to': function () {
      UI.openDialog('ui-dlg-dir-browser');
    },
    'artifacts.export-to': function () {
      UI.openDialog('ui-dlg-dir-browser');
    },
    'artifacts.copy-path': function () {
      placeholderToast();
    },
    'artifacts.select-all': function () {
      if (app()) {
        app().toggleArtifactChecks(true);
      }
    },
    'artifacts.clear-select': function () {
      if (app()) {
        app().toggleArtifactChecks(false);
      }
    },

    /* ---------------- 合并烧录模态 ---------------- */
    'merge.reset-base': function () {
      if (app()) {
        app().resetMergeBase();
      }
    },
    'merge.run': function () {
      callAndPlaceholder('merge.merge', {});
    },
    'merge.flash': function () {
      callAndPlaceholder('merge.flash', {});
    },
    'merge.retry': function () {
      callAndPlaceholder('merge.flash', { retry: true });
    },

    /* ---------------- Git 对话框组 ---------------- */
    'git.branch.open': function () {
      UI.openDialog('ui-dlg-git-branch');
    },
    'git.fetch': function () {
      callAndPlaceholder('git.fetch', {});
    },
    'git.pull.open': function () {
      UI.openDialog('ui-dlg-git-pull');
    },
    'git.commit.open': function () {
      UI.openDialog('ui-dlg-git-commit');
    },
    'git.history.open': function () {
      UI.openDialog('ui-dlg-git-history');
    },
    'git.worktree.open': function () {
      UI.openDialog('ui-dlg-git-worktree');
    },
    'git.branch.refresh': function () {
      placeholderToast();
    },
    'git.branch.switch': function () {
      callAndPlaceholder('git.switch', {});
    },
    'git.pull.run': function () {
      callAndPlaceholder('git.pull', {});
    },
    'git.commit.select-all': function () {
      if (app()) {
        app().toggleGitCommitChecks(true);
      }
    },
    'git.commit.select-none': function () {
      if (app()) {
        app().toggleGitCommitChecks(false);
      }
    },
    'git.commit.run': function () {
      callAndPlaceholder('git.commit', {});
    },
    'git.history.refresh': function () {
      placeholderToast();
    },
    'git.history.copy': function () {
      var state = window.BotyardState ? window.BotyardState.get() : null;
      var text = state && state.git ? state.git.history : '';
      copyWithToast(text);
    },
    'git.worktree.create': function () {
      if (app()) {
        app().showWorktreeCreateForm(true);
      }
    },
    'git.worktree.create-confirm': function () {
      callAndPlaceholder('git.worktrees.create', {});
    },
    'git.worktree.create-cancel': function () {
      if (app()) {
        app().showWorktreeCreateForm(false);
      }
    },
    'git.worktree.remove': function () {
      callAndPlaceholder('git.worktrees.remove', {});
    },
    'git.worktree.prune': function () {
      callAndPlaceholder('git.worktrees.prune', {});
    },
    'git.worktree.repair': function () {
      callAndPlaceholder('git.worktrees.repair', {});
    },
    'git.worktree.register': function () {
      callAndPlaceholder('git.worktrees.register', {});
    },
    'git.worktree.refresh': function () {
      placeholderToast();
    },

    /* ---------------- 快捷键模态 ---------------- */
    'shortcuts.set': function () {
      placeholderToast();
    },
    'shortcuts.clear': function () {
      placeholderToast();
    },
    'shortcuts.clear-all': function () {
      if (app()) {
        app().clearAllShortcuts();
      }
    },

    /* ---------------- 通用目录浏览器 ---------------- */
    'dirbrowser.up': function () {
      placeholderToast();
    },
    'dirbrowser.go': function () {
      placeholderToast();
    },
    'dirbrowser.entry.open': function () {
      placeholderToast();
    },
    'dirbrowser.add-selected': function () {
      placeholderToast();
    },
    'dirbrowser.add-current': function () {
      placeholderToast();
    }
  });
}());
