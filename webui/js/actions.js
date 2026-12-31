/* ==========================================================================
   build-gui 前端动作注册表（webui/js/actions.js）
   --------------------------------------------------------------------------
   约定：
     - HTML 只用 data-action="<动作名>"，事件由 vendor/botyard-ui/js/ui-core.js
       统一委托到这里；本文件覆盖 webui/ 下所有 HTML 片段/动态渲染元素的
       data-action；
     - 动作处理器只做分发：真实交互在 js/views/*.js（vscode/cmake/git/
       artifacts/products/merge/shortcuts/dir_browser）与 views/build.js、
       views/env.js；非法/预览场景给出占位提示，不假装已接后端；
     - preview.html 模式下所有动作仍由各视图按 isMock() 走本地演示或占位提示；
     - 所有 UI 文案通过 BotyardUI.labelText(<labels 键>) 读取，本文件不写死中文。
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

  function views() {
    return window.BotyardViews || {};
  }

  function api() {
    return window.BotyardApi;
  }

  function isMock() {
    return !!(window.BotyardApi && window.BotyardApi.isMock);
  }

  function placeholderToast() {
    UI.toast('info', t(isMock() ? 'common.phase1.placeholder' : 'common.phase2b.placeholder'));
  }

  function showError(err, fallbackKey) {
    if (app() && app().showError) {
      app().showError(err, fallbackKey);
    } else if (err) {
      UI.toast('error', err.message || t('error.unknown'));
    }
  }

  function hideProductMenu() {
    if (app() && app().hideProductMenu) {
      app().hideProductMenu();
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

  function copyWithToast(text, successKey) {
    UI.copyText(text || '').then(function (ok) {
      if (ok) {
        UI.toast('success', successKey || t('common.phase1.copied'));
      } else {
        UI.toast('error', t('common.phase1.copyFailed'));
      }
    });
  }

  function viewAction(name, method, ctx) {
    var v = views()[name];
    if (v && typeof v[method] === 'function') {
      v[method](ctx);
      return true;
    }
    return false;
  }

  function openDirBrowser(options) {
    var v = views().dirbrowser;
    if (v && v.open) {
      v.open(options);
    }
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
      if (app() && app().shutdown) {
        app().shutdown();
      } else {
        placeholderToast();
      }
    },

    /* ---------------- 预览页（preview.html 专用） ---------------- */
    'preview.scenario.select': function (ctx) {
      var name = ctx.element.getAttribute('data-scenario') || 'default';
      if (app()) {
        app().applyScenario(name);
      }
    },
    'preview.dialog.open': function (ctx) {
      var id = ctx.element && ctx.element.getAttribute('data-dialog');
      if (id) {
        if (id === 'ui-dlg-products' && views().products && views().products.open) {
          views().products.open();
        } else if (id === 'ui-dlg-artifacts' && views().artifacts && views().artifacts.open) {
          views().artifacts.open();
        } else if (id === 'ui-dlg-merge' && views().merge && views().merge.open) {
          views().merge.open();
        } else if (id === 'ui-dlg-git-branch' && views().git && views().git.openBranch) {
          views().git.openBranch();
        } else if (id === 'ui-dlg-git-pull' && views().git && views().git.openPull) {
          views().git.openPull();
        } else if (id === 'ui-dlg-git-commit' && views().git && views().git.openCommit) {
          views().git.openCommit();
        } else if (id === 'ui-dlg-git-history' && views().git && views().git.openHistory) {
          views().git.openHistory();
        } else if (id === 'ui-dlg-git-worktree' && views().git && views().git.openWorktree) {
          views().git.openWorktree();
        } else if (id === 'ui-dlg-shortcuts' && views().shortcuts && views().shortcuts.open) {
          views().shortcuts.open();
        } else if (id === 'ui-dlg-about' && views().about && views().about.open) {
          /* 第 5 批：关于模态需先渲染版本/更新信息再打开 */
          views().about.open();
        } else {
          UI.openDialog(id);
        }
      }
    },
    'preview.theme.toggle': function (ctx) {
      if (app()) {
        app().toggleTheme(ctx.element);
      } else {
        placeholderToast();
      }
    },

    /* ---------------- 构建页（Phase 2a 真实交互） ---------------- */
    'build.product.select': function (ctx) {
      if (app()) {
        app().selectProduct(ctx.element.getAttribute('data-product-id') || '');
      }
    },
    'build.entry.select': function (ctx) {
      if (app()) {
        app().selectEntry(ctx.element.getAttribute('data-preset') || '', ctx.event || null);
      }
    },
    'build.products.rescan': function () {
      if (app() && app().rescanProducts) {
        app().rescanProducts();
      } else {
        placeholderToast();
      }
    },
    'build.products.manage': function () {
      if (views().products && views().products.open) {
        views().products.open();
      } else {
        UI.openDialog('ui-dlg-products');
      }
    },
    'build.artifacts.manage': function () {
      if (views().artifacts && views().artifacts.open) {
        views().artifacts.open();
      } else {
        UI.openDialog('ui-dlg-artifacts');
      }
    },
    'build.products.add': function () {
      hideProductMenu();
      if (isMock()) {
        placeholderToast();
        return;
      }
      openDirBrowser({
        mode: 'dirs',
        multi: true,
        excludeRegistered: true,
        titleKey: 'build.products.addTitle',
        confirmKey: 'build.products.addSelected',
        showCurrent: true,
        onPick: function (paths) {
          var v = views().products;
          if (v && v.addDirs) {
            v.addDirs(paths);
          }
        }
      });
    },
    'build.products.worktree': function () {
      hideProductMenu();
      if (views().git && views().git.openWorktree) {
        views().git.openWorktree();
      } else {
        UI.openDialog('ui-dlg-git-worktree');
      }
    },
    'build.elf.refresh': function () {
      if (app() && app().refreshElfs) {
        app().refreshElfs();
      } else {
        placeholderToast();
      }
    },
    'build.entries.delete-variant': function () {
      if (views().vscode && views().vscode.deleteVariant) {
        views().vscode.deleteVariant();
      } else {
        placeholderToast();
      }
    },
    'build.packet.change': function () {
      if (isMock()) {
        placeholderToast();
        return;
      }
      var st = window.BotyardState ? window.BotyardState.get() : {};
      var initial = (st.packet && (st.packet.root || st.packet.effectiveRoot)) || '';
      openDirBrowser({
        mode: 'dirs',
        multi: false,
        initialPath: initial,
        titleKey: 'build.packet.changeTitle',
        confirmKey: 'dirbrowser.select',
        showCurrent: true,
        onPick: function (paths) {
          if (!paths || !paths.length) {
            return;
          }
          var current = window.BotyardState.get();
          current.packet = current.packet || {};
          current.packet.root = paths[0];
          if (views().build && views().build.savePacket) {
            views().build.savePacket({ notify: true });
          }
          if (views().build && views().build.render) {
            views().build.render();
          }
        }
      });
    },
    'build.packet.default': function () {
      if (app() && app().resetPacketRoot) {
        app().resetPacketRoot();
      } else {
        UI.toast('info', t('common.phase1.placeholder'));
      }
    },
    'build.job.configure': function () {
      if (app()) app().runJob('configure');
    },
    'build.job.compile': function () {
      if (app()) app().runJob('compile');
    },
    'build.job.flash': function () {
      if (app()) app().runJob('flash');
    },
    'build.job.debug': function () {
      if (app()) app().runJob('debug');
    },
    'build.job.compile-flash': function () {
      if (app()) app().runJob('compile_flash');
    },
    'build.job.compile-flash-debug': function () {
      if (app()) app().runJob('debug_all');
    },
    'build.job.test': function () {
      if (app()) app().runJob('test');
    },
    'build.job.stop': function () {
      if (app()) app().stopJob();
    },
    'build.job.clean': function () {
      if (app()) app().runJob('clean');
    },
    'build.merge.open': function () {
      if (views().merge && views().merge.open) {
        views().merge.open();
      } else {
        UI.openDialog('ui-dlg-merge');
      }
    },
    'build.options.open': function () {
      if (views().options && views().options.open) {
        views().options.open();
      } else {
        UI.openDialog('ui-dlg-options');
      }
    },
    'options.read': function () {
      if (views().options && views().options.read) {
        views().options.read();
      } else {
        placeholderToast();
      }
    },
    'options.write': function () {
      if (views().options && views().options.write) {
        views().options.write();
      } else {
        placeholderToast();
      }
    },
    'options.reset': function () {
      if (views().options && views().options.resetEdits) {
        views().options.resetEdits();
      } else {
        placeholderToast();
      }
    },
    'build.shortcuts.open': function () {
      if (views().shortcuts && views().shortcuts.open) {
        views().shortcuts.open();
      } else {
        UI.openDialog('ui-dlg-shortcuts');
      }
    },
    /* 第 5 批设计反馈：关于 / 更新检查相关动作（views/about.js） */
    'build.about.open': function () {
      if (views().about && views().about.open) {
        views().about.open();
      } else {
        UI.openDialog('ui-dlg-about');
      }
    },
    'about.check': function () {
      if (views().about && views().about.check) {
        views().about.check();
      } else {
        placeholderToast();
      }
    },
    'about.update': function () {
      if (views().about && views().about.updateNow) {
        views().about.updateNow();
      } else {
        placeholderToast();
      }
    },
    'about.toast.close': function () {
      if (views().about && views().about.dismissToast) {
        views().about.dismissToast();
      }
    },
    'build.log.clear': function () {
      if (app()) {
        app().clearLog();
      }
    },
    'build.log.copy-command': function () {
      if (app()) {
        app().copyCommand();
      }
    },
    'build.log.copy-all': function () {
      if (app()) {
        app().copyLog();
      } else {
        var bodies = UI.qsa('[data-bind="log.body"]');
        copyWithToast(bodies.length ? UI.getLogText(bodies[0]) : '');
      }
    },
    'build.log.open-dir': function () {
      if (app()) {
        app().openLogDir();
      }
    },
    'build.log.diag': function (ctx) {
      if (app() && app().openDiag) {
        app().openDiag(ctx);
      } else {
        placeholderToast();
      }
    },

    /* ---------------- 环境页（Phase 2a 真实交互 + skills 仓库目录） ---------------- */
    'env.refresh': function () {
      if (app() && app().refreshEnv) {
        app().refreshEnv();
      } else {
        placeholderToast();
      }
    },
    'env.skills.sync': function () {
      if (app() && app().syncSkills) {
        app().syncSkills();
      } else {
        placeholderToast();
      }
    },
    'env.skills.choose': function () {
      if (isMock()) {
        placeholderToast();
        return;
      }
      openDirBrowser({
        mode: 'dirs',
        multi: false,
        titleKey: 'env.skills.chooseTitle',
        confirmKey: 'dirbrowser.select',
        showCurrent: true,
        onPick: function (paths) {
          if (!paths || !paths.length) {
            return;
          }
          var st = window.BotyardState.get();
          st.skills = st.skills || { running: false, last: '' };
          if (st.skills.running) {
            UI.toast('info', t('env.skills.busy'));
            return;
          }
          st.skills.running = true;
          if (app() && app().updateControls) {
            app().updateControls();
          }
          api().call('skills.sync', { root: paths[0], auto: false }).then(function () {
            if (st.settings) {
              st.settings.skills_root = paths[0];
            }
            UI.toast('info', t('env.skills.accepted'));
          }, function (err) {
            st.skills.running = false;
            if (app() && app().updateControls) {
              app().updateControls();
            }
            if (err && err.code === 'skills_busy') {
              UI.toast('info', t('env.skills.busy'));
              return;
            }
            showError(err, 'env.skills.chooseFailed');
          });
        }
      });
    },
    'env.toolchain.install': function () {
      if (app() && app().installToolchain) {
        app().installToolchain();
      } else {
        placeholderToast();
      }
    },
    'env.toolchain.cancel': function () {
      if (app() && app().cancelToolchain) {
        app().cancelToolchain();
      } else {
        placeholderToast();
      }
    },

    /* ---------------- VS Code 页（2b-1 真实交互） ---------------- */
    'vscode.product.refresh': function () {
      if (views().vscode && views().vscode.refresh) {
        views().vscode.refresh();
      } else {
        placeholderToast();
      }
    },
    'vscode.preview': function () {
      if (views().vscode && views().vscode.preview) {
        views().vscode.preview({});
      } else {
        placeholderToast();
      }
    },
    'vscode.generate': function () {
      if (views().vscode && views().vscode.apply) {
        views().vscode.apply();
      } else {
        placeholderToast();
      }
    },
    'vscode.restore': function () {
      if (views().vscode && views().vscode.restore) {
        views().vscode.restore();
      } else {
        placeholderToast();
      }
    },
    'vscode.cleanup': function () {
      if (views().vscode && views().vscode.cleanup) {
        views().vscode.cleanup();
      } else {
        placeholderToast();
      }
    },
    'vscode.copy-launch': function () {
      if (views().vscode && views().vscode.copyLaunch) {
        views().vscode.copyLaunch();
      } else {
        placeholderToast();
      }
    },
    'vscode.preview.tab': function (ctx) {
      if (app()) {
        app().showVscodePreview(ctx.element.getAttribute('data-tab') || 'presets');
      }
    },
    'vscode.variant.custom': function (ctx) {
      var name = ctx.element.getAttribute('data-variant') || '';
      if (views().vscode && views().vscode.customVariant) {
        views().vscode.customVariant(name);
      } else {
        placeholderToast();
      }
    },
    'vscode.variant.restore': function (ctx) {
      var name = ctx.element.getAttribute('data-variant') || '';
      if (views().vscode && views().vscode.restoreVariant) {
        views().vscode.restoreVariant(name);
      } else {
        placeholderToast();
      }
    },

    /* ---------------- CMake 页（2b-2 真实交互） ---------------- */
    'cmake.refresh': function () {
      if (views().cmake && views().cmake.refreshAll) {
        views().cmake.refreshAll();
      } else {
        placeholderToast();
      }
    },
    'cmake.subtab.select': function (ctx) {
      var subtab = ctx.element.getAttribute('data-subtab') || 'edit';
      if (app() && app().showCmakeSubtab) {
        app().showCmakeSubtab(subtab);
      } else if (views().cmake && views().cmake.showCmakeSubtab) {
        views().cmake.showCmakeSubtab(subtab);
      }
    },
    'cmake.tree.toggle': function (ctx) {
      if (isMock()) {
        if (app() && app().toggleTreeNode) {
          app().toggleTreeNode(ctx.element);
        }
        return;
      }
      var path = ctx.element.getAttribute('data-path') || '';
      if (views().cmake && views().cmake.toggleTree) {
        views().cmake.toggleTree(path);
      }
    },
    'cmake.file.open': function (ctx) {
      var path = ctx.element.getAttribute('data-path') || '';
      if (views().cmake && views().cmake.openFile) {
        views().cmake.openFile(path);
      } else {
        placeholderToast();
      }
    },
    'cmake.editor.find-next': function () {
      if (views().cmake && views().cmake.findNext) {
        views().cmake.findNext();
      } else {
        placeholderToast();
      }
    },
    'cmake.editor.replace': function () {
      if (views().cmake && views().cmake.replaceOne) {
        views().cmake.replaceOne();
      } else {
        placeholderToast();
      }
    },
    'cmake.editor.replace-all': function () {
      if (views().cmake && views().cmake.replaceAll) {
        views().cmake.replaceAll();
      } else {
        placeholderToast();
      }
    },
    'cmake.editor.save': function () {
      if (views().cmake && views().cmake.save) {
        views().cmake.save(false);
      } else {
        placeholderToast();
      }
    },
    'cmake.editor.save-configure': function () {
      if (views().cmake && views().cmake.save) {
        views().cmake.save(true);
      } else {
        placeholderToast();
      }
    },
    'cmake.editor.vscode': function () {
      if (views().cmake && views().cmake.openInVscode) {
        views().cmake.openInVscode();
      } else {
        placeholderToast();
      }
    },
    'cmake.inject.add-dir': function () {
      if (isMock()) {
        placeholderToast();
        return;
      }
      openDirBrowser({
        mode: 'dirs',
        multi: false,
        titleKey: 'cmake.inject.addDirTitle',
        confirmKey: 'dirbrowser.select',
        showCurrent: true,
        onPick: function (paths) {
          if (views().cmake && views().cmake.injectAddPaths) {
            views().cmake.injectAddPaths(paths);
          }
        }
      });
    },
    'cmake.inject.add-file': function () {
      if (isMock()) {
        placeholderToast();
        return;
      }
      openDirBrowser({
        mode: 'files',
        multi: true,
        titleKey: 'cmake.inject.addFileTitle',
        confirmKey: 'cmake.inject.addFileConfirm',
        showCurrent: false,
        onPick: function (paths) {
          if (views().cmake && views().cmake.injectAddPaths) {
            views().cmake.injectAddPaths(paths);
          }
        }
      });
    },
    'cmake.inject.add-define': function () {
      if (views().cmake && views().cmake.addDefine) {
        views().cmake.addDefine();
      } else {
        placeholderToast();
      }
    },
    'cmake.inject.path.up': function (ctx) {
      var index = Number(ctx.element.getAttribute('data-index'));
      if (views().cmake && views().cmake.moveInject) {
        var st = window.BotyardState.get();
        views().cmake.moveInject((st.cmake && st.cmake.injectPaths) || [], index, -1, false);
      }
    },
    'cmake.inject.path.down': function (ctx) {
      var index = Number(ctx.element.getAttribute('data-index'));
      if (views().cmake && views().cmake.moveInject) {
        var st = window.BotyardState.get();
        views().cmake.moveInject((st.cmake && st.cmake.injectPaths) || [], index, 1, false);
      }
    },
    'cmake.inject.path.remove': function (ctx) {
      var index = Number(ctx.element.getAttribute('data-index'));
      if (views().cmake && views().cmake.removeInjectAt) {
        views().cmake.removeInjectAt(index, false);
      }
    },
    'cmake.inject.define.up': function (ctx) {
      var index = Number(ctx.element.getAttribute('data-index'));
      if (views().cmake && views().cmake.moveInject) {
        var st = window.BotyardState.get();
        views().cmake.moveInject((st.cmake && st.cmake.injectDefines) || [], index, -1, true);
      }
    },
    'cmake.inject.define.down': function (ctx) {
      var index = Number(ctx.element.getAttribute('data-index'));
      if (views().cmake && views().cmake.moveInject) {
        var st = window.BotyardState.get();
        views().cmake.moveInject((st.cmake && st.cmake.injectDefines) || [], index, 1, true);
      }
    },
    'cmake.inject.define.remove': function (ctx) {
      var index = Number(ctx.element.getAttribute('data-index'));
      if (views().cmake && views().cmake.removeInjectAt) {
        views().cmake.removeInjectAt(index, true);
      }
    },
    'cmake.inject.preview': function () {
      if (views().cmake && views().cmake.previewInject) {
        views().cmake.previewInject();
      } else {
        placeholderToast();
      }
    },
    'cmake.inject.generate': function () {
      if (views().cmake && views().cmake.generateInject) {
        views().cmake.generateInject(false);
      } else {
        placeholderToast();
      }
    },
    'cmake.inject.generate-configure': function () {
      if (views().cmake && views().cmake.generateInject) {
        views().cmake.generateInject(true);
      } else {
        placeholderToast();
      }
    },
    'cmake.inject.remove': function () {
      if (views().cmake && views().cmake.removeInject) {
        views().cmake.removeInject();
      } else {
        placeholderToast();
      }
    },
    'cmake.cache.refresh': function () {
      if (views().cmake && views().cmake.loadCache) {
        views().cmake.loadCache();
      } else {
        placeholderToast();
      }
    },
    'cmake.cache.apply': function () {
      if (views().cmake && views().cmake.applyCache) {
        views().cmake.applyCache();
      } else {
        placeholderToast();
      }
    },
    'cmake.cache.edit': function (ctx) {
      var name = ctx.element.getAttribute('data-name') || '';
      if (views().cmake && views().cmake.editCache) {
        views().cmake.editCache(name);
      } else {
        placeholderToast();
      }
    },

    /* ---------------- 产品管理模态（2b-6 真实交互） ---------------- */
    'products.row.select': function (ctx) {
      if (views().products && views().products.onRowClick) {
        views().products.onRowClick(ctx);
      }
    },
    'products.pending.check': function (ctx) {
      if (views().products && views().products.onPendingCheck) {
        views().products.onPendingCheck(ctx);
      }
    },
    'products.add-pending': function () {
      if (views().products && views().products.addPending) {
        views().products.addPending();
      } else {
        placeholderToast();
      }
    },
    'products.scan': function () {
      if (views().products && views().products.scan) {
        views().products.scan();
      } else {
        placeholderToast();
      }
    },
    'products.edit': function () {
      if (views().products && views().products.edit) {
        views().products.edit();
      } else {
        placeholderToast();
      }
    },
    'products.delete': function () {
      if (views().products && views().products.deleteRecord) {
        views().products.deleteRecord();
      } else {
        placeholderToast();
      }
    },
    'products.open-json': function () {
      if (views().products && views().products.openJson) {
        views().products.openJson();
      } else {
        placeholderToast();
      }
    },
    'products.editor.save': function () {
      if (views().products && views().products.saveEditor) {
        views().products.saveEditor();
      } else {
        placeholderToast();
      }
    },
    'products.editor.cancel': function () {
      if (views().products && views().products.cancelEdit) {
        views().products.cancelEdit();
      }
    },

    /* ---------------- 产物管理模态（2b-4 真实交互） ---------------- */
    'artifacts.refresh': function () {
      if (views().artifacts && views().artifacts.scan) {
        views().artifacts.scan();
      } else {
        placeholderToast();
      }
    },
    'artifacts.tree.select': function (ctx) {
      if (views().artifacts && views().artifacts.onTreeSelect) {
        views().artifacts.onTreeSelect(ctx);
      }
    },
    'artifacts.row.click': function (ctx) {
      if (views().artifacts && views().artifacts.onRowClick) {
        views().artifacts.onRowClick(ctx);
      }
    },
    'artifacts.row.check': function (ctx) {
      if (views().artifacts && views().artifacts.onRowCheck) {
        views().artifacts.onRowCheck(ctx);
      }
    },
    'artifacts.sort': function (ctx) {
      if (views().artifacts && views().artifacts.onSort) {
        views().artifacts.onSort(ctx);
      }
    },
    'artifacts.view': function () {
      if (views().artifacts && views().artifacts.viewSelected) {
        views().artifacts.viewSelected();
      } else {
        placeholderToast();
      }
    },
    'artifacts.open': function () {
      if (views().artifacts && views().artifacts.openSelected) {
        views().artifacts.openSelected();
      } else {
        placeholderToast();
      }
    },
    'artifacts.open-folder': function () {
      if (views().artifacts && views().artifacts.openFolderSelected) {
        views().artifacts.openFolderSelected();
      } else {
        placeholderToast();
      }
    },
    'artifacts.copy': function () {
      if (views().artifacts && views().artifacts.copySelected) {
        views().artifacts.copySelected(false);
      } else {
        placeholderToast();
      }
    },
    'artifacts.cut': function () {
      if (views().artifacts && views().artifacts.copySelected) {
        views().artifacts.copySelected(true);
      } else {
        placeholderToast();
      }
    },
    'artifacts.paste': function () {
      if (views().artifacts && views().artifacts.pasteSelected) {
        views().artifacts.pasteSelected();
      } else {
        placeholderToast();
      }
    },
    'artifacts.delete': function () {
      if (views().artifacts && views().artifacts.deleteSelected) {
        views().artifacts.deleteSelected();
      } else {
        placeholderToast();
      }
    },
    'artifacts.rename': function () {
      if (views().artifacts && views().artifacts.renameSelected) {
        views().artifacts.renameSelected();
      } else {
        placeholderToast();
      }
    },
    'artifacts.system-copy': function () {
      if (views().artifacts && views().artifacts.systemCopy) {
        views().artifacts.systemCopy();
      } else {
        placeholderToast();
      }
    },
    'artifacts.system-paste': function () {
      if (views().artifacts && views().artifacts.systemPaste) {
        views().artifacts.systemPaste();
      } else {
        placeholderToast();
      }
    },
    'artifacts.paste-to': function () {
      if (views().artifacts && views().artifacts.pasteTo) {
        views().artifacts.pasteTo();
      } else {
        placeholderToast();
      }
    },
    'artifacts.export-to': function () {
      if (views().artifacts && views().artifacts.exportTo) {
        views().artifacts.exportTo();
      } else {
        placeholderToast();
      }
    },
    'artifacts.copy-path': function () {
      if (views().artifacts && views().artifacts.copyPath) {
        views().artifacts.copyPath();
      } else {
        placeholderToast();
      }
    },
    'artifacts.select-all': function () {
      if (views().artifacts && views().artifacts.selectAll) {
        views().artifacts.selectAll();
      }
    },
    'artifacts.clear-select': function () {
      if (views().artifacts && views().artifacts.clearSelection) {
        views().artifacts.clearSelection();
      }
    },
    'artifacts.add-files': function () {
      if (views().artifacts && views().artifacts.addFiles) {
        views().artifacts.addFiles();
      } else {
        placeholderToast();
      }
    },

    /* ---------------- 合并烧录模态（2b-5 真实交互） ---------------- */
    'merge.reset-base': function () {
      if (views().merge && views().merge.resetBase) {
        views().merge.resetBase();
      } else if (app() && app().resetMergeBase) {
        app().resetMergeBase();
      }
    },
    'merge.run': function () {
      if (views().merge && views().merge.runMerge) {
        views().merge.runMerge();
      } else {
        placeholderToast();
      }
    },
    'merge.flash': function () {
      if (views().merge && views().merge.flash) {
        views().merge.flash();
      } else {
        placeholderToast();
      }
    },
    'merge.retry': function () {
      if (views().merge && views().merge.retryFlash) {
        views().merge.retryFlash();
      } else {
        placeholderToast();
      }
    },

    /* ---------------- Git 五对话框组（2b-3 真实交互） ---------------- */
    'git.branch.open': function () {
      hideProductMenu();
      if (views().git && views().git.openBranch) {
        views().git.openBranch();
      } else {
        UI.openDialog('ui-dlg-git-branch');
      }
    },
    'git.fetch': function () {
      hideProductMenu();
      if (views().git && views().git.fetchProduct) {
        views().git.fetchProduct();
      } else {
        placeholderToast();
      }
    },
    'git.pull.open': function () {
      hideProductMenu();
      if (views().git && views().git.openPull) {
        views().git.openPull();
      } else {
        UI.openDialog('ui-dlg-git-pull');
      }
    },
    'git.commit.open': function () {
      hideProductMenu();
      if (views().git && views().git.openCommit) {
        views().git.openCommit();
      } else {
        UI.openDialog('ui-dlg-git-commit');
      }
    },
    'git.history.open': function () {
      hideProductMenu();
      if (views().git && views().git.openHistory) {
        views().git.openHistory();
      } else {
        UI.openDialog('ui-dlg-git-history');
      }
    },
    'git.worktree.open': function () {
      hideProductMenu();
      if (views().git && views().git.openWorktree) {
        views().git.openWorktree();
      } else {
        UI.openDialog('ui-dlg-git-worktree');
      }
    },
    'git.branch.refresh': function () {
      if (views().git && views().git.loadBranches) {
        views().git.loadBranches();
      } else {
        placeholderToast();
      }
    },
    'git.branch.row.select': function (ctx) {
      if (views().git && views().git.selectBranch) {
        views().git.selectBranch(ctx);
      }
    },
    'git.branch.switch': function () {
      if (views().git && views().git.switchBranch) {
        views().git.switchBranch();
      } else {
        placeholderToast();
      }
    },
    'git.pull.run': function () {
      if (views().git && views().git.runPull) {
        views().git.runPull();
      } else {
        placeholderToast();
      }
    },
    'git.commit.select-all': function () {
      if (views().git && views().git.toggleCommitChecks) {
        views().git.toggleCommitChecks(true);
      }
    },
    'git.commit.select-none': function () {
      if (views().git && views().git.toggleCommitChecks) {
        views().git.toggleCommitChecks(false);
      }
    },
    'git.commit.run': function () {
      if (views().git && views().git.runCommit) {
        views().git.runCommit();
      } else {
        placeholderToast();
      }
    },
    'git.history.refresh': function () {
      if (views().git && views().git.loadLog) {
        views().git.loadLog();
      } else {
        placeholderToast();
      }
    },
    'git.history.copy': function () {
      if (views().git && views().git.copyHistory) {
        views().git.copyHistory();
      } else {
        placeholderToast();
      }
    },
    'git.worktree.create': function () {
      if (views().git && views().git.showCreateForm) {
        views().git.showCreateForm(true);
      } else if (app() && app().showWorktreeCreateForm) {
        app().showWorktreeCreateForm(true);
      }
    },
    'git.worktree.browse-path': function () {
      if (isMock()) {
        placeholderToast();
        return;
      }
      openDirBrowser({
        mode: 'dirs',
        multi: false,
        titleKey: 'git.worktree.browseTitle',
        confirmKey: 'dirbrowser.select',
        showCurrent: true,
        onPick: function (paths) {
          if (paths && paths.length) {
            var input = document.getElementById('ui-git-worktree-new-path');
            if (input) {
              input.value = paths[0];
            }
          }
        }
      });
    },
    'git.worktree.create-confirm': function () {
      if (views().git && views().git.worktreeCreateConfirm) {
        views().git.worktreeCreateConfirm();
      } else {
        placeholderToast();
      }
    },
    'git.worktree.create-cancel': function () {
      if (views().git && views().git.showCreateForm) {
        views().git.showCreateForm(false);
      } else if (app() && app().showWorktreeCreateForm) {
        app().showWorktreeCreateForm(false);
      }
    },
    'git.worktree.row.select': function (ctx) {
      if (views().git && views().git.selectWorktree) {
        views().git.selectWorktree(ctx);
      }
    },
    'git.worktree.remove': function () {
      if (views().git && views().git.worktreeRemove) {
        views().git.worktreeRemove();
      } else {
        placeholderToast();
      }
    },
    'git.worktree.prune': function () {
      if (views().git && views().git.worktreePrune) {
        views().git.worktreePrune();
      } else {
        placeholderToast();
      }
    },
    'git.worktree.repair': function () {
      if (views().git && views().git.worktreeRepair) {
        views().git.worktreeRepair();
      } else {
        placeholderToast();
      }
    },
    'git.worktree.register': function () {
      if (views().git && views().git.worktreeRegister) {
        views().git.worktreeRegister();
      } else {
        placeholderToast();
      }
    },
    'git.worktree.refresh': function () {
      if (views().git && views().git.loadWorktrees) {
        views().git.loadWorktrees();
      } else {
        placeholderToast();
      }
    },

    /* ---------------- 快捷键模态（2b-6 真实交互） ---------------- */
    'shortcuts.set': function (ctx) {
      var action = ctx.element.getAttribute('data-key') || '';
      if (views().shortcuts && views().shortcuts.startCapture) {
        views().shortcuts.startCapture(action);
      } else {
        placeholderToast();
      }
    },
    'shortcuts.clear': function (ctx) {
      var action = ctx.element.getAttribute('data-key') || '';
      if (views().shortcuts && views().shortcuts.clearAction) {
        views().shortcuts.clearAction(action);
      } else {
        placeholderToast();
      }
    },
    'shortcuts.clear-all': function () {
      if (views().shortcuts && views().shortcuts.clearAll) {
        views().shortcuts.clearAll();
      } else {
        placeholderToast();
      }
    },

    /* ---------------- 通用目录浏览器（2b-6 真实交互） ---------------- */
    'dirbrowser.up': function () {
      if (views().dirbrowser && views().dirbrowser.up) {
        views().dirbrowser.up();
      } else {
        placeholderToast();
      }
    },
    'dirbrowser.go': function () {
      if (views().dirbrowser && views().dirbrowser.go) {
        views().dirbrowser.go();
      } else {
        placeholderToast();
      }
    },
    'dirbrowser.entry.open': function (ctx) {
      if (views().dirbrowser && views().dirbrowser.onEntryClick) {
        views().dirbrowser.onEntryClick(ctx);
      } else {
        placeholderToast();
      }
    },
    'dirbrowser.add-selected': function () {
      if (views().dirbrowser && views().dirbrowser.confirmSelection) {
        views().dirbrowser.confirmSelection();
      } else {
        placeholderToast();
      }
    },
    'dirbrowser.add-current': function () {
      if (views().dirbrowser && views().dirbrowser.addCurrent) {
        views().dirbrowser.addCurrent();
      } else {
        placeholderToast();
      }
    }
  });
}());
