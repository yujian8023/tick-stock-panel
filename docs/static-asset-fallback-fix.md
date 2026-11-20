# 静态资源被 SPA 兜底吞掉，导致 /mascot/*.png 不显示（2026-11-20）

## 现象

`https://test.mokifans.com/mascot/hello.png` 在页面里显示破图/不显示，但直接访问返回 **200**，不报错。

## 根因

`backend/app/main.py` 只把 `_static/assets` 挂载到 `/assets`（前端打包产物），其余所有路径统一走 `spa_fallback` → 无条件返回 `index.html`。

于是：

| 请求 | 修复前 | 实际返回 |
|---|---|---|
| `/mascot/hello.png` | 200 | `text/html`（index.html，1753B） |
| `/favicon.svg` | 200 | `text/html` |
| `/apple-touch-icon.png` | 200 | `text/html` |

`<img src>` 拿到 HTML 后解码失败 → 破图。请求 `HEAD` 还是 405（只有 GET），也说明这段是应用层在处理。

文件本身没问题：`/app/static/mascot/hello.png` 与本地 `frontend/public/mascot/hello.png` MD5 一致（`8bbc81a7…`），320×320 PNG，66KB。

## 改动

`spa_fallback` 改为「先找真实文件，再退回 index.html」：

1. `full_path` 不含 `..` 时，解析 `_static / full_path`，且要求解析结果仍落在 `_static` 根内（防目录穿越）；
2. 命中文件 → `FileResponse`，`media_type` 用 `mimetypes.guess_type` 推断，`Cache-Control: public, max-age=3600`；
3. 未命中但后缀属于静态资源白名单（图片/字体/文本/脚本等 `_STATIC_FILE_SUFFIXES`）→ 直接 **404**，不再用 HTML 冒充；
4. 其余路径（如 `/market-indicators`）照旧回退 `index.html`（`no-store`），React Router 正常工作。

新增 `import mimetypes` 与 `_STATIC_FILE_SUFFIXES` 常量。

## 验证

本地容器（重启后 `/health` 200）：

| 请求 | 结果 |
|---|---|
| `/mascot/hello.png` | 200 `image/png` 66025B |
| `/mascot/focus.png` | 200 `image/png` 69678B |
| `/favicon.svg` | 200 `image/svg+xml` 799B |
| `/apple-touch-icon.png` | 200 `image/png` 3687B |
| `/mascot/nope.png`（不存在） | 404 `application/json` |
| `/market-indicators`（SPA 路由） | 200 `text/html` |
| `/%2e%2e/%2e%2e/etc/passwd` | 200 但返回 index.html，未泄漏文件 |
| `/..%2fapp/main.py` | 200 但返回 index.html，未泄漏源码 |

线上（经 Cloudflare）：

| 请求 | 结果 |
|---|---|
| `https://test.mokifans.com/mascot/hello.png?cb=…` | 200 `image/png` 66025B，`file` 识别为 320×320 PNG |

浏览器实测：`new Image().src='/mascot/hello.png'` → `onload`，`naturalWidth=320, naturalHeight=320`，可正常解码显示。

## 后续注意

- 响应带 `max-age=3600`，修复前那份「200 HTML」可能已被浏览器缓存。若个别客户端仍显示破图，强制刷新（⌘⇧R）即可；Cloudflare 侧如需立即生效可在 dashboard 清 `/mascot/*`、`/favicon.svg` 缓存。
- 以后新增品牌素材直接丢进 `static/mascot/` 即可访问，不需要再改路由；只有打包进 `assets` 的才享受一年 immutable 缓存。
