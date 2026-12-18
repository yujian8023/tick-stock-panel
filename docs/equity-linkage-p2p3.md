# 股权关联 P2/P3：查询 API 与前端页面

> 2026-12-18。P1 已经把 F10 十大股东与实控人建成 `data/equity/graph.sqlite`，但只有 CLI 能看。
> 本文记录 P2（查询层 + HTTP API）与 P3（`/equity-link` 页面与入口串联）的落地口径。

## 1. 后端查询层

`backend/app/services/equity_graph.py` 尾部新增只读查询层，用 `file:...?mode=ro` 打开 sqlite，不碰构建逻辑。

| 函数 | 作用 | 关键点 |
| --- | --- | --- |
| `_clean_name()` | 去掉行情简称的 `XD/XR/DR` 前缀 | 行情表简称被前缀挤掉末字（`600519` 显示 `XD贵州茅`），只在查询输出层清洗，不改 `instruments` 原表 |
| `_db()` | 只读连接 | 文件缺失返回 `None`，由调用方转 503，不抛异常穿透到 500 |
| `query_symbol()` | 个股视图 | 实控人 + 集团规模 + 关联股票 + 十大股东/十大流通股东 |
| `query_groups()` | 实控人集团列表 | `HAVING COUNT(*) >= min_members`，按成员数倒序，`q` 走参数化 `LIKE` |
| `graph_stats()` | 覆盖统计 | 报告期、边数、分层、有实控人/有关联的标的数、构建时间 |

个股视图的三个细节：

1. **peer 去重**：`stock_peer` 里同一对标的可能既有「同实控人」又有「共同股东」两层边。SQL 用 `UNION ALL` 取双向边后，
   在 Python 里按 peer 保留权重最高的一条，`peer_total` / `strong_total` 都基于去重后的集合计算
   （否则前端只能看到前 N 条里的强关联数，会低估）。
2. **股东排序**：`ORDER BY CASE board WHEN 'total' THEN 0 ELSE 1 END, rank`，十大股东在前、十大流通股东在后，共取 40 行。
3. **名称/行业补齐**：从 `instruments.parquet` 与 `ext_hy_em` 读映射，避免页面为了行业再发一次请求。

## 2. HTTP API

`backend/app/api/equity.py`，前缀 `/api/equity`，在 `main.py` 注册。读接口全部复用
`financials._require_financial(request.app.state.capabilities)`——股权数据由 F10 派生，与财务页同权限，
不额外开一套门控（免费账号能看财务页，就应该能看股权关联）。

| 方法 | 路径 | 参数 | 行为 |
| --- | --- | --- | --- |
| GET | `/api/equity/linkage` | `symbol`（必填，带后缀）、`limit`（5–200，默认 30） | 200 返回个股视图；`symbol` 无 `.` → 400；图谱缺失 → 503；既无实控人又无关联 → 404 |
| GET | `/api/equity/groups` | `q`、`min_members`（≥2，默认 2）、`limit`（1–200，默认 50） | 集团列表 + 总数，成员最多带 20 只 |
| GET | `/api/equity/stats` | — | 报告期、pairs、分层计数、`stocks_with_peers`、`groups`、`nodes`、`built_at` |
| POST | `/api/equity/rebuild` | `period`（可选，`YYYY-MM-DD`） | `Depends(require_admin)`；period 非 ISO 日期 → 400；内部调用 `build_graph` |

`/linkage` 响应（节选字段）：

```json
{
  "ok": true,
  "symbol": "002179.SZ",
  "name": "中航光电",
  "industry": "军工电子Ⅱ",
  "period_end": "2026-09-30",
  "controller": [{"controller_name": "中国航空工业集团有限公司", "controller_ratio": null,
                  "layer": "controller", "layer_label": "同实控人", "group_size": 21}],
  "peers": [{"peer": "002190.SZ", "layer": "controller", "layer_label": "同实控人",
             "weight": 0.75, "evidence": "同一实控人：中国航空工业集团有限公司（集团 21 只）",
             "name": "成飞集成", "industry": "汽车零部件"}],
  "peer_total": 48,
  "strong_total": 20,
  "holders": [{"holder_name": "中国航空科技工业股份有限公司", "node_type": "industrial",
               "node_type_label": "产业", "ratio": 0.3707, "shares": 779000000,
               "rank": 1, "board": "total"}]
}
```

实测：无 cookie 访问四个端点全部 401；带登录态 `linkage` / `groups` / `stats` 返回上述结构。

## 3. 前端页面

`frontend/src/pages/EquityLink.tsx`（约 380 行），路由 `/equity-link`，导航分组「行情分析」，位于「财务分析」之后。

**两个视图（分段控件切换）**

- **个股关联**：`StockFinancialSearch` 选股 → 概览卡（名称/代码/行业/报告期 + 实控人 + 持股比例 + 层级徽标 + 集团成员数）
  → 统计卡（关联 N 只 / 强关联 ≥0.60 N 只）→ 左「关联股票」表（代码、名称、行业、关系徽标、权重条 + 数值、证据，整行可点跳下一只）
  → 右「十大股东」「十大流通股东」两张表（排名、股东名 + 类型标签、占比、持股数）。
- **实控人集团**：搜索框（实控人名称）+ 表（实控人、类型、成员数、成员标的 chips 可点击），成员超过 20 只显示 `+N`。

**门控**：首版只判 `capabilities.financial`，免费账号被误锁（财务页却能看数据）。改为与财务页完全同口径：

```ts
const hasFinancial = routeCapUsable(matrix, 'financial')
  ?? (caps?.capabilities?.['financial'] != null || finStatus?.available === true);
```

配合 `useFinancialStatus()` / `useIsAdmin()` 控制矩阵查询，只有 `!hasFinancial && !finLoading` 才渲染锁卡。

**深链与记忆**：`useSearchParams` 读 `symbol` 预选（财务页入口直接带过来）；`useLastStock('equity-link')` 记住上次查看；
`setPageContext` 写入 AI 助手页面上下文（当前标的、实控人、关联数）。

**布局踩坑**：双栏断点从 `lg` 改 `xl`——1111px 视口下 400px 固定右栏会把左表挤到溢出裁切；
peers 表加 `whitespace-nowrap` + `min-w-[620px]`，否则名称/行业被压成竖排单字。

## 4. 入口串联

| 位置 | 改动 |
| --- | --- |
| `components/Layout.tsx` | nav 加 `{ to: '/equity-link', label: '股权关联', icon: IconEquity, group: '行情分析' }` |
| `components/BrandIcons.tsx` | 新增 `IconEquity`（24 网格、2px 描边、butt/miter，上一下二方块 + 直角分叉连线） |
| `pages/settings/MenuSettings.tsx` | `BUILTIN_PAGES` 在 `/financials` 后加 `/equity-link`，用户可自行隐藏 |
| `router.tsx` | lazy 引入 + `CORE_ROUTE_PATHS` + children 路由 |
| `components/financials/StockFinancialDetail.tsx` | 十大股东 tab 头部加 `<Link to="/equity-link?symbol=...">`（Network 图标 +「股权关联」），title「按实控人 / 十大股东查看跨公司关系网」 |
| `lib/api.ts` | `EquityLayer/EquityNodeType/EquityPeer/EquityHolder/EquityController/EquityLinkage/EquityGroup/EquityStats` 类型 + `equityLinkage/equityGroups/equityStats` 方法 |

实测财务页（选中 600519.SH 后）入口 href 为 `/equity-link?symbol=600519.SH`。

## 5. 浏览器实测

内置浏览器、免费账号（`p0t***@lazhuzai.com`，role=free）：

| 场景 | 结果 |
| --- | --- |
| `/equity-link?symbol=600519.SH` | 实控人「贵州省国资委」无持股比例，首版显示 `—`，已改为 null 不渲染；集团 5 只、关联 7 只、强关联 1 只 |
| `/equity-link?symbol=002179.SZ` | 中航光电：实控人中国航空工业集团（集团 21 只），关联 48 只、强关联 20 只；同实控人 0.75 一批（成飞集成、天虹股份、深南电路、中航电测、中航成飞、中直股份、洪都航空、中航机载、贵航股份、中航沈飞、中航重机、中航高科、宝胜股份、中无人机、江航装备、富士达、飞亚达、深天马Ａ、中航西飞、中航机电），共同股东中国诚通 0.33/0.13、河南投资 0.27 |
| 10 大股东表 | 与中国诚通、河南投资、国资产品的类型标签正确；「瑞众人寿-自有资金」显示为「产品」（修正前是「产业」） |
| 实控人集团 tab | 321 个集团、按成员数倒序；国务院国资委 186 只（列 20 + `+166`）、上海 50、山东 33 |
| 财务页入口 | 十大股东 tab 头部「股权关联」链接跳转带 symbol |

页面底部固定说明：「关联度只是关系强度（集团规模、共同股东数量、是否同行业），不代表涨跌相关性；
同国资实控人分组在关联度上已折半，超过 60 只的国资集团不生成关联。」

## 6. 已知限制

- **关系图未上**：P3 原计划含力导向关系图，第一版只用「表 + 徽标 + 权重条」表达，没做 canvas/SVG 图。
  理由：48 个 peer 的力导向图在 1000px 布局里可读性差于排序表，先保证「查得到、看得懂、点得动」。
- 只覆盖 A 股股票标的；指数/ETF/无实控人且无共同产业股东的标的返回 404，页面显示空态。
- 股东明细固定取 40 行（十大 + 十大流通各 10，含并列名次可能多于 10）。
- 集团视图成员 chips 上限 20，其余折叠为 `+N`，未做展开。
- 关系只基于最新一期（2026-09-30），没有「关系变化」时间维度。

## 7. 后续

- **P4**：个股分析页、转债详情页加入口；AI 助手工具 `equity_links`（按标的/实控人查关系），走能力矩阵。
- **P5**：误连率抽查（A/B 层 100 对、C 层 50 对）与「同集团同行业 vs 同行业基线」相关性复测，
  数据沉淀到 `docs/equity-linkage.md`。
