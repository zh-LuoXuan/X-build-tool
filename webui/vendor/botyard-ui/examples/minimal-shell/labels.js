/* 最小示例壳页 - 内嵌文案（与 labels.zh-CN.json 保持一致）
 * 原因：示例页可直接以 file:// 打开，浏览器在 file:// 下不能 fetch 本地 JSON；
 * 正式工具若运行在本地 HTTP 服务下，可改为加载 JSON 或由后端注入。
 */
window.BOTYARD_LABELS = {
  "common.log.title": "日志",
  "common.log.clear": "清空",
  "common.log.autoScroll": "自动滚动",
  "common.dialog.close": "关闭",
  "common.statusbar.errors": "错误",
  "common.statusbar.warnings": "警告",
  "common.toast.region": "通知",
  "example.title": "最小示例壳页",
  "example.subtitle": "演示两工具如何 vendor 引用共享包",
  "example.refresh": "刷新示例",
  "example.status.ready": "就绪",
  "example.card.title": "示例卡片",
  "example.card.body": "本页只引用共享包的 tokens、components、ui-core.js，演示最小组合方式；页面专属逻辑在 actions.js 中注册。",
  "example.primary": "示例操作",
  "example.table.title": "示例表格",
  "example.table.name": "名称",
  "example.table.status": "状态",
  "example.table.ready": "就绪",
  "example.table.running": "处理中",
  "example.dialog.open": "打开对话框",
  "example.dialog.title": "示例对话框",
  "example.dialog.message": "这是一个最小示例对话框，用于演示共享组件组合方式。",
  "example.dialog.cancel": "取消",
  "example.dialog.confirm": "确定",
  "example.dialog.confirmed": "已确认（示例提示）",
  "example.toast.refreshed": "示例已刷新",
  "example.toast.primary": "示例操作已执行",
  "example.toast.shortcut": "快捷键 F2 已触发（示例）"
};
