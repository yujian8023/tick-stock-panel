# 股权关联（实控人 / 十大股东）可行性与整体设计

> 2026-12-18。目标：在个股、集团、股东三个视角上，把「谁控制谁、谁和谁同属一个集团、谁和谁被同一批股东持有」做成可查、可解释、可复用的关系层，并接入 AI 助手。本文先回答数据能不能做，再给落地方案。

## 1. 结论

**能做，且不需要付费数据源。**

- 东方财富 F10 两个免费接口已经能覆盖全市场：
  - `RPT_F10_EH_HOLDERS`（十大股东，总股本口径）与 `RPT_F10_EH_FREEHOLDERS`（十大流通股东）支持**按报告期整表分页拉取**，不是一只一只抓。
  - `PC_HSF10/ShareholderResearch/PageAjax` 的 `sjkzr` 字段直接给**实际控制人**，单只一次请求。
- 现有工程已有可复用的地基：`share_holders_em.py` 的单标的股东补齐、`entity_registry.py` 的实体/关系表、财务页的「十大股东」Tab、APScheduler 的盘后调度。
- 主要限制不在采集，在**语义**：北向/QFII 托管、公募产品、同名自然人会制造大量假关联；国资委口径会把 20% 的市场连成一个巨簇。这些必须靠分层与规则解决，不能直接连边。

## 2. 数据可行性实测（2026-12-18，生产容器）

| 项目 | 实测结果 |
| --- | --- |
| 标的总数 | 5,932（`instruments.parquet`，仅 stock） |
| 十大股东覆盖 | **5,656 只（95.3%）**；2026-09-30 一期共 **56,631 行** |
| 全量抓取耗时 | 114 页 × 500 行，4 并发 **31 秒**，0 失败 |
| 历史报告期 | 2026-06-30 共 56,523 行；2025-12-31 共 56,217 行，同样可整表拉取 |
| 十大流通股东 | 同一报告期整表可拉（字段为 `FREE_HOLDNUM_RATIO`，与总股本口径不同，不能混用） |
| 实控人覆盖 | **5,515 只（93.0%）**；5,932 次请求 / 16 并发 **98 秒**，0 错误 |
| 同时有股东与实控人 | 5,224 只 |
| 企业型实控人集团 | **197 个集团覆盖 455 只**；实控人节点规模 ≥2 只的共 321 个 |
| 国资/政府类实控人 | 278 个节点覆盖 **1,107 只（20%）**，最大为国务院国资委 186 只 |
| 产业类共同股东节点（≥2 只） | **3,821 个，配对 27,640**；单只股票中位 2 个同伴、p90 为 4 |

> 上表是可行性阶段的小样本实测。P0 全市场回补 + P1 建库后复测（2026-09-30 期，2026-12-18 重建）：
> 企业型实控人集团 **194 个覆盖 621 只**、国资型 **127 个覆盖 961 只**（合计 321 个），
> 关系边 **12,892**（controller 1,505 / controller_gov 5,051 / holder 6,336），强边 2,356，
> 有至少一个关联的标的 2,563 只。口径见 `docs/equity-linkage-p1.md`，清理与审计见 `docs/equity-linkage.md`。
> P6.2 更新（2026-12-19）：15,585 条边（group 121 条、holder_fin 2,586 条），2,877 只有关联，见 `docs/equity-linkage-p6.md` §9。

关联有效性（119 个交易日日收益，2026-06 至今）：

| 对照 | 配对相关性中位数 |
| --- | --- |
| 同集团配对（370 对） | 0.375 |
| 全市场随机配对 | 0.312 |
| **同集团且同行业（71 对）** | **0.578** |
| 同行业随机配对 | 0.434 |

结论：**「同集团 + 同行业」比同行业基线高 0.14，是可用的联动证据；同集团跨行业只比随机高 0.06，只能做信息提示，不能当交易信号。** 这决定了产品定位：关系检索与事件传导观察优先，不产出买卖信号。

## 3. 数据源与口径

| 数据 | 接口 | 口径 | 频率 |
| --- | --- | --- | --- |
| 十大股东 | `datacenter-web.eastmoney.com` `RPT_F10_EH_HOLDERS`，`filter=(END_DATE='YYYY-MM-DD')` | 占总股本比例，含 `HOLDER_CODE`、`HOLD_NUM_CHANGE`、`HOLD_RATIO_QOQ` | 季度报告期 |
| 十大流通股东 | 同上 `RPT_F10_EH_FREEHOLDERS` | 占流通股本比例 | 季度报告期 |
| 实际控制人 | `emweb.securities.eastmoney.com/PC_HSF10/ShareholderResearch/PageAjax?code=SH600519` 的 `sjkzr` | 东财 F10 口径，含 `HOLDER_NAME`、`HOLD_RATIO`，可能是多人逗号分隔 | 月度刷新 |

落地要求：

- 只采公开披露数据，页面标注 `source=eastmoney`、`period_end`、`as_of`，附免责声明。
- 接口非官方承诺，必须限速（并发 ≤8）、超时重试 2 次、失败保留旧快照，不允许把空结果写成「无股东」。
- `END_DATE` 必须是真实报告期（0331/0630/0930/1231），不要用公告日替代。

## 4. 关联模型

### 4.1 四类关系，按证据强度分层

| 层级 | 关系 | 判定 | 用途 |
| --- | --- | --- | --- |
| A | `same_controller` | 两公司 `sjkzr` 规范化后相同，且实控人不是政府/国资委 | 同集团，最强证据 |
| B | `same_top_holder` | 第一大股东规范化后相同，且该股东为产业资本（非通道/非产品） | 控股平台型集团，如深圳投控 |
| C | `common_holder` | 共享至少 1 个「产业类」前十大股东，按共享个数与持股比例加权 | 弱关联，做发现与提示 |
| D | `same_soe_owner` | 同一国资委/政府实控 | **只做背景标签**，不生成同伴列表 |

政府/国资委不进 A 层的原因：国务院国资委 186 只、上海国资委 50 只，连边会把半个市场连成一张网，没有信息量。国资背景作为个股属性展示即可。

### 4.2 股东分类规则（决定连不连边）

| 类型 | 识别 | 处理 |
| --- | --- | --- |
| `channel` | 香港中央结算、HKSCC、中央结算、中国证券金融 | 全部排除（北向托管不代表同一主体意志） |
| `qfii` | 高盛、UBS、Morgan Stanley、J.P.Morgan、Barclays、Merrill、阿布达比、新加坡政府等 | 排除出「股权关联」，可另做「外资持仓」统计 |
| `product` | 含「证券投资基金 / ETF / 交易型开放式指数 / 资产管理计划 / 信托 / 社保组合 / 年金 / 保险产品 / 客户资金 / 资管」 | 排除出「股权关联」，单独归入「机构共识」维度 |
| `gov` | 国有资产监督管理委员会、人民政府、财政厅 | 只做标签 |
| `person` | 不含公司/集团/中心/大学/研究院等后缀 | 只参与 A/B 层；**不参与 C 层**（同名个人不可靠） |
| `industrial` | 其余企业 | 参与 A/B/C |

规则放 `configs/equity_holder_rules.yaml`，支持追加关键词与人工白名单/黑名单，避免把规则写死在代码里。

### 4.3 同名与改名

- 主键用规范化全名：全角转半角、去空白、`（`→`(`、去尾部标点；**不删「股份有限公司/有限公司」等法律后缀**，否则「中国平安保险」和「中国平安人寿」会被合并。
- 维护一张别名映射（HKSCC 的 4 种写法、香港中央结算的 3 种写法），指向同一 `holder_key`。
- 个人不跨公司合并，除非同时满足：同名 + 同省 + 持股比例量级接近（后续可加，首版先不做）。
- 已知误连案例：自然人「陈峰」出现在 29 家公司前十大股东，首版必须靠「个人不参与 C 层」挡住。

### 4.4 关联强度打分

```
same_controller(enterprise) = 100
same_controller(person)     = 80
same_top_holder             = 70
common_holder               = min(65, 40 + 10 × 共享股东数) × 比例权重
比例权重 = min(1, (ratio_a + ratio_b) / 10%)
```

UI 只展示 `score` 与证据文本，不展示原始公式。

## 5. 存储设计

**2026-10-10 修订**：`financials/holders` 已升级为按报告期整表快照（4 期全市场、450,874 行），
财务分析与股权关联共用这一份数据，不再另建 `data/equity/holders`。原因：两处各存一份会出现
行数与期数不一致，且 AI 财务分析（`financial_analyzer.py`）已依赖该表，分家等于同一事实两个来源。
`data/equity/` 只保留本模块新增的内容：实控人快照（`controllers/`）、关系图（`graph.sqlite`）、
抓取元数据（`meta.json`）。详见 `docs/holders-full-market-backfill.md`。

### 5.0 holders 快照（复用财务表）

`data/financials/holders/part.parquet`：`symbol, board, period_end, rank, holder_name, holder_type,
shares, ratio, change_text, change_ratio, market_cap, notice_date, holder_code, source`。
季末报告期才落库；按报告期整表替换；行数需与上游 `count` 对齐。

股权关联在其上补两列派生字段（`holder_key` 规范化键、`holder_class` 通道/产品/产业分类），
由 P1 的关系生成脚本运行时计算，不写回业务表，避免污染财务口径。

### 5.1 快照 parquet

`data/equity/holders/part.parquet`

```
symbol str, board str(total|float), period_end date, rank i16,
holder_name str, holder_key str, holder_code str|null,
holder_type str(person|industrial|financial|product|channel|gov),
shares f64, ratio f64, change_text str, change_ratio f64,
market_cap f64, notice_date date, is_controller bool, source str
```

`data/equity/controllers/part.parquet`

```
symbol str, controller_name str, controller_key str,
controller_ratio f64, controller_kind str(enterprise|gov|person|none),
source str, fetched_at datetime
```

`data/equity/meta.json`：每个报告期的抓取时间、行数、页数、失败页，用于增量判断与健康检查。

### 5.2 关系库

`data/equity/graph.sqlite`

```sql
CREATE TABLE stock_holder (symbol TEXT, holder_key TEXT, board TEXT, period_end TEXT,
  rank INTEGER, ratio REAL, shares REAL, change_text TEXT, PRIMARY KEY(symbol, holder_key, board, period_end));
CREATE TABLE stock_controller (symbol TEXT PRIMARY KEY, controller_key TEXT, name TEXT,
  kind TEXT, ratio REAL, as_of TEXT);
CREATE TABLE holder_node (holder_key TEXT PRIMARY KEY, name TEXT, kind TEXT,
  stock_count INTEGER, ratio_sum REAL);
CREATE TABLE stock_peer (symbol TEXT, peer_symbol TEXT, relation TEXT, score REAL,
  evidence TEXT, period_end TEXT, PRIMARY KEY(symbol, peer_symbol, relation));
CREATE INDEX idx_peer_symbol ON stock_peer(symbol, score DESC);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
```

`evidence` 存 JSON（共同股东名、双方排名/比例、实控人名称），页面和助手都直接引用，避免二次解释。

## 6. 服务与 API

新增 `backend/app/services/equity_linkage.py`（读快照 → 建关系）、`equity_holders_em.py`（采集）、`backend/app/api/equity.py`。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/equity/status` | 覆盖统计：标的数、有实控人数、有股东数、最新报告期、上次同步时间 |
| GET | `/api/equity/stock/{symbol}` | 个股：实控人、控股股东、前十大股东、A/B/C 三档关联公司、`as_of` |
| GET | `/api/equity/groups?q=` | 按集团/股东名搜索（返回成员数与合计持股） |
| GET | `/api/equity/groups/{key}` | 集团详情：成员、行业分布、合计市值、区间涨跌、共同事件 |
| GET | `/api/equity/holders/{key}` | 股东详情：其持有的全部上市公司与比例变化 |
| POST | `/api/equity/sync` | 管理员触发：`period` 指定报告期，`force` 重抓 |

响应统一带 `source / period_end / as_of / coverage`，前端不得自行推算关系。

## 7. 前端设计

新页面 `/equity-link`，挂在侧边栏「行情分析」组，名字「股权关联」，图标 `Share2`。

### 7.1 个股视图（默认）

1. 顶部：搜索框（代码/简称/股东名），支持回车直达。
2. 实控人卡：名称、类型（央企/地方国资/自然人/无实控人）、持股比例、`as_of`；无实控人显示「无实际控制人」并解释（如中信证券、格力）。
3. 控股股东卡 + 十大股东表：沿用财务页表格样式，增加「查看该股东其他持仓」链接。
4. 关联公司列表，分三组：
   - 同实控人（A）：公司、代码、行业、实控人、我方/对方持股比例
   - 同控股股东（B）：同上 + 控股股东名
   - 共同股东（C）：共同股东名 + 双方比例 + 共享股东数
5. 关系图（ECharts `graph`/`force`）：中心为公司，一层为股东，二层为同伴公司；节点可点，边 hover 显示持股比例。

### 7.2 集团视图

成员表（代码/名称/行业/实控人持股/区间涨跌/今日涨跌/是否有转债），上方汇总：成员数、合计市值、行业分布 Top3、近 20 日平均相关性（用已算好的快照，不实时算）。

### 7.3 入口串联

- 财务分析 → 十大股东 Tab：增加「股权关联」按钮，跳到 `/equity-link?symbol=`。
- 个股分析页、自选、监控中心告警行：增加右键/更多菜单「看股权关联」。
- 可转债双低/事件弹窗：正股旁边显示所属集团标签。

## 8. 调度与运维

| 任务 | 时间 | 说明 |
| --- | --- | --- |
| 报告期快照 | 每日 20:10 检查 | 探测最新 `END_DATE` 的 `count` 是否变化；变化则整表重拉最近两期 |
| 实控人刷新 | 每周日 09:00 | 全量 5,932 只，约 2 分钟；失败按 200 只分批重试 |
| 关系重建 | 快照更新后 | 幂等重建 `graph.sqlite`，先写临时库再原子替换 |
| 健康检查 | 随 `/api/equity/status` | 覆盖率低于 90% 或报告期落后两个季度时页面提示「数据待更新」 |

## 9. 验证方案

1. **覆盖**：有股东 ≥90%、有实控人 ≥90%，报告期不落后超过一个季度。
2. **误连率**：随机抽 100 对 A/B 层关联人工核验，错连 <5%；C 层抽 50 对，错连 <15%。
3. **有效性**：
   - 同集团同行业配对相关性 vs 同行业基线（已测 0.578 vs 0.434，需在页面上线后重算一次）。
   - 事件传导：集团内某成员涨停/停牌/减持后，其余成员 T+1 相对同行业的超额收益，按 A/B 层分组统计。
4. **性能**：`/api/equity/stock/{symbol}` p95 < 120ms；关系图首屏 < 1s。
5. **回归**：新增采集器单测（分页、字段缺失、限速重试）、关系生成单测（通道/产品过滤、同名个人、国资委标签），以及既有 `financials/holders` 接口不回归。

## 10. 分期计划

| 阶段 | 内容 | 交付 | 预估 |
| --- | --- | --- | --- |
| P0 | 采集器 + 规范化 + 落库 + 覆盖报告（2026-09-30 / 06-30 / 03-31 / 2025-12-31 四期）**已完成**，复用 `financials/holders` | `share_holders_em.sync_period`、`POST /financials/holders/sync-period`、`docs/holders-full-market-backfill.md` | 已完成 |
| P1 | 实控人映射、股东分类、A/B/C 关系生成、强度打分 **已完成** | `equity_graph.py`、`scripts/equity_graph.py`、`graph.sqlite`（12,892 边）、`docs/equity-linkage-p1.md` | 已完成 |
| P2 | API + 覆盖统计 + 管理员同步入口 **已完成** | `backend/app/api/equity.py`（4 个端点）、`api.ts` 类型与方法、`docs/equity-linkage-p2p3.md` | 已完成 |
| P3 | 前端页面：个股视图、集团视图、股东视图、关系图 **已完成（关系图暂缓）** | `pages/EquityLink.tsx`、路由、导航、菜单设置、财务页入口 | 已完成 |
| P4 | 入口串联（财务/个股/转债）+ 助手工具 `equity_links` | 页面按钮、工具注册、能力矩阵 | 0.5 天 |
| P5 | 验证、文档、提交 | 覆盖/误连/有效性报告、`docs/equity-linkage.md` | 0.5 天 |

合计约 4–5 个工作日；P0 完成即可判断数据是否按预期落地，P1 完成即可用脚本产出关系表供人工抽查。

## 11. 风险与不做的事

- **不做多层股权穿透**：免费接口只有直接股东与东财口径的实控人，金字塔式间接持股会失真，页面必须写「直接股东口径」。
- **不做实时**：季度报告期数据，页面固定展示 `period_end`，不暗示当日持仓。
- **不把关联当买卖信号**：同集团跨行业相关性仅略高于随机，产品文案只描述「同属一个集团」，不给「跟涨」结论。
- **不合并同名个人**：宁可漏连，不可错连。
- **不引入付费源**：东财接口若失效，降级为「保留上一期快照 + 明确标注过期」，不静默清空。
- **合规**：仅使用公开披露信息，页面与文档注明数据来源与免责声明。

## 12. 复用与改造点

| 现有资产 | 复用方式 |
| --- | --- |
| `share_holders_em.py` | 保留单标的按需补齐；新模块改为整表抓取，两者共用字段解析函数 |
| 财务页「十大股东」Tab | P4 起改为读新快照，保留旧接口做兼容 |
| `entity_registry.py` | 不直接改其关系表，避免拖慢助手重建；助手通过新工具读 `graph.sqlite` |
| APScheduler（`convertible_bond_scheduler.py` 模式） | 新调度器复用同一启动方式与幂等写法 |
| ECharts | 关系图用 `graph` 系列，不引入新依赖 |

## 13. A 股代码域过滤：剔除 B 股/三板（2026-12-22）

**现象**：股权关联搜 `000028` 会出现 `200028.SZ`（一致B），名称显示「—」；股东页同一股东名下也会同时列 `000028 国药一致` 与 `200028 —` 两条。

**原因**：

1. 十大股东来自东财全市场整表，源数据本身含 B 股（200xxx / 900xxx / 201xxx）与老三板（400xxx）；
2. 建图时没有代码域过滤，B 股成为独立节点；A/B 同属一家发行人、共享控股股东，必然生成一条高权重「共同股东」边（000028 ↔ 200028 权重 0.6）；
3. 名称/行业映射取自 `instruments.parquet`（仅 A 股 + 北交所），B 股查不到简称，前端渲染成「—」。

**修法**：

- `equity_graph._is_a_share()` 定义 A 股域：沪 `600/601/603/605/688/689`、深 `000/001/002/003/300/301/302`、北 `43/83/87/88/92`；B 股、三板、指数一律 False。
- `build_graph()` 在读入 holders / controllers 后立即过滤，B 股不进入 `stock_holder` / `stock_peer` / `holder_tenure`。
- 查询层兜底：`query_symbol()` 丢弃非 A 股关联；`query_holder()` 与 `query_holder_path()` 过滤 B 股持仓/路径腿，旧库未重建时也不会露出空名行。

**验收（2026-12-22 重建后）**：

- `stock_peer` 18,897 → 18,272 条，B 股相关边 0；关联股票代码 3,337 → 3,247，缺失名称 82 → 0。
- `000028.SZ` 关联 10 只，全部有名称，`200028.SZ` 不再出现；`中国医药对外贸易有限公司` 名下只剩 `000028.SZ 国药一致` 一条。
- 页面头部同步显示「18,272 条关系 · 3,247 只有关联」。
