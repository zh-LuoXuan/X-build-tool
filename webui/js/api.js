/* ==========================================================================
   build-gui 前端 API 适配层（webui/js/api.js）
   --------------------------------------------------------------------------
   契约（Phase 1 冻结，Phase 2 实现）：
     - 所有后端调用统一走 call(action, payload) -> Promise<result>；
     - Phase 1 不发起任何网络请求：call() 直接委托 window.BotyardMock.handle()
       返回模拟结果（静态预览 / 静态骨架）；
     - Phase 2 把 call() 替换为 fetch('/api/...', ...) + X-Botyard-Token 请求头
       （契约见 memory/wp-html/phase1-bridge-contract.md），页面/actions.js 保持不变；
     - 本文件不写死任何 UI 文案；错误提示由调用方按 labels 键展示。
   ========================================================================== */
(function (global) {
  'use strict';

  /* 预留：Phase 2 从 ?token= / sessionStorage 读取一次性本地服务 token */
  function getToken() {
    return '';
  }

  /**
   * 统一调用入口。Phase 1 固定返回 mock 结果，不访问网络、不读写本地状态。
   * @param {string} action 动作/端点抽象名（如 'build.job.compile'）
   * @param {object} payload 请求参数
   * @returns {Promise<object>}
   */
  function call(action, payload) {
    var mock = global.BotyardMock;
    if (mock && typeof mock.handle === 'function') {
      var result = mock.handle(action, payload || {});
      if (result && typeof result.then === 'function') {
        return result;
      }
      return Promise.resolve(result);
    }
    return Promise.resolve({ ok: true, action: action, mock: false, placeholder: true });
  }

  global.BotyardApi = {
    call: call,
    getToken: getToken,
    isMock: true
  };
}(window));
