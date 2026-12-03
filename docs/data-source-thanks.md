# 数据源致谢（宣传页）

## 背景

平台的行情、指标与资讯来自多家公开数据提供方。未登录宣传页留一处克制的署名，既说明数据从哪来，也向提供方致谢；不放外链，避免把第三方站点当成产品入口。登录后的工作台（看板）不加这行，避免占用产品界面。

## 位置

- 文件：`frontend/src/components/DataSourceThanks.tsx`
- 挂载：`frontend/src/pages/Landing.tsx`，页脚品牌/入口区下方、合规声明“仅供学习研究，不构成投资建议”上方，带 `border-t` 分隔线。
- 只在未登录访问 `/` 时出现（`PublicRoot` 判定未登录才渲染 `Landing`）。

## 文案与清单

> 数据支持 fuyao（扶摇） · 东方财富 · TickFlow · 新浪财经 · 同花顺 等　感谢以上数据源长期提供数据与接口支持

清单来自后端实际调用的域名（`fuyao` 自建 provider、`eastmoney` 系含天天基金、`api.tickflow.org`、`finance.sina.com.cn`、`10jqka`），按接入权重排序，不表示排名。新增/下线数据源只改 `DATA_SOURCES` 一处。

## 样式约束

- `text-[11px]`、沿用页脚灰阶（`#8E8899` / `#7E7888` / `#5F5A68`），与合规声明同层，不抢先视觉。
- 不渲染 `<a>`，不引入第三方 logo 图片。

## 验证

- `src/components/DataSourceThanks.test.tsx`：包含全部数据源与致谢文案，且无外链。
- `src/pages/Landing.test.tsx`：整页渲染后页脚出现致谢文案，合规声明仍在。
- 看板已移除该行，实测登录态 `/` 页面文本中不再出现“数据支持 / 谨致感谢”。
- `tsc -b`、`vite build` 通过，静态资源已部署。
- 宣传页为未登录态才能看到，登录会话下无法直接截图，视觉验证以整页渲染测试为准。
