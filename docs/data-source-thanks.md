# 数据源致谢（首页 / 看板）

## 背景

平台的行情、指标与资讯来自多家公开数据提供方。产品里留一处克制的署名，既说明数据从哪来，也向提供方致谢；不放外链，避免把第三方站点当成产品入口。

## 位置

| 场景 | 文件 | 位置 |
| --- | --- | --- |
| 登录后首页（看板，`/`） | `frontend/src/pages/Dashboard.tsx` | 组件面网格之后、页面最底部，一条 10px 的弱化页脚行 |
| 未登录首页（宣传页，`/`） | `frontend/src/pages/Landing.tsx` | 页脚品牌/入口区下方、合规声明上方，带上分隔线 |

两处共用一个组件 `frontend/src/components/DataSourceThanks.tsx`，`variant` 区分深色营销底（`landing`）与主题色工作台（`app`）。

## 文案与清单

- 看板：`数据支持 fuyao（扶摇） · 东方财富 · TickFlow · 新浪财经 · 同花顺 等　谨致感谢`
- 宣传页：`数据支持 fuyao（扶摇） · 东方财富 · TickFlow · 新浪财经 · 同花顺 等　感谢以上数据源长期提供数据与接口支持`

清单来自后端实际调用的域名（`fuyao` 自建 provider、`eastmoney` 系含天天基金、`api.tickflow.org`、`finance.sina.com.cn`、`10jqka`），按接入权重排序，不表示排名。新增/下线数据源只改 `DATA_SOURCES` 一处，两个页面同时生效。

## 样式约束

- 看板版：`text-[10px]`、`text-muted/70`、上方 1px 分隔线、左对齐，避免与右下角桌宠按钮重叠；不抢卡片内容的视觉层级。
- 宣传页版：`text-[11px]`、沿用页脚灰阶（`#8E8899` / `#7E7888` / `#5F5A68`），与“仅供学习研究，不构成投资建议”同层。
- 两版都不渲染 `<a>`，不引入第三方 logo 图片。

## 验证

- `src/components/DataSourceThanks.test.tsx`（2 项）：两版都包含全部数据源与致谢文案，且无外链。
- `src/pages/Landing.test.tsx`（1 项）：整页渲染后页脚出现致谢文案，合规声明仍在。
- 看板实测：`/` 滚到底部可见“数据支持 fuyao（扶摇）· 东方财富 · TickFlow · 新浪财经 · 同花顺 等 谨致感谢”；`tsc -b`、`vite build` 通过，静态资源已部署。
- 宣传页为未登录态才能看到，登录会话下无法直接截图，验证以整页渲染测试为准。
