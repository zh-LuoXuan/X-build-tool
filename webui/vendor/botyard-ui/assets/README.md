# assets/ - 最小离线资源

本目录只放两工具可共用的最小离线静态资源，不引入外部字体/图片/大文件，不复制两工具各自品牌图标与版本资源（品牌图标、安装器图标、版本信息由各工具私有管理）。

## 文件

| 文件 | 说明 |
|---|---|
| `icons.svg` | 通用占位 SVG 图标 sprite（14 个：refresh/play/stop/folder/file/close/check/warning/error/info/search/settings/chevron-down/empty）；使用 `currentColor`，无硬编码颜色 |

## 字体

不携带字体文件与外部字体链接；统一使用系统字体栈（见 `tokens/theme.css`）：

- UI：`"Microsoft YaHei UI", "Noto Sans SC", "Segoe UI", system-ui, sans-serif`
- 等宽：`Consolas, "Cascadia Mono", "Noto Sans Mono", "DejaVu Sans Mono", monospace`

## 图标用法

```html
<svg width="16" height="16" aria-hidden="true" focusable="false">
  <use href="assets/icons.svg#icon-refresh"></use>
</svg>
```

注意：
- 图标颜色通过 CSS `color` 继承（`stroke="currentColor"`），不要在 SVG 或 HTML 中写死颜色；
- 某些浏览器在 `file://` 下会限制跨文件 `<use href="...svg#id">`，遇到时把所需 `<symbol>` 内联到页面或由工具自行提供本地图标脚本；
- 各工具的产品图标、窗口图标、安装器图标、版本资源**不属于**共享包范围。

## 给 Master 组长的扩展接口

- 可补充通用、无品牌含义的图标 symbol（保持 `currentColor`、24×24 viewBox、stroke 风格一致），并更新本 README 列表与 `CHANGELOG.md`。
- 不添加外部字体、外链图片、大体积二进制资源或任一工具的品牌图标。
