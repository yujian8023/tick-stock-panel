# 注册页吉祥物透明底

> 日期：2026-12-03 ｜ 范围：`/login`、`/register` 顶部品牌区的招手蜡烛仔

## 问题

`frontend/public/mascot/hello.png` 原图带白色方形背景，在暗色登录 / 注册页上显示为一块白底方块，和页面风格不协调。

## 处理

1. 用 MediaKit `remove-image-background` 对原图做通用场景抠图，输出 320×320 透明 PNG。
2. 文件由 `hello.png` 重命名为 `hello-transparent.png`，避免 Cloudflare 与浏览器继续命中旧图缓存。
3. `frontend/src/pages/Auth.tsx` 引用改为 `/mascot/hello-transparent.png`。
4. 图片样式由 `rounded-2xl` + `shadow` 改为 `drop-shadow`，让阴影沿主体轮廓而不是整个 96×96 方框扩散。

## 验证

- `npx tsc --noEmit`：通过。
- `npm run build`：成功。
- `./scripts/local_deploy.sh --fe-only`：健康检查就绪。
- `/register` 页面：图片 `naturalWidth=320`，透明底正常，红色投影贴合主体轮廓，原白底方块消失。
- 线上 `/mascot/hello-transparent.png`：返回 PNG，`hasAlpha=yes`。

## 留痕

- 代码与图片：2026-12-03 提交到 `main`。
- 镜像 tag：`tsp-secondary:dev-20261203-landing`（已随本次静态资源更新重新固化）。

## 品牌文字调整（2026-12-03）

注册 / 登录页吉祥物下方标题由「蜡烛仔 AI」改为「蜡烛仔」，右侧保留红色「AI」小标，避免标题与角标重复出现两个 AI。
